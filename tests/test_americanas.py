"""Testes do coletor da Americanas.

A fixture é um pedaço da resposta real da API para a categoria Playstation 5,
salva em 03/12/2026 às 02:22 UTC: os 5 produtos que tinham estoque e 3 consoles
sem estoque, sem nenhuma alteração nos dados. Os testes não acessam a rede.
"""

import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from monitor_ps5.collectors.americanas import (
    PAGE_SIZE,
    PS5_CATEGORY,
    AmericanasCollector,
    load_products,
    parse_products,
)
from monitor_ps5.collectors.base import ParseError
from monitor_ps5.http_client import HttpClient
from monitor_ps5.models import ConsoleModel
from monitor_ps5.transform.classifier import RejectionReason, classify

FIXTURE = Path(__file__).parent / "fixtures" / "americanas" / "ps5_categoria.json"
COLETADO_EM = datetime(2026, 12, 3, 2, 22, 6, tzinfo=UTC)  # quando a resposta foi salva


@pytest.fixture(scope="module")
def texto_fixture() -> str:
    return FIXTURE.read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def ofertas(texto_fixture):
    produtos = load_products(texto_fixture)
    return {o.store_product_id: o for o in parse_products(produtos, COLETADO_EM)}


def opcao(sistema: str, parcelas: int, valor: float, total: float, juros: float = 0.0) -> dict:
    """Uma opção de pagamento no formato da VTEX."""
    return {
        "PaymentSystemName": sistema,
        "NumberOfInstallments": parcelas,
        "Value": valor,
        "TotalValuePlusInterestRate": total,
        "InterestRate": juros,
    }


def produto(*opcoes: dict, preco: float = 4000.0, estoque: int = 1, vendedor="AMERICANAS SA"):
    """Um produto mínimo no formato da API, para testar casos que a fixture não tem."""
    return {
        "productId": "1",
        "productName": "Console PlayStation 5 Slim Digital",
        "link": "https://www.americanas.com.br/console-ps5/p",
        "items": [
            {
                "itemId": "10",
                "sellers": [
                    {
                        "sellerId": "1",
                        "sellerName": vendedor,
                        "commertialOffer": {
                            "Price": preco,
                            "AvailableQuantity": estoque,
                            "Installments": list(opcoes),
                        },
                    }
                ],
            }
        ],
    }


def oferta_de(*opcoes: dict, **kwargs):
    [oferta] = parse_products([produto(*opcoes, **kwargs)], COLETADO_EM)
    return oferta


# --- Resposta real ----------------------------------------------------------


def test_so_vira_oferta_quem_tem_estoque(ofertas):
    # 5 produtos com estoque, todos vendidos pela Magazine Luiza; os vendedores
    # sem estoque (AMERICANAS SA com quantidade 0) e os 3 consoles esgotados ficam de fora.
    assert sorted(ofertas) == [
        "8779186-magazineluiza",
        "8779187-magazineluiza",
        "8779196-magazineluiza",
        "8779338-magazineluiza",
        "8779339-magazineluiza",
    ]


def test_le_precos_e_parcelamento(ofertas):
    oferta = ofertas["8779196-magazineluiza"]
    assert oferta.store == "americanas"
    assert oferta.title == "Console PlayStation 5 Edição Digital 825GB 1 Controle Branco Sony"
    assert oferta.url == (
        "https://www.americanas.com.br/"
        "playstation-5-edicao-digital-825gb-1-controle-branco-sony-8299917/p"
    )
    assert oferta.seller == "Magazine Luiza"
    assert oferta.cash_price_cents == 450205  # Pix com 5% de desconto
    # Visa: até 8x sem juros; 9x a 12x têm juros de 1,84% a.m. Vale o maior sem juros.
    assert oferta.installments == 8
    assert oferta.installment_value_cents == 59237
    assert oferta.installment_total_cents == 473900
    assert oferta.interest_free is True
    assert oferta.collected_at == COLETADO_EM


@pytest.mark.parametrize(
    ("codigo", "modelo"),
    [
        ("8779187-magazineluiza", ConsoleModel.SLIM_DISC),  # "Slim Disk 1TB ... com 2 Jogos"
        ("8779186-magazineluiza", ConsoleModel.UNIDENTIFIED),  # "Edição Digital 825GB": ambíguo
    ],
)
def test_titulos_reais_de_console_sao_aceitos(ofertas, codigo, modelo):
    resultado = classify(ofertas[codigo].title)
    assert resultado.accepted
    assert resultado.model == modelo


@pytest.mark.parametrize(
    "codigo",
    ["8779338-magazineluiza", "8779339-magazineluiza"],  # PlayStation Portal e controle
)
def test_acessorios_reais_sao_rejeitados_pelo_classificador(ofertas, codigo):
    assert classify(ofertas[codigo].title).rejection == RejectionReason.ACCESSORY


