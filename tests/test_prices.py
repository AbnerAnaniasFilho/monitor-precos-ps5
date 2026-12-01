from decimal import Decimal

import pytest

from monitor_ps5.transform.prices import brl_to_cents, cents_to_brl, to_cents

# --- to_cents: valores que já chegam como número -------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (3499.9, 349990),  # float vindo de uma API
        ("3499.90", 349990),  # texto com ponto decimal
        (3500, 350000),  # inteiro
        (Decimal("349.99"), 34999),
        (0.1 + 0.2, 30),  # em float, 0.1 + 0.2 = 0.30000000000000004
        (349.995, 35000),  # meio centavo arredonda para cima
    ],
)
def test_to_cents_converte_valores_numericos(value, expected):
    assert to_cents(value) == expected


@pytest.mark.parametrize("value", ["abc", "", float("nan"), float("inf")])
def test_to_cents_rejeita_valor_invalido(value):
    with pytest.raises(ValueError):
        to_cents(value)


# --- brl_to_cents: texto no formato brasileiro (exercício) ---------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("R$ 3.499,90", 349990),
        ("3.499,90", 349990),  # sem o "R$"
        ("3499,90", 349990),  # sem ponto de milhar
        ("R$ 3.500", 350000),  # sem centavos: o ponto é de milhar, não decimal
        ("R$ 349,99", 34999),
        ("R$ 0,99", 99),
        ("R$ 1.234.567,89", 123456789),  # mais de um ponto de milhar
        ("  R$ 3.499,90  ", 349990),  # espaços sobrando nas pontas
        ("R$\xa03.499,90", 349990),  # espaço não separável, muito comum no HTML das lojas
    ],
)
def test_brl_to_cents_converte_formato_brasileiro(text, expected):
    assert brl_to_cents(text) == expected


@pytest.mark.parametrize("text", ["", "R$", "Grátis", "R$ abc"])
def test_brl_to_cents_rejeita_texto_sem_preco(text):
    with pytest.raises(ValueError):
        brl_to_cents(text)


# --- cents_to_brl: de volta para texto, para exibir no alerta -------------------


@pytest.mark.parametrize(
    ("cents", "expected"),
    [
        (349990, "R$ 3.499,90"),
        (350000, "R$ 3.500,00"),
        (99, "R$ 0,99"),
        (123456789, "R$ 1.234.567,89"),
    ],
)
def test_cents_to_brl_formata_no_padrao_brasileiro(cents, expected):
    assert cents_to_brl(cents) == expected


@pytest.mark.parametrize("cents", [99, 349990, 123456789])
def test_cents_to_brl_e_o_inverso_de_brl_to_cents(cents):
    assert brl_to_cents(cents_to_brl(cents)) == cents
