"""Testes do coletor da Pichau.

A fixture é a página real da categoria de consoles, salva em 04/12/2026 às 00:44 UTC
e reduzida aos scripts de dados do Next.js (o conteúdo deles não foi alterado).
Naquele momento os 8 PS5 estavam esgotados e só o Nintendo Switch 2 tinha estoque:
os testes de preço partem de um PS5 real da fixture, com o estoque trocado.
Os testes não acessam a rede.
"""

import json
import logging
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from monitor_ps5.collectors.base import ParseError
from monitor_ps5.collectors.pichau import (
    CATALOG_URL,
    PichauCollector,
    load_products,
    parse_products,
)
from monitor_ps5.http_client import HttpClient
from monitor_ps5.models import ConsoleModel, Offer
from monitor_ps5.transform.classifier import RejectionReason, classify

FIXTURE = Path(__file__).parent / "fixtures" / "pichau" / "consoles.html"
COLETADO_EM = datetime(2026, 12, 4, 0, 44, 50, tzinfo=UTC)  # quando a página foi salva

# robots.txt real da Pichau (04/12/2026): proíbe qualquer endereço com "?".
ROBOTS_DA_PICHAU = """User-Agent: *
Allow: /
Disallow: /api/
Disallow: /account/
Disallow: /checkout
Disallow: /*?*
"""


@pytest.fixture(scope="module")
def html() -> str:
    return FIXTURE.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def produtos(html) -> dict[str, dict]:
    return {produto["sku"]: produto for produto in load_products(html)}


def em_estoque(produto: dict, **alteracoes) -> dict:
    """Cópia do produto com estoque (o | cria um dicionário novo, sem mexer no original)."""
    return produto | {"stock_status": "IN_STOCK"} | alteracoes


def com_precos(produto: dict, **precos) -> dict:
    return em_estoque(produto, pichau_prices=produto["pichau_prices"] | precos)


def oferta_de(produto: dict) -> Offer:
    [oferta] = parse_products([produto], COLETADO_EM)
    return oferta


def montar_pagina(*itens: dict, total_pages: int = 1) -> str:
    """Página mínima no formato do Next.js, com os dados divididos em dois pedaços."""
    produtos = {"items": list(itens), "page_info": {"total_pages": total_pages}}
    # separators sem espaço: é assim que o Next.js escreve o JSON.
    dados = '5:["$","div",null,' + json.dumps({"products": produtos}, separators=(",", ":"))
    meio = len(dados) // 2  # o corte cai no meio do JSON, como pode acontecer na página real
    scripts = [
        f"<script>self.__next_f.push([1,{json.dumps(pedaco)}])</script>"
        for pedaco in (dados[:meio], dados[meio:] + "]\n")
    ]
    return "<html><body>" + "".join(scripts) + "</body></html>"


# --- Página real --------------------------------------------------------------


def test_le_todos_os_produtos_da_pagina(produtos):
    assert len(produtos) == 18
    assert sum("Playstation 5" in p["name"] for p in produtos.values()) == 8


def test_so_vira_oferta_quem_tem_estoque(produtos):
    ofertas = parse_products(list(produtos.values()), COLETADO_EM)
    assert [o.store_product_id for o in ofertas] == ["BBESKB64D"]  # o Switch 2


def test_le_precos_e_parcelamento(produtos):
    oferta = oferta_de(em_estoque(produtos["1000038914"]))
    assert oferta.store == "pichau"
    assert oferta.seller == "Pichau"
    assert oferta.title.startswith("Console Sony Playstation 5 Slim, Edicao Digital, SSD 1TB")
    assert oferta.url == (
        "https://www.pichau.com.br/console-sony-playstation-5-slim-edicao-digital-ssd-1tb-"
        "com-controle-sem-fio-dualsense-com-2-jogos-digitais-branco-1000038914"
    )
    assert oferta.cash_price_cents == 379999  # Pix, 15% abaixo do cartão
    assert oferta.installments == 12
    assert oferta.installment_value_cents == 37255
    assert oferta.installment_total_cents == 447058  # o preço no cartão
    assert oferta.interest_free is True
    assert oferta.collected_at == COLETADO_EM


