"""Cliente HTTP compartilhado pelos coletores.

Quatro cuidados em um lugar só, para nenhum coletor esquecer:
- respeitar o robots.txt de cada site;
- esperar um intervalo mínimo entre requisições ao mesmo site;
- tentar de novo quando o erro é temporário (timeout, 429, 5xx), esperando
  cada vez mais entre as tentativas (backoff exponencial);
- entregar cada página baixada à camada bruta (storage/raw.py), se ela existir.
"""

import logging
import random
import time
from collections.abc import Callable
from types import TracebackType
from urllib.parse import urlsplit

import httpx
from protego import Protego

from monitor_ps5.storage.raw import RawArchive

logger = logging.getLogger(__name__)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/142.0.0.0 Safari/537.36"
)
# Erros que costumam passar sozinhos: "muitas requisições" e falhas do servidor.
_RETRYABLE_STATUS = {429, 500, 502, 503, 504}
_MAX_WAIT_SECONDS = 60


class FetchError(Exception):
    """A página não pôde ser baixada."""


class BlockedError(FetchError):
    """A loja recusou o acesso (HTTP 403), em geral por detectar um robô. Não adianta repetir."""


class DisallowedByRobotsError(FetchError):
    """O robots.txt do site proíbe acessar esta URL."""


class HttpClient:
    """Baixa páginas com User-Agent de navegador, timeout, retry e respeito ao robots.txt.

    Com `raw_archive`, a resposta final de cada página (inclusive erros como 403)
    vai para a camada bruta. O robots.txt fica de fora: não é dado da loja.

    `transport` e `sleep` existem para os testes: permitem simular respostas
    sem acessar a rede e "esperar" sem perder tempo de verdade.
    """

    def __init__(
        self,
        timeout_seconds: float = 15,
        max_retries: int = 3,
        delay_between_requests_seconds: float = 2,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        raw_archive: RawArchive | None = None,
    ) -> None:
        self._client = httpx.Client(
            headers={"User-Agent": USER_AGENT, "Accept-Language": "pt-BR,pt;q=0.9"},
            timeout=timeout_seconds,
            follow_redirects=True,
            transport=transport,
        )
        self._max_retries = max_retries  # tentativas extras, além da primeira
        self._delay = delay_between_requests_seconds
        self._sleep = sleep
        self._raw_archive = raw_archive
        self._robots: dict[str, Protego] = {}  # robots.txt já lidos, por site
        self._last_request_at: dict[str, float] = {}  # horário da última requisição, por site

    def get_text(self, url: str) -> str:
        """Baixa uma página e devolve o conteúdo como texto.

        Levanta DisallowedByRobotsError, BlockedError ou FetchError.
        """
        if not self._allowed_by_robots(url):
            raise DisallowedByRobotsError(f"robots.txt proíbe acessar {url}")
        response = self._get(url, record=True)
        if not response.is_success:
            raise FetchError(f"HTTP {response.status_code} em {url}")
        return response.text

    def close(self) -> None:
        self._client.close()

    # Permite usar com "with HttpClient() as client:", que fecha as conexões no final.
    def __enter__(self) -> "HttpClient":
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def _get(self, url: str, record: bool = False) -> httpx.Response:
        """GET com novas tentativas para erros temporários.

        Devolve a resposta (mesmo que seja um erro definitivo, como 404) ou levanta
        BlockedError (403) ou FetchError (erro temporário que não passou).
        Com `record`, a resposta final vai para a camada bruta (as tentativas
        que falharam no meio do caminho, não).
        """
        attempt = 0
        while True:
            attempt += 1
            self._wait_turn(url)
            retry_after = None
            try:
                response = self._client.get(url)
            except httpx.TransportError as exc:  # timeout, conexão recusada, DNS...
                error = type(exc).__name__
            else:
                retryable = response.status_code in _RETRYABLE_STATUS
                if record and (not retryable or attempt > self._max_retries):
                    self._record(url, response)
                if response.status_code == 403:
                    raise BlockedError(f"HTTP 403 em {url}")
                if not retryable:
                    return response
                error = f"HTTP {response.status_code}"
                retry_after = response.headers.get("Retry-After")

            if attempt > self._max_retries:
                raise FetchError(f"{error} em {url} depois de {attempt} tentativas")
            wait = _backoff_seconds(attempt, retry_after)
            logger.warning(
                "requisição falhou, tentando de novo",
                extra={"url": url, "error": error, "attempt": attempt, "wait_seconds": wait},
            )
            self._sleep(wait)

    def _record(self, url: str, response: httpx.Response) -> None:
        if self._raw_archive is not None:
            content_type = response.headers.get("content-type", "")
            self._raw_archive.record(url, response.status_code, content_type, response.content)

    def _wait_turn(self, url: str) -> None:
        """Garante o intervalo mínimo entre duas requisições ao mesmo site."""
        host = urlsplit(url).netloc
        last = self._last_request_at.get(host)
        if last is not None:
            remaining = self._delay - (time.monotonic() - last)
            if remaining > 0:
                self._sleep(remaining)
        self._last_request_at[host] = time.monotonic()

    def _allowed_by_robots(self, url: str) -> bool:
        parts = urlsplit(url)
        site = f"{parts.scheme}://{parts.netloc}"
        if site not in self._robots:
            self._robots[site] = self._load_robots(site)
        return self._robots[site].can_fetch(url, USER_AGENT)

    def _load_robots(self, site: str) -> Protego:
        """Lê o robots.txt do site (uma vez por execução)."""
        response = self._get(f"{site}/robots.txt")
        if response.is_success:
            return Protego.parse(response.text)
        if response.is_client_error:
            # Sem robots.txt (ex.: 404), tudo é permitido. É o que diz a RFC 9309.
            return Protego.parse("")
        raise FetchError(f"não foi possível ler {site}/robots.txt (HTTP {response.status_code})")


def _backoff_seconds(attempt: int, retry_after: str | None) -> float:
    """Quanto esperar antes da próxima tentativa.

    Se o servidor disser quanto esperar (cabeçalho Retry-After), obedece.
    Senão: 1 s, 2 s, 4 s... mais um sorteio de até 0,5 s, para que vários
    clientes não tentem de novo todos no mesmo instante.
    """
    if retry_after is not None and retry_after.isdigit():
        return min(float(retry_after), _MAX_WAIT_SECONDS)
    return min(2 ** (attempt - 1) + random.uniform(0, 0.5), _MAX_WAIT_SECONDS)
