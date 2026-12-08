"""Camada bruta: guarda exatamente o que as lojas responderam, antes de qualquer leitura.

Para que serve:
- reprocessar: se um parser tiver bug, ou o classificador melhorar, dá para
  rodar de novo sobre as respostas antigas;
- investigar: quando a coleta falha (ParseError, 403), a resposta que causou a
  falha fica guardada.

Cada resposta vira um arquivo .gz em data/raw/<data UTC>/<loja>/, fora do banco:
com uns 150 KB comprimidos por execução, o banco cresceria até 100 MB por mês,
e ele vai inteiro para a branch "dados" a cada execução. No banco fica só o
catálogo (tabela raw_responses): qual arquivo, de qual execução, de qual URL e
com que status. É o desenho de um data lake: arquivos brutos num armazenamento
barato e um catálogo de metadados apontando para eles.
"""

import gzip
import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath


def _utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class RawFile:
    """Uma resposta guardada em disco: é o que vai para a tabela raw_responses."""

    url: str
    status_code: int
    content_type: str
    size_bytes: int  # tamanho original, sem compressão
    sha256: str  # do conteúdo original: confere que o arquivo volta idêntico
    path: str  # relativo à pasta da camada bruta, sempre com "/" (igual no Windows e no Linux)
    fetched_at: datetime


@dataclass(frozen=True)
class _PendingResponse:
    url: str
    status_code: int
    content_type: str
    body: bytes
    fetched_at: datetime


class RawArchive:
    """Guarda as respostas das lojas em arquivos comprimidos.

    O HttpClient chama record() a cada página baixada; o pipeline chama flush()
    no fim de cada loja, que grava os arquivos e devolve o que foi gravado.
    Assim os coletores não precisam saber que a camada bruta existe.
    """

    def __init__(self, base_dir: Path, clock: Callable[[], datetime] = _utc_now) -> None:
        self._base_dir = base_dir
        self._clock = clock
        self._pending: list[_PendingResponse] = []

    def record(self, url: str, status_code: int, content_type: str, body: bytes) -> None:
        """Anota uma resposta, que só vai para o disco no próximo flush()."""
        self._pending.append(_PendingResponse(url, status_code, content_type, body, self._clock()))

    def flush(self, store: str, run_id: int) -> list[RawFile]:
        """Grava as respostas anotadas como sendo desta loja e desta execução."""
        # Esvazia a fila antes de gravar: mesmo se a gravação falhar, as respostas
        # desta loja não podem ir parar na loja seguinte.
        pending, self._pending = self._pending, []
        return [
            self._write(store, run_id, number, response)
            for number, response in enumerate(pending, start=1)
        ]

    def _write(self, store: str, run_id: int, number: int, response: _PendingResponse) -> RawFile:
        when = response.fetched_at
        name = f"{when:%H%M%S}_run{run_id}_{number}{_extension(response.content_type)}.gz"
        relative = PurePosixPath(f"{when:%Y-%m-%d}", store, name)
        target = self._base_dir / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        # mtime=0: sem a hora dentro do .gz, o mesmo conteúdo gera sempre o mesmo arquivo.
        target.write_bytes(gzip.compress(response.body, mtime=0))
        return RawFile(
            url=response.url,
            status_code=response.status_code,
            content_type=response.content_type,
            size_bytes=len(response.body),
            sha256=hashlib.sha256(response.body).hexdigest(),
            path=str(relative),
            fetched_at=when,
        )


def read_raw_file(base_dir: Path, path: str) -> bytes:
    """Lê de volta uma resposta guardada, já descomprimida."""
    return gzip.decompress((base_dir / path).read_bytes())


def _extension(content_type: str) -> str:
    """Extensão pelo tipo da resposta, para o arquivo abrir direto depois de descompactar."""
    if "json" in content_type:
        return ".json"
    if "html" in content_type:
        return ".html"
    return ""
