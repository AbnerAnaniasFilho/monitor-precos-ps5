"""Testes do cliente HTTP. Nenhum acessa a rede: o httpx.MockTransport faz o papel do site."""

import httpx
import pytest

from monitor_ps5.http_client import (
    BlockedError,
    DisallowedByRobotsError,
    FetchError,
    HttpClient,
)
from monitor_ps5.storage.raw import RawArchive, read_raw_file

SITE = "https://loja.test"
ROBOTS_LIBERADO = "User-agent: *\nDisallow: /carrinho\n"


class SiteFalso:
    """Simula um site: devolve, em ordem, as respostas programadas para cada caminho."""

    def __init__(self, respostas: dict[str, list], robots: str = ROBOTS_LIBERADO) -> None:
        self.respostas = {"/robots.txt": [httpx.Response(200, text=robots)], **respostas}
        self.chamadas: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        caminho = request.url.raw_path.decode()
        self.chamadas.append(caminho)
        fila = self.respostas[caminho]
        resposta = fila.pop(0) if len(fila) > 1 else fila[0]  # a última se repete
        if isinstance(resposta, Exception):
            raise resposta
        return resposta


def criar_cliente(site: SiteFalso, **kwargs) -> tuple[HttpClient, list[float]]:
    esperas: list[float] = []
    kwargs.setdefault("delay_between_requests_seconds", 0)
    cliente = HttpClient(transport=httpx.MockTransport(site), sleep=esperas.append, **kwargs)
    return cliente, esperas


def test_get_text_devolve_o_conteudo_da_pagina():
    site = SiteFalso({"/ps5": [httpx.Response(200, text="<html>ok</html>")]})
    cliente, _ = criar_cliente(site)
    assert cliente.get_text(f"{SITE}/ps5") == "<html>ok</html>"


def test_respeita_robots_txt_inclusive_com_curinga():
    site = SiteFalso({}, robots="User-agent: *\nDisallow: /busca/*?\n")
    cliente, _ = criar_cliente(site)
    with pytest.raises(DisallowedByRobotsError):
        cliente.get_text(f"{SITE}/busca/ps5?ordem=preco")
    assert site.chamadas == ["/robots.txt"]  # a página proibida nem foi pedida


def test_robots_txt_e_lido_uma_vez_por_site():
    site = SiteFalso({"/a": [httpx.Response(200)], "/b": [httpx.Response(200)]})
    cliente, _ = criar_cliente(site)
    cliente.get_text(f"{SITE}/a")
    cliente.get_text(f"{SITE}/b")
    assert site.chamadas == ["/robots.txt", "/a", "/b"]


def test_site_sem_robots_txt_libera_tudo():
    site = SiteFalso({"/ps5": [httpx.Response(200, text="ok")]})
    site.respostas["/robots.txt"] = [httpx.Response(404)]
    cliente, _ = criar_cliente(site)
    assert cliente.get_text(f"{SITE}/ps5") == "ok"


def test_tenta_de_novo_em_erro_temporario_com_espera_crescente():
    site = SiteFalso(
        {"/ps5": [httpx.Response(503), httpx.Response(502), httpx.Response(200, text="ok")]}
    )
    cliente, esperas = criar_cliente(site)
    assert cliente.get_text(f"{SITE}/ps5") == "ok"
    assert len(esperas) == 2
    assert 1 <= esperas[0] <= 1.5  # 1 s + sorteio de até 0,5 s
    assert 2 <= esperas[1] <= 2.5  # 2 s + sorteio


def test_timeout_tambem_e_repetido():
    site = SiteFalso({"/ps5": [httpx.ConnectTimeout("lento"), httpx.Response(200, text="ok")]})
    cliente, _ = criar_cliente(site)
    assert cliente.get_text(f"{SITE}/ps5") == "ok"


def test_desiste_depois_do_limite_de_tentativas():
    site = SiteFalso({"/ps5": [httpx.Response(500)]})
    cliente, _ = criar_cliente(site, max_retries=2)
    with pytest.raises(FetchError, match="3 tentativas"):
        cliente.get_text(f"{SITE}/ps5")
    assert site.chamadas.count("/ps5") == 3  # a primeira + 2 novas tentativas


