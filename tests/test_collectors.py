import pytest

from monitor_ps5.collectors import build_collectors
from monitor_ps5.collectors.americanas import AmericanasCollector
from monitor_ps5.collectors.kabum import KabumCollector
from monitor_ps5.collectors.pichau import PichauCollector
from monitor_ps5.config import StoreConfig
from monitor_ps5.http_client import HttpClient


def test_cria_um_coletor_para_cada_loja_ativa():
    lojas = {
        "kabum": StoreConfig(enabled=True, allowed_sellers=("KaBuM!",)),
        "americanas": StoreConfig(enabled=True, allowed_sellers=("AMERICANAS SA",)),
        "pichau": StoreConfig(enabled=True),
    }
    with HttpClient() as cliente:
        coletores = build_collectors(lojas, cliente)
    assert [type(c) for c in coletores] == [KabumCollector, AmericanasCollector, PichauCollector]


def test_loja_desativada_fica_de_fora():
    lojas = {
        "kabum": StoreConfig(enabled=False),
        "americanas": StoreConfig(enabled=True, allowed_sellers=("AMERICANAS SA",)),
    }
    with HttpClient() as cliente:
        coletores = build_collectors(lojas, cliente)
    assert [c.name for c in coletores] == ["americanas"]


def test_loja_sem_coletor_e_erro_de_configuracao():
    with HttpClient() as cliente, pytest.raises(ValueError, match="magalu"):
        build_collectors({"magalu": StoreConfig(enabled=True)}, cliente)