def test_parcela_arredondada_para_cima_nao_e_confundida_com_juros(produtos):
    # R$ 8.999,99 em 12x aparece como "12x de R$ 750,00": a soma passa 1 centavo.
    oferta = oferta_de(em_estoque(produtos["1000046552"]))
    assert oferta.installment_value_cents == 75000
    assert oferta.interest_free is True
    assert oferta.installment_total_cents == 899999


def test_titulos_reais_sao_classificados_corretamente(produtos):
    aceitos = {}
    for sku, produto in produtos.items():
        resultado = classify(produto["name"])
        if resultado.accepted:
            aceitos[sku] = resultado.model
    # Os outros 10 produtos são consoles da Nintendo e controles.
    assert aceitos == {
        "1000049907": ConsoleModel.UNIDENTIFIED,  # "Edicao Digital, SSD 825GB": ambíguo
        "1000049892": ConsoleModel.SLIM_DISC,
        "1000050613": ConsoleModel.SLIM_DISC,
        "1000038858": ConsoleModel.SLIM_DISC,
        "1000050614": ConsoleModel.SLIM_DIGITAL,  # "Slim, Edicao Digital": escrito sem acento
        "1000038894": ConsoleModel.SLIM_DIGITAL,
        "1000038914": ConsoleModel.SLIM_DIGITAL,
        "1000046552": ConsoleModel.PRO,
    }


def test_controle_real_e_rejeitado_pelo_classificador(produtos):
    assert classify(produtos["1000039935"]["name"]).rejection == RejectionReason.ACCESSORY


# --- Casos que a fixture não tem ----------------------------------------------


def test_ignora_open_box(produtos):
    assert parse_products([em_estoque(produtos["1000038914"], is_openbox=1)], COLETADO_EM) == []


def test_parcelamento_com_juros_usa_a_soma_das_parcelas(produtos):
    produto = com_precos(
        produtos["1000038914"], final_price=1000.0, max_installments=12, min_installment_price=95.0
    )
    oferta = oferta_de(produto)
    assert oferta.interest_free is False
    assert oferta.installment_total_cents == 114000  # 12 x R$ 95,00


def test_produto_sem_parcelamento(produtos):
    oferta = oferta_de(com_precos(produtos["1000038914"], max_installments=None))
    assert oferta.installments is None
    assert oferta.installment_value_cents is None
    assert oferta.installment_total_cents is None


def test_produto_com_dado_invalido_e_pulado_sem_derrubar_os_outros(produtos):
    quebrado = com_precos(produtos["1000038914"], final_price="abc")
    bom = em_estoque(produtos["1000046552"])
    ofertas = parse_products([quebrado, bom], COLETADO_EM)
    assert [o.store_product_id for o in ofertas] == ["1000046552"]


def test_junta_os_pedacos_e_desfaz_os_escapes(produtos):
    produto = em_estoque(produtos["1000046552"], name='Console PS5 Pro "Edição" 2TB')
    [lido] = load_products(montar_pagina(produto))
    assert lido["name"] == 'Console PS5 Pro "Edição" 2TB'  # aspas e acento voltam ao normal


def test_mais_de_uma_pagina_e_avisado_no_log(produtos, caplog):
    with caplog.at_level(logging.WARNING):
        load_products(montar_pagina(total_pages=2))
    assert "mais de uma página" in caplog.text


@pytest.mark.parametrize(
    "pagina",
    [
        "<html><body>Página nova da loja</body></html>",
        '<script>self.__next_f.push([1,"0:{\\"outra_coisa\\":1}"])</script>',
        '<script>self.__next_f.push([1,"\\"products\\":{\\"items\\":[{"])</script>',
    ],
    ids=["sem dados do Next.js", "sem produtos", "JSON cortado"],
)
def test_pagina_fora_do_formato_levanta_parse_error(pagina):
    with pytest.raises(ParseError):
        load_products(pagina)


# --- Coletor ------------------------------------------------------------------


def test_coletor_baixa_a_categoria_respeitando_o_robots_txt(html):
    pedidos = []

    def loja(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text=ROBOTS_DA_PICHAU)
        pedidos.append(str(request.url))
        return httpx.Response(200, text=html)

    cliente = HttpClient(
        transport=httpx.MockTransport(loja), sleep=lambda _: None, delay_between_requests_seconds=0
    )
    ofertas = PichauCollector(cliente).collect()

    assert pedidos == [CATALOG_URL]  # sem "?" no endereço, o robots.txt permite
    assert [o.store_product_id for o in ofertas] == ["BBESKB64D"]
