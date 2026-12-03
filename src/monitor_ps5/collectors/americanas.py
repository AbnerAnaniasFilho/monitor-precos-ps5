"""Coletor da Americanas.

O site da Americanas roda na plataforma VTEX, que tem uma API pública de
catálogo: em vez de ler HTML, o coletor pede os produtos de uma categoria e
recebe JSON pronto. O robots.txt da Americanas permite o caminho /api/.

A Americanas é marketplace: o mesmo produto pode ter vários vendedores, cada um
com preço e estoque próprios. Cada vendedor com estoque vira uma oferta.
"""

import json
import logging
from collections.abc import Collection
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlencode

from monitor_ps5.collectors.base import Collector, ParseError
from monitor_ps5.http_client import HttpClient
from monitor_ps5.models import Offer
from monitor_ps5.transform.prices import to_cents

logger = logging.getLogger(__name__)

STORE = "americanas"
SEARCH_URL = "https://www.americanas.com.br/api/catalog_system/pub/products/search"
# Consoles e Games > Consoles Playstation > Playstation 5 (ids das categorias na VTEX).
# A categoria traz também alguns acessórios, que o classificador descarta depois.
PS5_CATEGORY = "C:/1979/2018/2023/"
PAGE_SIZE = 50  # o máximo que a API devolve por página
MAX_PAGES = 5  # trava de segurança: em 03/12/2026 a categoria tinha 2 páginas

# Bandeiras usadas para ler o parcelamento, em ordem de preferência. Cartões da
# própria loja ("Cartão Cliente A") ficam de fora: as condições deles não valem
# para qualquer cliente.
CARD_BRANDS = ("Visa", "Mastercard")


class AmericanasCollector(Collector):
    name = STORE

    def __init__(
        self, client: HttpClient, allowed_sellers: Collection[str] = ("AMERICANAS SA",)
    ) -> None:
        self._client = client
        self._allowed_sellers = set(allowed_sellers)

    def collect(self) -> list[Offer]:
        offers = parse_products(self._fetch_products(), collected_at=datetime.now(UTC))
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

    def _fetch_products(self) -> list[dict[str, Any]]:
        """Baixa a categoria inteira, uma página de 50 produtos por vez."""
        products: list[dict[str, Any]] = []
        for page in range(MAX_PAGES):
            start = page * PAGE_SIZE
            params = {"fq": PS5_CATEGORY, "_from": start, "_to": start + PAGE_SIZE - 1}
            batch = load_products(self._client.get_text(f"{SEARCH_URL}?{urlencode(params)}"))
            products += batch
            if len(batch) < PAGE_SIZE:  # página incompleta: era a última
                return products
        logger.warning(
            "a categoria tem mais páginas que o limite; o resto não foi lido",
            extra={"store": STORE, "max_pages": MAX_PAGES},
        )
        return products


def load_products(text: str) -> list[dict[str, Any]]:
    """Lê a resposta da API, que deve ser uma lista de produtos em JSON."""
    try:
        products = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ParseError(f"Americanas: a API não devolveu JSON ({exc})") from exc
    if not isinstance(products, list):
        raise ParseError("Americanas: a API devolveu JSON num formato inesperado")
    return products


def parse_products(products: list[dict[str, Any]], collected_at: datetime) -> list[Offer]:
    """Transforma os produtos da API em ofertas: uma por SKU e vendedor com estoque.

    Uma oferta com dado estranho é pulada e registrada no log, sem derrubar as outras.
    """
    offers = []
    for product in products:
        for item in product.get("items", []):  # item = SKU (ex.: uma cor do produto)
            for seller in item.get("sellers", []):
                # "commertialOffer" com "t" mesmo: é assim que a VTEX escreve.
                commercial = seller.get("commertialOffer", {})
                if not commercial.get("AvailableQuantity") or not commercial.get("Price"):
                    continue  # esse vendedor não tem estoque
                try:
                    offers.append(_to_offer(product, item, seller, collected_at))
                except (KeyError, TypeError, ValueError) as exc:
                    logger.warning(
                        "oferta ignorada: dado inesperado",
                        extra={
                            "store": STORE,
                            "product_id": product.get("productId"),
                            "error": repr(exc),
                        },
                    )
    return offers


def _to_offer(
    product: dict[str, Any], item: dict[str, Any], seller: dict[str, Any], collected_at: datetime
) -> Offer:
    commercial = seller["commertialOffer"]
    options = commercial.get("Installments", [])
    card_price = to_cents(commercial["Price"])
    pix_price = _pix_price(options)

    installments = installment_value = installment_total = interest_free = None
    plan = _card_plan(options)
    if plan is not None:
        installments = plan["NumberOfInstallments"]
        installment_value = to_cents(plan["Value"])
        installment_total = to_cents(plan["TotalValuePlusInterestRate"])
        interest_free = plan["InterestRate"] == 0

    return Offer(
        store=STORE,
        # O mesmo SKU pode ter mais de um vendedor, cada um com o seu preço.
        store_product_id=f"{item['itemId']}-{seller['sellerId']}",
        title=product["productName"],
        url=product["link"],
        cash_price_cents=pix_price if pix_price is not None else card_price,
        collected_at=collected_at,
        seller=seller["sellerName"],
        installments=installments,
        installment_value_cents=installment_value,
        installment_total_cents=installment_total,
        interest_free=interest_free,
    )


def _pix_price(options: list[dict[str, Any]]) -> int | None:
    """Preço no Pix, que costuma ter desconto. None se a oferta não aceita Pix."""
    for option in options:
        if option.get("PaymentSystemName") == "Pix":
            return to_cents(option["Value"])
    return None


def _card_plan(options: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Escolhe o parcelamento no cartão que vale para o alerta.

    A API lista todas as opções de cada bandeira (1x, 2x, ..., 12x). Vale o maior
    parcelamento sem juros. Se não houver parcelamento sem juros, vale o maior com
    juros, e aí o total parcelado fica acima do preço.
    """
    plans: list[dict[str, Any]] = []
    for brand in CARD_BRANDS:
        plans = [option for option in options if option.get("PaymentSystemName") == brand]
        if plans:
            break
    if not plans:
        return None
    interest_free = [p for p in plans if p["InterestRate"] == 0 and p["NumberOfInstallments"] > 1]
    return max(interest_free or plans, key=lambda p: p["NumberOfInstallments"])
