"""Testes do Telegram. Nenhum acessa a rede: o httpx.MockTransport faz o papel da API."""

import json
from datetime import UTC, datetime

import httpx
import pytest

from monitor_ps5.alerts.telegram import (
    TelegramBot,
    TelegramError,
    format_alert,
    format_restock_alert,
)
from monitor_ps5.models import ConsoleModel, Offer

TOKEN = "123456:TOKEN-DE-TESTE"


def criar_oferta(**alteracoes) -> Offer:
    dados = {
        "store": "kabum",
        "store_product_id": "1050570",
        "title": "Console Sony PlayStation 5 Edição Digital Slim",
        "url": "https://www.kabum.com.br/produto/1050570/console",
        "cash_price_cents": 329900,
        "collected_at": datetime(2026, 12, 1, 15, 0, tzinfo=UTC),
        "seller": "KaBuM!",
        "installments": 10,
        "installment_value_cents": 34990,
        "installment_total_cents": 349900,
        "interest_free": True,
        "model": ConsoleModel.SLIM_DIGITAL,
    }
    return Offer(**(dados | alteracoes))


# --- Texto do alerta --------------------------------------------------------


def test_alerta_mostra_modelo_precos_loja_limite_e_link():
    texto = format_alert(criar_oferta(), price_limit_cents=350000)
    assert "<b>PS5 Slim Digital</b>" in texto
    assert "<b>R$ 3.499,00</b> no cartão (10x de R$ 349,90 sem juros)" in texto
    assert "R$ 3.299,00 à vista" in texto
    assert "KaBuM!" in texto
    assert "Seu limite: R$ 3.500,00" in texto
    assert '<a href="https://www.kabum.com.br/produto/1050570/console">' in texto


def test_alerta_avisa_quando_o_parcelamento_tem_juros():
    texto = format_alert(criar_oferta(interest_free=False), price_limit_cents=350000)
    assert "com juros" in texto


def test_alerta_mostra_vendedor_quando_nao_e_a_propria_loja():
    texto = format_alert(criar_oferta(seller="Magalu"), price_limit_cents=350000)
    assert "KaBuM! (vendido por Magalu)" in texto


def test_alerta_da_americanas_vendido_pela_magalu():
    oferta = criar_oferta(store="americanas", seller="Magazine Luiza")
    texto = format_alert(oferta, price_limit_cents=350000)
    assert "Americanas (vendido por Magazine Luiza)" in texto


def test_alerta_da_pichau_nao_repete_o_vendedor():
    texto = format_alert(criar_oferta(store="pichau", seller="Pichau"), price_limit_cents=350000)
    assert "🏪 Pichau\n" in texto  # a loja é a própria vendedora: sem "(vendido por ...)"


def test_alerta_escapa_caracteres_especiais_do_html():
    texto = format_alert(criar_oferta(title="PS5 Slim & Controle <Extra>"), 350000)
    assert "PS5 Slim &amp; Controle &lt;Extra&gt;" in texto


def test_alerta_exige_total_parcelado():
    with pytest.raises(ValueError):
        format_alert(criar_oferta(installment_total_cents=None), 350000)


def test_aviso_de_volta_ao_estoque():
    oferta = criar_oferta(installment_total_cents=469900, installment_value_cents=46990)
    texto = format_restock_alert(oferta, price_limit_cents=350000, seen_before=True)
    assert texto.startswith("📦 <b>PS5 Slim Digital</b> voltou ao estoque!")
    # O corpo é o mesmo do alerta de preço: parcelas, à vista, loja, limite e link.
    assert "<b>R$ 4.699,00</b> no cartão (10x de R$ 469,90 sem juros)" in texto
    assert "R$ 3.299,00 à vista" in texto
    assert "🏪 KaBuM!" in texto
    assert "Seu limite: R$ 3.500,00" in texto
    assert '<a href="https://www.kabum.com.br/produto/1050570/console">' in texto


def test_aviso_de_modelo_que_nunca_tinha_aparecido_na_loja():
    texto = format_restock_alert(criar_oferta(), 350000, seen_before=False)
    assert "apareceu no estoque!" in texto
    assert "voltou" not in texto


def test_aviso_de_estoque_sem_parcelamento_mostra_so_o_preco_a_vista():
    oferta = criar_oferta(
        installments=None, installment_value_cents=None, installment_total_cents=None
    )
    texto = format_restock_alert(oferta, 350000, seen_before=True)
    assert "no cartão" not in texto
    assert "R$ 3.299,00 à vista" in texto


def test_aviso_de_estoque_exige_oferta_classificada():
    with pytest.raises(ValueError):
        format_restock_alert(criar_oferta(model=None), 350000, seen_before=True)


# --- Envio pela API ----------------------------------------------------------


class ApiFalsa:
    """Faz o papel da API do Telegram e guarda as requisições recebidas."""

    def __init__(self, resposta: dict | Exception) -> None:
        self.resposta = resposta
        self.requisicoes: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requisicoes.append(request)
        if isinstance(self.resposta, Exception):
            raise self.resposta
        return httpx.Response(200, json=self.resposta)


def criar_bot(api: ApiFalsa) -> TelegramBot:
    http = httpx.Client(transport=httpx.MockTransport(api))
    return TelegramBot(TOKEN, chat_id="42", http=http)


def test_envia_mensagem_para_o_chat_configurado():
    api = ApiFalsa({"ok": True, "result": {}})
    criar_bot(api).send_message("<b>oi</b>")

    [requisicao] = api.requisicoes
    assert requisicao.url.path == f"/bot{TOKEN}/sendMessage"
    assert json.loads(requisicao.content) == {
        "chat_id": "42",
        "text": "<b>oi</b>",
        "parse_mode": "HTML",
    }


def test_erro_da_api_vira_telegram_error_com_a_descricao():
    api = ApiFalsa({"ok": False, "description": "Bad Request: chat not found"})
    with pytest.raises(TelegramError, match="chat not found"):
        criar_bot(api).send_message("oi")


def test_erro_de_rede_nao_vaza_o_token():
    api = ApiFalsa(httpx.ConnectError(f"falhou em https://api.telegram.org/bot{TOKEN}/"))
    with pytest.raises(TelegramError) as erro:
        criar_bot(api).send_message("oi")
    assert TOKEN not in str(erro.value)
    assert erro.value.__suppress_context__  # o traceback não mostra a exceção original


def test_get_updates_devolve_as_mensagens_recebidas():
    mensagem = {"update_id": 1, "message": {"chat": {"id": 42}, "text": "oi"}}
    api = ApiFalsa({"ok": True, "result": [mensagem]})
    assert criar_bot(api).get_updates() == [mensagem]
    assert json.loads(api.requisicoes[0].content) == {}  # sem offset: tudo o que está guardado


def test_get_updates_com_offset_pede_so_as_mensagens_novas():
    api = ApiFalsa({"ok": True, "result": []})
    criar_bot(api).get_updates(offset=8)
    assert json.loads(api.requisicoes[0].content) == {"offset": 8}