def test_obedece_o_retry_after_do_servidor():
    site = SiteFalso(
        {"/ps5": [httpx.Response(429, headers={"Retry-After": "7"}), httpx.Response(200)]}
    )
    cliente, esperas = criar_cliente(site)
    cliente.get_text(f"{SITE}/ps5")
    assert esperas == [7]


def test_403_e_bloqueio_e_nao_e_repetido():
    site = SiteFalso({"/ps5": [httpx.Response(403)]})
    cliente, _ = criar_cliente(site)
    with pytest.raises(BlockedError):
        cliente.get_text(f"{SITE}/ps5")
    assert site.chamadas.count("/ps5") == 1


def test_404_e_erro_definitivo_e_nao_e_repetido():
    site = SiteFalso({"/ps5": [httpx.Response(404)]})
    cliente, _ = criar_cliente(site)
    with pytest.raises(FetchError, match="404"):
        cliente.get_text(f"{SITE}/ps5")
    assert site.chamadas.count("/ps5") == 1


def test_espera_entre_requisicoes_ao_mesmo_site():
    site = SiteFalso({"/ps5": [httpx.Response(200)]})
    cliente, esperas = criar_cliente(site, delay_between_requests_seconds=2)
    cliente.get_text(f"{SITE}/ps5")  # robots.txt + página: a página já espera
    assert len(esperas) == 1
    assert 1.9 <= esperas[0] <= 2


# --- Camada bruta -----------------------------------------------------------


def test_guarda_a_pagina_na_camada_bruta_mas_nao_o_robots_txt(tmp_path):
    corpo = b'{"produtos": []}'
    resposta = httpx.Response(200, content=corpo, headers={"content-type": "application/json"})
    site = SiteFalso({"/api": [resposta]})
    arquivo = RawArchive(tmp_path)
    cliente, _ = criar_cliente(site, raw_archive=arquivo)

    cliente.get_text(f"{SITE}/api")

    [guardado] = arquivo.flush("loja", run_id=1)  # só a página: o robots.txt ficou de fora
    assert guardado.url == f"{SITE}/api"
    assert guardado.status_code == 200
    assert guardado.content_type == "application/json"
    assert read_raw_file(tmp_path, guardado.path) == corpo


def test_guarda_o_403_antes_de_desistir(tmp_path):
    site = SiteFalso({"/ps5": [httpx.Response(403, text="Attention Required! | Cloudflare")]})
    arquivo = RawArchive(tmp_path)
    cliente, _ = criar_cliente(site, raw_archive=arquivo)

    with pytest.raises(BlockedError):
        cliente.get_text(f"{SITE}/ps5")

    [guardado] = arquivo.flush("loja", run_id=1)
    assert guardado.status_code == 403
    assert b"Cloudflare" in read_raw_file(tmp_path, guardado.path)


def test_guarda_so_a_resposta_final_depois_das_novas_tentativas(tmp_path):
    site = SiteFalso({"/ps5": [httpx.Response(503), httpx.Response(200, text="ok")]})
    arquivo = RawArchive(tmp_path)
    cliente, _ = criar_cliente(site, raw_archive=arquivo)

    cliente.get_text(f"{SITE}/ps5")

    assert [g.status_code for g in arquivo.flush("loja", run_id=1)] == [200]


def test_guarda_o_ultimo_erro_quando_as_tentativas_acabam(tmp_path):
    site = SiteFalso({"/ps5": [httpx.Response(503)]})
    arquivo = RawArchive(tmp_path)
    cliente, _ = criar_cliente(site, raw_archive=arquivo, max_retries=2)

    with pytest.raises(FetchError):
        cliente.get_text(f"{SITE}/ps5")

    assert site.chamadas.count("/ps5") == 3
    assert [g.status_code for g in arquivo.flush("loja", run_id=1)] == [503]
