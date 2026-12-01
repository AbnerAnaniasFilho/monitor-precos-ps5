"""Coletor do KaBuM!.

A página de categoria do KaBuM! é feita em Next.js, que embute os dados dos
produtos num JSON dentro da própria página (<script id="__NEXT_DATA__">).
Ler esse JSON é mais estável do que procurar preços no HTML com seletores CSS,
que quebram sempre que a loja muda o visual.
"""

import json
import logging
import re
from collections.abc import Collection
from datetime import UTC, datetime
from typing import Any

from bs4 import BeautifulSoup

from monitor_ps5.collectors.base import Collector, ParseError
from monitor_ps5.http_client import HttpClient
from monitor_ps5.models import Offer
from monitor_ps5.transform.prices import brl_to_cents, to_cents

logger = logging.getLogger(__name__)

STORE = "kabum"
# Categoria de consoles PlayStation, sem parâmetros na URL: o robots.txt do
# KaBuM! proíbe buscas com "?" e ordenações. PS3, PS4 e acessórios que vierem
# junto são descartados depois, pelo classificador.
CATALOG_URL = "https://www.kabum.com.br/gamer/playstation/consoles-playstation"
PRODUCT_URL = "https://www.kabum.com.br/produto/{code}/{slug}"

# "10x de R$ 469,90" -> parcelas = "10", valor = "R$ 469,90"
_INSTALLMENT = re.compile(r"(\d+)x de (R\$\s*[\d.,]+)")


class KabumCollector(Collector):
    name = STORE

    def __init__(self, client: HttpClient, allowed_sellers: Collection[str] = ("KaBuM!",)) -> None:
        self._client = client
        self._allowed_sellers = set(allowed_sellers)

    def collect(self) -> list[Offer]:
        html = self._client.get_text(CATALOG_URL)
        offers = parse_catalog(html, collected_at=datetime.now(UTC))
        accepted = [offer for offer in offers if offer.seller in self._allowed_sellers]
        logger.info(
            "ofertas lidas",
            extra={
                "store": STORE,
                "total": len(offers),
                "other_sellers": len(offers) - len(accepted),
            },
        )
        return accepted


def parse_catalog(html: str, collected_at: datetime) -> list[Offer]:
    """Extrai as ofertas da página de categoria do KaBuM!.

    Ignora produtos sem estoque e "open box" (produto de vitrine). Um produto com
    dado estranho é pulado e registrado no log, sem derrubar os outros.
    """
    offers = []
    for product in _extract_products(html):
        if not product.get("available") or product.get("flags", {}).get("isOpenbox"):
            continue
        try:
            offers.append(_to_offer(product, collected_at))
        except (KeyError, TypeError, ValueError) as exc:
            logger.warning(
                "produto ignorado: dado inesperado",
                extra={"store": STORE, "code": product.get("code"), "error": repr(exc)},
            )
    return offers


def _extract_products(html: str) -> list[dict[str, Any]]:
    script = BeautifulSoup(html, "lxml").find("script", id="__NEXT_DATA__")
    if script is None or not script.string:
        raise ParseError("KaBuM!: <script id='__NEXT_DATA__'> não encontrado na página")
    try:
        next_data = json.loads(script.string)
        # O campo "data" é um texto que contém outro JSON, por isso o segundo json.loads.
        catalog = json.loads(next_data["props"]["pageProps"]["data"])["catalogServer"]
        products = catalog["data"]
        total_pages = catalog["meta"]["totalPagesCount"]
    except (json.JSONDecodeError, KeyError, TypeError) as exc:
        raise ParseError(f"KaBuM!: JSON da página num formato inesperado ({exc!r})") from exc
    if total_pages > 1:
        logger.warning(
            "categoria tem mais de uma página; só a primeira foi lida",
            extra={"store": STORE, "total_pages": total_pages},
        )
    return products


def _to_offer(product: dict[str, Any], collected_at: datetime) -> Offer:
    card_price, cash_price = _current_prices(product, collected_at)
    installments, installment_value = _parse_installments(product.get("maxInstallment"))

    installment_total = None
    interest_free = None
    if installments is not None and installment_value is not None:
        summed = installments * installment_value
        # A loja arredonda a parcela para baixo: R$ 4.649,07 em 10x aparece como
        # "10x de R$ 464,90" (soma R$ 4.649,00). Por isso a tolerância de 1 centavo
        # por parcela. Se a soma passa disso, há juros, e o total é a soma.
        interest_free = summed <= card_price + installments
        installment_total = card_price if interest_free else summed

    return Offer(
        store=STORE,
        store_product_id=str(product["code"]),
        title=product["name"],
        url=PRODUCT_URL.format(code=product["code"], slug=product["friendlyName"]),
        cash_price_cents=cash_price,
        collected_at=collected_at,
        seller=product.get("sellerName"),
        installments=installments,
        installment_value_cents=installment_value,
        installment_total_cents=installment_total,
        interest_free=interest_free,
    )


def _current_prices(product: dict[str, Any], collected_at: datetime) -> tuple[int, int]:
    """Devolve (preço no cartão, preço à vista no Pix) em centavos.

    Se houver uma oferta relâmpago ("OFERTAS KABUM") valendo no momento da coleta,
    os preços dela substituem os normais. Preços exclusivos do KaBuM! Prime e
    cupons são ignorados, porque não valem para qualquer cliente.
    """
    offer = product.get("offer")
    if offer and offer["startsAt"] <= collected_at.timestamp() < offer["endsAt"]:
        return to_cents(offer["price"]), to_cents(offer["priceWithDiscount"])
    return to_cents(product["price"]), to_cents(product["priceWithDiscount"])


def _parse_installments(text: str | None) -> tuple[int | None, int | None]:
    """Lê o parcelamento: "10x de R$ 469,90" -> (10, 46990). Sem parcelamento -> (None, None)."""
    match = _INSTALLMENT.search(text or "")
    if match is None:
        return None, None
    return int(match.group(1)), brl_to_cents(match.group(2))
