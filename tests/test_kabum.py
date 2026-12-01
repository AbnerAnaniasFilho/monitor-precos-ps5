"""Testes do coletor do KaBuM!.

A fixture é a página real de consoles PlayStation, salva em 01/12/2026 às 01:23 UTC.
Os testes não acessam a rede.
"""

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from monitor_ps5.collectors.base import ParseError
from monitor_ps5.collectors.kabum import CATALOG_URL, KabumCollector, parse_catalog
from monitor_ps5.models import ConsoleModel
from monitor_ps5.transform.classifier import classify

FIXTURE = Path(__file__).parent / "fixtures" / "kabum" / "consoles_playstation.html"
COLETADO_EM = datetime(2026, 12, 1, 1, 23, 59, tzinfo=UTC)  # quando a página foi salva


@pytest.fixture(scope="module")
def html() -> str:
    return FIXTURE.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def ofertas(html):
    return {oferta.store_product_id: oferta for oferta in parse_catalog(html, COLETADO_EM)}


def montar_pagina(*produtos: dict) -> str:
    """Monta uma página mínima no formato do KaBuM!, para testar casos que a fixture não tem."""
    catalogo = {"catalogServer": {"data": list(produtos), "meta": {"totalPagesCount": 1}}}
    next_data = {"props": {"pageProps": {"data": json.dumps(catalogo)}}}
    return f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(next_data)}</script>'


def produto(**alteracoes) -> dict:
    base = {
        "code": 1,
        "name": "Console PlayStation 5 Slim",
        "friendlyName": "console-playstation-5-slim",
        "sellerName": "KaBuM!",
        "price": 3999.0,
        "priceWithDiscount": 3599.1,
        "maxInstallment": "10x de R$ 399,90",
        "available": True,
        "flags": {"isOpenbox": False},
        "offer": None,
    }
    return base | alteracoes


# --- Página real ------------------------------------------------------------


def test_le_todos_os_produtos_da_pagina(ofertas):
    assert len(ofertas) == 32


def test_dados_basicos_da_oferta(ofertas):
    oferta = ofertas["1050570"]
    assert oferta.store == "kabum"
    assert oferta.title.startswith("Console Sony PlayStation 5 Edição Digital Slim")
    assert oferta.url.startswith("https://www.kabum.com.br/produto/1050570/console-sony")
    assert oferta.seller == "KaBuM!"
    assert oferta.collected_at == COLETADO_EM


def test_preco_pix_e_preco_no_cartao(ofertas):
    oferta = ofertas["1050570"]  # R$ 4.699,00 no cartão, R$ 4.370,07 no Pix
    assert oferta.cash_price_cents == 437007
    assert oferta.installments == 10
    assert oferta.installment_value_cents == 46990
    assert oferta.installment_total_cents == 469900
    assert oferta.interest_free is True


def test_oferta_relampago_substitui_o_preco_normal(ofertas):
    oferta = ofertas["934759"]  # normal R$ 5.114,07; na oferta, R$ 4.699,00
    assert oferta.cash_price_cents == 469900
    assert oferta.installment_total_cents == 469900


def test_oferta_relampago_vencida_volta_ao_preco_normal(html):
    depois_do_fim = datetime(2026, 12, 20, tzinfo=UTC)
    oferta = {o.store_product_id: o for o in parse_catalog(html, depois_do_fim)}["934759"]
    assert oferta.installment_total_cents == 511407


def test_parcela_arredondada_nao_e_confundida_com_juros(ofertas):
    oferta = ofertas["989702"]  # R$ 4.649,07 aparece como "10x de R$ 464,90"
    assert oferta.installment_value_cents == 46490
    assert oferta.interest_free is True
    assert oferta.installment_total_cents == 464907  # o valor cobrado de verdade


def test_titulos_reais_sao_classificados_corretamente(ofertas):
    aceitos = {}
    for codigo, oferta in ofertas.items():
        resultado = classify(oferta.title)
        if resultado.accepted:
            aceitos[codigo] = resultado.model
    # Os outros 25 produtos são PS3, PS4, controles, PlayStation Portal e um jogo.
    assert aceitos == {
        "934759": ConsoleModel.SLIM_DISC,  # "Com Leitor de Discos, SSD 1TB"
        "1049973": ConsoleModel.SLIM_DISC,  # "SSD 1TB, Leitor de Discos"
        "1050570": ConsoleModel.SLIM_DIGITAL,  # "Edição Digital Slim"
        "636960": ConsoleModel.PRO,
        "989702": ConsoleModel.UNIDENTIFIED,  # digital 825 GB: original ou Slim de 2025
        "934760": ConsoleModel.UNIDENTIFIED,
        "939943": ConsoleModel.UNIDENTIFIED,
    }


# --- Casos montados à mão ---------------------------------------------------


def test_ignora_produto_sem_estoque_e_open_box():
    pagina = montar_pagina(
        produto(code=1),
        produto(code=2, available=False),
        produto(code=3, flags={"isOpenbox": True}),
    )
    assert [o.store_product_id for o in parse_catalog(pagina, COLETADO_EM)] == ["1"]


def test_parcelamento_com_juros_usa_a_soma_das_parcelas():
    pagina = montar_pagina(
        produto(price=1000.0, priceWithDiscount=1000.0, maxInstallment="12x de R$ 95,00")
    )
    [oferta] = parse_catalog(pagina, COLETADO_EM)
    assert oferta.interest_free is False
    assert oferta.installment_total_cents == 114000  # 12 x R$ 95,00


def test_produto_sem_parcelamento():
    [oferta] = parse_catalog(montar_pagina(produto(maxInstallment="")), COLETADO_EM)
    assert oferta.installments is None
    assert oferta.installment_total_cents is None


def test_produto_com_dado_invalido_e_pulado_sem_derrubar_os_outros():
    pagina = montar_pagina(produto(code=1), produto(code=2, price=0, priceWithDiscount=0))
    assert [o.store_product_id for o in parse_catalog(pagina, COLETADO_EM)] == ["1"]


@pytest.mark.parametrize(
    "pagina",
    [
        "<html><body>Página nova da loja</body></html>",
        '<script id="__NEXT_DATA__" type="application/json">{"props": {}}</script>',
    ],
)
def test_pagina_em_formato_inesperado_gera_parse_error(pagina):
    with pytest.raises(ParseError):
        parse_catalog(pagina, COLETADO_EM)


# --- Coletor ----------------------------------------------------------------


class ClienteFalso:
    """Faz o papel do HttpClient: devolve sempre a mesma página."""

    def __init__(self, html: str) -> None:
        self.html = html
        self.urls: list[str] = []

    def get_text(self, url: str) -> str:
        self.urls.append(url)
        return self.html


def test_coletor_aceita_so_vendedores_permitidos(html):
    cliente = ClienteFalso(html)
    ofertas = KabumCollector(cliente).collect()
    assert cliente.urls == [CATALOG_URL]
    assert {o.seller for o in ofertas} == {"KaBuM!"}
    assert "939943" not in {o.store_product_id for o in ofertas}  # vendido pela Magalu


def test_coletor_com_outro_vendedor_liberado(html):
    coletor = KabumCollector(ClienteFalso(html), allowed_sellers=["KaBuM!", "Magalu"])
    assert "939943" in {o.store_product_id for o in coletor.collect()}
