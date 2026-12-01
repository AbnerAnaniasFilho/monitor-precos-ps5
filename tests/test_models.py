from dataclasses import FrozenInstanceError
from datetime import UTC, datetime

import pytest

from monitor_ps5.models import ConsoleModel, Offer

AGORA = datetime(2026, 11, 30, 15, 0, tzinfo=UTC)


def criar_oferta(**overrides) -> Offer:
    """Cria uma oferta válida; os testes mudam só o campo que interessa."""
    dados = {
        "store": "mercado_livre",
        "store_product_id": "MLB123",
        "title": "Console PlayStation 5 Slim Digital",
        "url": "https://www.mercadolivre.com.br/p/MLB123",
        "cash_price_cents": 329990,
        "collected_at": AGORA,
    }
    return Offer(**(dados | overrides))


def test_offer_key_junta_loja_e_id_do_produto():
    assert criar_oferta().offer_key == "mercado_livre:MLB123"


def test_offer_rejeita_data_sem_fuso_horario():
    with pytest.raises(ValueError, match="fuso"):
        criar_oferta(collected_at=datetime(2026, 11, 30, 15, 0))


@pytest.mark.parametrize("preco", [0, -100])
def test_offer_rejeita_preco_nao_positivo(preco):
    with pytest.raises(ValueError, match="preço"):
        criar_oferta(cash_price_cents=preco)


def test_offer_e_imutavel():
    oferta = criar_oferta()
    with pytest.raises(FrozenInstanceError):
        oferta.cash_price_cents = 1


def test_console_model_tem_nome_para_exibir():
    assert ConsoleModel.SLIM_DISC.label == "PS5 Slim com leitor"
    assert ConsoleModel.SLIM_DISC == "ps5_slim_disc"  # valor gravado no banco
