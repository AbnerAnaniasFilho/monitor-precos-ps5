"""Coletor da Pichau.

A página de categoria da Pichau é feita com a versão nova do Next.js. Os dados não
ficam num <script id="__NEXT_DATA__"> como no KaBuM!, mas em pedaços de texto
passados para self.__next_f.push([1, "..."]). Juntando os pedaços, aparece o
objeto "products" da página, com preço no Pix, preço no cartão e parcelamento de
cada produto. Esse formato é interno do Next.js, então é o primeiro lugar a olhar
se a coleta da Pichau começar a dar erro.

O robots.txt da Pichau proíbe endereços com "?", inclusive a paginação. A
categoria de consoles cabe numa página só (em 04/12/2026, 18 produtos).
A Pichau vende só os próprios produtos: não é marketplace.
"""

import json
import logging
import re
from datetime import UTC, datetime
from typing import Any

from monitor_ps5.collectors.base import Collector, ParseError
from monitor_ps5.http_client import HttpClient
from monitor_ps5.models import Offer
from monitor_ps5.transform.prices import card_installment_total, to_cents

logger = logging.getLogger(__name__)

STORE = "pichau"
SELLER = "Pichau"
# Todos os consoles (PS5, Xbox, Switch) e alguns controles; o classificador
# descarta depois o que não for PS5.
CATALOG_URL = "https://www.pichau.com.br/video-games/consoles"
PRODUCT_URL = "https://www.pichau.com.br/{url_key}"

# Cada pedaço é um texto em JSON, entre aspas. Dentro dele vale qualquer caractere
# menos aspas e barra invertida, ou uma barra seguida de um caractere (\" \n ç).
_NEXT_CHUNK = re.compile(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)')
_PRODUCTS_KEY = '"products":'


class PichauCollector(Collector):
    name = STORE

    def __init__(self, client: HttpClient) -> None:
        self._client = client

    def collect(self) -> list[Offer]:
        products = load_products(self._client.get_text(CATALOG_URL))
        offers = parse_products(products, collected_at=datetime.now(UTC))
        logger.info(
            "ofertas lidas",
            extra={"store": STORE, "products": len(products), "total": len(offers)},
        )
        return offers


def load_products(html: str) -> list[dict[str, Any]]:
    """Tira a lista de produtos dos dados do Next.js embutidos na página."""
    try:
        # json.loads tira as aspas e desfaz os escapes de cada pedaço: \" vira ".
        payload = "".join(json.loads(chunk) for chunk in _NEXT_CHUNK.findall(html))
        start = payload.index(_PRODUCTS_KEY + '{"items":') + len(_PRODUCTS_KEY)
        # raw_decode lê um JSON a partir de uma posição do texto e para quando o
        # objeto fecha, sem reclamar do que vem depois (o resto da página).
        products, _ = json.JSONDecoder().raw_decode(payload, start)
        items = products["items"]
        total_pages = products["page_info"]["total_pages"]
    except (ValueError, KeyError, TypeError) as exc:
        raise ParseError(f"Pichau: lista de produtos não encontrada na página ({exc!r})") from exc
    if not isinstance(items, list):
        raise ParseError("Pichau: lista de produtos num formato inesperado")
    if total_pages > 1:
        logger.warning(
            "categoria tem mais de uma página; só a primeira foi lida",
            extra={"store": STORE, "total_pages": total_pages},
        )
    return items


def parse_products(products: list[dict[str, Any]], collected_at: datetime) -> list[Offer]:
    """Transforma os produtos em ofertas.

    Ignora produtos esgotados e "open box" (produto de vitrine). Um produto com
    dado estranho é pulado e registrado no log, sem derrubar os outros.
    """
    offers = []
    for product in products:
        if product.get("stock_status") != "IN_STOCK" or product.get("is_openbox"):
            continue
        try:
            offers.append(_to_offer(product, collected_at))
        except (KeyError, TypeError, ValueError) as exc:
            logger.warning(
                "produto ignorado: dado inesperado",
                extra={"store": STORE, "sku": product.get("sku"), "error": repr(exc)},
            )
    return offers


def _to_offer(product: dict[str, Any], collected_at: datetime) -> Offer:
    prices = product["pichau_prices"]
    card_price = to_cents(prices["final_price"])
    installments = prices.get("max_installments")
    installment_value = None
    installment_total = None
    interest_free = None
    if installments and prices.get("min_installment_price"):
        installment_value = to_cents(prices["min_installment_price"])
        installment_total, interest_free = card_installment_total(
            card_price, installments, installment_value
        )
    else:
        installments = None

    return Offer(
        store=STORE,
        store_product_id=str(product["sku"]),
        title=product["name"],
        url=PRODUCT_URL.format(url_key=product["url_key"]),
        cash_price_cents=to_cents(prices["avista"]),  # preço no Pix
        collected_at=collected_at,
        seller=SELLER,
        installments=installments,
        installment_value_cents=installment_value,
        installment_total_cents=installment_total,
        interest_free=interest_free,
    )
