"""Mensagens pelo bot do Telegram (documentação da API: https://core.telegram.org/bots/api)."""

import html
from typing import Any

import httpx

from monitor_ps5.models import Offer
from monitor_ps5.transform.prices import cents_to_brl

API_URL = "https://api.telegram.org/bot{token}/{method}"

# Nome de cada loja para exibir na mensagem (a chave é o Offer.store).
STORE_NAMES = {
    "kabum": "KaBuM!",
    "magalu": "Magazine Luiza",
    "amazon": "Amazon",
    "mercado_livre": "Mercado Livre",
}


class TelegramError(Exception):
    """A chamada à API do Telegram falhou."""


class TelegramBot:
    """Fala com a API de bots do Telegram.

    Cuidado: o token vai dentro da URL da API. Por isso nenhum erro nem log
    deste módulo mostra a URL, só o nome do método chamado.
    """

    def __init__(self, token: str, chat_id: str, http: httpx.Client) -> None:
        self._token = token
        self._chat_id = chat_id
        self._http = http

    def send_message(self, text: str) -> None:
        """Envia uma mensagem (em HTML) para o chat configurado."""
        self._call("sendMessage", {"chat_id": self._chat_id, "text": text, "parse_mode": "HTML"})

    def get_updates(self, offset: int | None = None) -> list[dict[str, Any]]:
        """Mensagens recebidas pelo bot (o Telegram guarda por até 24 horas).

        Cada mensagem vem com um `update_id` crescente. Passar `offset` igual ao
        último update_id lido + 1 confirma a leitura: o Telegram descarta as
        anteriores e só devolve as novas.
        """
        payload = {} if offset is None else {"offset": offset}
        return self._call("getUpdates", payload)

    def _call(self, method: str, payload: dict[str, Any]) -> Any:
        url = API_URL.format(token=self._token, method=method)
        try:
            response = self._http.post(url, json=payload)
            data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            # "from None" tira do traceback a exceção original, que pode conter a URL com o token.
            raise TelegramError(f"{method}: {type(exc).__name__}") from None
        if not data.get("ok"):
            raise TelegramError(f"{method}: {data.get('description', 'erro desconhecido')}")
        return data["result"]


def format_alert(offer: Offer, price_limit_cents: int) -> str:
    """Monta o texto do alerta, em HTML (o Telegram aceita tags simples como <b> e <a>)."""
    if offer.model is None or offer.installment_total_cents is None:
        raise ValueError("o alerta precisa de uma oferta classificada e com total parcelado")

    store = STORE_NAMES.get(offer.store, offer.store)
    installments = ""
    if offer.installments and offer.installment_value_cents:
        installments = f" ({offer.installments}x de {cents_to_brl(offer.installment_value_cents)}"
        if offer.interest_free is not None:
            installments += " sem juros" if offer.interest_free else " com juros"
        installments += ")"

    lines = [
        f"🎮 <b>{offer.model.label}</b> dentro do seu limite!",
        "",
        f"💳 <b>{cents_to_brl(offer.installment_total_cents)}</b> no cartão{installments}",
        f"💰 {cents_to_brl(offer.cash_price_cents)} à vista",
        f"🏪 {html.escape(store)}",
    ]
    if offer.seller and offer.seller != store:
        lines[-1] += f" (vendido por {html.escape(offer.seller)})"
    lines += [
        f"🎯 Seu limite: {cents_to_brl(price_limit_cents)}",
        "",
        # html.escape: um "&" ou "<" no título quebraria o HTML da mensagem.
        f'<a href="{html.escape(offer.url)}">{html.escape(offer.title)}</a>',
    ]
    return "\n".join(lines)