# --- Casos que a fixture não tem ----------------------------------------------


def test_sem_parcelamento_sem_juros_vale_o_maior_com_juros():
    oferta = oferta_de(
        opcao("Visa", 1, 4000.0, 4000.0),
        opcao("Visa", 10, 439.6, 4396.0, juros=1.99),
    )
    assert oferta.installments == 10
    assert oferta.installment_total_cents == 439600
    assert oferta.interest_free is False


def test_cartao_da_propria_loja_e_ignorado():
    oferta = oferta_de(
        opcao("Cartão Cliente A", 12, 333.33, 4000.0),  # 12x sem juros, só para quem tem o cartão
        opcao("Visa", 8, 500.0, 4000.0),
    )
    assert oferta.installments == 8


def test_usa_mastercard_quando_nao_ha_visa():
    oferta = oferta_de(opcao("Mastercard", 10, 400.0, 4000.0))
    assert oferta.installments == 10


def test_sem_cartao_fica_sem_parcelamento():
    oferta = oferta_de(opcao("Pix", 1, 3800.0, 3800.0))
    assert oferta.installments is None
    assert oferta.installment_total_cents is None
    assert oferta.cash_price_cents == 380000


def test_sem_pix_o_preco_a_vista_e_o_preco_normal():
    oferta = oferta_de(opcao("Visa", 10, 400.0, 4000.0), preco=4000.0)
    assert oferta.cash_price_cents == 400000


def test_oferta_com_dado_estranho_e_pulada_sem_derrubar_as_outras():
    quebrado = produto(opcao("Visa", 10, "abc", 4000.0))  # valor da parcela inválido
    bom = produto(opcao("Visa", 10, 400.0, 4000.0))
    bom["items"][0]["itemId"] = "20"
    ofertas = parse_products([quebrado, bom], COLETADO_EM)
    assert [o.store_product_id for o in ofertas] == ["20-1"]


@pytest.mark.parametrize("texto", ["<html>erro</html>", '{"erro": "formato novo"}'])
def test_resposta_fora_do_formato_levanta_parse_error(texto):
    with pytest.raises(ParseError):
        load_products(texto)


# --- Coletor com paginação --------------------------------------------------


class ApiFalsa:
    """Simula a API da Americanas: entrega a categoria em páginas, como a de verdade."""

    def __init__(self, paginas: list[list[dict]]) -> None:
        self.paginas = paginas
        self.pedidos: list[httpx.QueryParams] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404)  # sem robots.txt: tudo liberado
        self.pedidos.append(request.url.params)
        numero = int(request.url.params["_from"]) // PAGE_SIZE
        pagina = self.paginas[numero] if numero < len(self.paginas) else []
        return httpx.Response(206, json=pagina)  # a VTEX responde 206 em páginas parciais


def coletor(api: ApiFalsa, **kwargs) -> AmericanasCollector:
    cliente = HttpClient(
        transport=httpx.MockTransport(api), sleep=lambda _: None, delay_between_requests_seconds=0
    )
    return AmericanasCollector(cliente, **kwargs)


def esgotado(codigo: int) -> dict:
    return produto(estoque=0) | {"productId": str(codigo)}


def test_coletor_le_as_paginas_ate_a_ultima_e_filtra_vendedores(texto_fixture):
    pagina_cheia = [esgotado(i) for i in range(PAGE_SIZE)]
    api = ApiFalsa([pagina_cheia, load_products(texto_fixture)])

    ofertas = coletor(api, allowed_sellers=["Magazine Luiza"]).collect()

    assert len(ofertas) == 5
    assert [p["_from"] for p in api.pedidos] == ["0", "50"]  # parou na página incompleta
    assert all(p["fq"] == PS5_CATEGORY for p in api.pedidos)


def test_coletor_so_aceita_os_vendedores_configurados(texto_fixture):
    api = ApiFalsa([load_products(texto_fixture)])
    assert coletor(api, allowed_sellers=["AMERICANAS SA"]).collect() == []


def test_coletor_para_no_limite_de_paginas():
    pagina_cheia = [esgotado(i) for i in range(PAGE_SIZE)]
    api = ApiFalsa([pagina_cheia] * 10)
    coletor(api).collect()
    assert len(api.pedidos) == 5  # MAX_PAGES


def test_fixture_e_json_valido_da_categoria_ps5(texto_fixture):
    # Garante que a fixture continua sendo a resposta da categoria certa.
    for produto_real in json.loads(texto_fixture):
        assert "/1979/2018/2023/" in produto_real["categoriesIds"]
