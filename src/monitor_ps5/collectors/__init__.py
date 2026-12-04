"""Extração: um coletor por loja, todos com a mesma interface (ver base.py)."""

from collections.abc import Mapping

from monitor_ps5.collectors.americanas import AmericanasCollector
from monitor_ps5.collectors.base import Collector
from monitor_ps5.collectors.kabum import KabumCollector
from monitor_ps5.collectors.pichau import PichauCollector
from monitor_ps5.config import StoreConfig
from monitor_ps5.http_client import HttpClient

# Lojas que têm coletor. Para adicionar uma: criar o coletor, registrar aqui
# e criar a seção [stores.<nome>] no config.toml.
AVAILABLE_STORES = ("kabum", "americanas", "pichau")


def build_collectors(stores: Mapping[str, StoreConfig], client: HttpClient) -> list[Collector]:
    """Cria os coletores das lojas ativas (enabled = true) no config.toml."""
    collectors: list[Collector] = []
    for name, store in stores.items():
        if name not in AVAILABLE_STORES:
            raise ValueError(f"config.toml: a loja '{name}' não tem coletor")
        if not store.enabled:
            continue
        if name == "kabum":
            collectors.append(KabumCollector(client, allowed_sellers=store.allowed_sellers))
        elif name == "americanas":
            collectors.append(AmericanasCollector(client, allowed_sellers=store.allowed_sellers))
        elif name == "pichau":
            collectors.append(PichauCollector(client))  # não é marketplace: sem vendedores
    return collectors
