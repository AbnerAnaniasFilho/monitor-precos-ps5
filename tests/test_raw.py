"""Testes da camada bruta. Os arquivos vão para uma pasta temporária do pytest (tmp_path)."""

import gzip
import hashlib
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

import pytest

from monitor_ps5.collectors.kabum import CATALOG_URL, parse_catalog
from monitor_ps5.storage.raw import RawArchive, ReplayClient, ReplayError, read_raw_file

AGORA = datetime(2026, 12, 7, 15, 30, 5, tzinfo=UTC)
FIXTURE_KABUM = Path(__file__).parent / "fixtures" / "kabum" / "consoles_playstation.html"


def criar_arquivo(tmp_path: Path) -> RawArchive:
    return RawArchive(tmp_path, clock=lambda: AGORA)


def test_grava_arquivo_comprimido_que_volta_identico(tmp_path):
    arquivo = criar_arquivo(tmp_path)
    corpo = "<html>Promoção: PS5 por R$ 3.499,90</html>".encode()  # com acento: bytes UTF-8
    arquivo.record("https://loja.test/ps5", 200, "text/html; charset=utf-8", corpo)

    [guardado] = arquivo.flush("kabum", run_id=7)

    assert guardado.path == "2026-12-07/kabum/153005_run7_1.html.gz"
    assert guardado.url == "https://loja.test/ps5"
    assert guardado.status_code == 200
    assert guardado.size_bytes == len(corpo)
    assert guardado.sha256 == hashlib.sha256(corpo).hexdigest()
    assert guardado.fetched_at == AGORA
    assert gzip.decompress((tmp_path / guardado.path).read_bytes()) == corpo
    assert read_raw_file(tmp_path, guardado.path) == corpo


def test_numera_as_respostas_e_esvazia_a_fila(tmp_path):
    arquivo = criar_arquivo(tmp_path)
    arquivo.record("https://loja.test/api?p=1", 200, "application/json", b"[1]")
    arquivo.record("https://loja.test/api?p=2", 200, "application/json", b"[2]")
    arquivo.record("https://loja.test/x", 500, "", b"erro")

    guardados = arquivo.flush("americanas", run_id=3)

    assert [g.path.rsplit("/", 1)[1] for g in guardados] == [
        "153005_run3_1.json.gz",
        "153005_run3_2.json.gz",
        "153005_run3_3.gz",  # tipo desconhecido: sem extensão
    ]
    assert arquivo.flush("kabum", run_id=4) == []  # a próxima loja começa do zero


def test_mesmo_conteudo_gera_o_mesmo_arquivo(tmp_path):
    """Sem a hora dentro do .gz (mtime=0), o arquivo depende só do conteúdo."""
    arquivo = criar_arquivo(tmp_path)
    arquivo.record("https://loja.test/a", 200, "text/html", b"<html>igual</html>")
    arquivo.record("https://loja.test/b", 200, "text/html", b"<html>igual</html>")
    primeiro, segundo = arquivo.flush("kabum", run_id=1)
    assert (tmp_path / primeiro.path).read_bytes() == (tmp_path / segundo.path).read_bytes()


def test_resposta_guardada_do_kabum_gera_as_mesmas_ofertas(tmp_path):
    """É a promessa da camada bruta: reprocessar o arquivo dá o mesmo resultado."""
    html = FIXTURE_KABUM.read_bytes()
    arquivo = criar_arquivo(tmp_path)
    arquivo.record(CATALOG_URL, 200, "text/html; charset=utf-8", html)
    [guardado] = arquivo.flush("kabum", run_id=1)

    relido = read_raw_file(tmp_path, guardado.path)

    assert hashlib.sha256(relido).hexdigest() == guardado.sha256
    ofertas = parse_catalog(relido.decode("utf-8"), collected_at=AGORA)
    assert ofertas  # a página salva tem PS5 em estoque
    assert ofertas == parse_catalog(html.decode("utf-8"), collected_at=AGORA)
    # Comprimido, o arquivo ocupa uma fração do original.
    assert (tmp_path / guardado.path).stat().st_size < len(html) / 5


# --- Cliente de repetição (reprocessamento) ---------------------------------

URL = "https://loja.test/ps5"


def catalogo(
    tmp_path: Path,
    status: int = 200,
    content_type: str = "text/html; charset=utf-8",
    corpo: bytes = "<html>Promoção</html>".encode(),
) -> list[dict]:
    """Guarda uma resposta e devolve o catálogo, como as linhas que viriam do banco."""
    arquivo = criar_arquivo(tmp_path)
    arquivo.record(URL, status, content_type, corpo)
    return [asdict(guardado) for guardado in arquivo.flush("kabum", run_id=1)]


def test_repete_a_resposta_guardada(tmp_path):
    cliente = ReplayClient(tmp_path, catalogo(tmp_path))
    assert cliente.get_text(URL) == "<html>Promoção</html>"


def test_monta_o_texto_pelo_charset_guardado(tmp_path):
    corpo = "<html>Promoção</html>".encode("latin-1")
    linhas = catalogo(tmp_path, content_type="text/html; charset=iso-8859-1", corpo=corpo)
    assert ReplayClient(tmp_path, linhas).get_text(URL) == "<html>Promoção</html>"


def test_endereco_que_nao_foi_guardado(tmp_path):
    cliente = ReplayClient(tmp_path, catalogo(tmp_path))
    with pytest.raises(ReplayError, match="nenhuma resposta guardada para https://loja.test/outra"):
        cliente.get_text("https://loja.test/outra")


def test_resposta_guardada_de_erro_nao_e_repetida(tmp_path):
    cliente = ReplayClient(tmp_path, catalogo(tmp_path, status=403, corpo=b"Cloudflare"))
    with pytest.raises(ReplayError, match="HTTP 403"):
        cliente.get_text(URL)


def test_arquivo_que_sumiu(tmp_path):
    linhas = catalogo(tmp_path)
    (tmp_path / linhas[0]["path"]).unlink()
    with pytest.raises(ReplayError, match="não encontrado"):
        ReplayClient(tmp_path, linhas).get_text(URL)


def test_arquivo_trocado_nao_confere_com_o_catalogo(tmp_path):
    linhas = catalogo(tmp_path)
    (tmp_path / linhas[0]["path"]).write_bytes(gzip.compress(b"<html>outra</html>"))
    with pytest.raises(ReplayError, match="sha256"):
        ReplayClient(tmp_path, linhas).get_text(URL)


def test_arquivo_corrompido(tmp_path):
    linhas = catalogo(tmp_path)
    (tmp_path / linhas[0]["path"]).write_bytes(b"isto nao e gzip")
    with pytest.raises(ReplayError, match="ilegível"):
        ReplayClient(tmp_path, linhas).get_text(URL)
