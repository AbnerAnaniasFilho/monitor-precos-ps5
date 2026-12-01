"""Conversão de preços: de texto/número para centavos inteiros, e de volta para exibir."""

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation


def to_cents(value: int | float | str | Decimal) -> int:
    """Converte um valor em reais, já em formato numérico, para centavos.

    Serve para valores que chegam como número ou como texto com ponto decimal,
    como os da API do Mercado Livre (3499.9) e o limite do config.toml (3500.00).

    Exemplos:
        3499.9    -> 349990
        "3499.90" -> 349990

    Levanta ValueError se o valor não for um número válido.
    """
    # Decimal(str(...)) e não Decimal(...) direto: Decimal(3499.9) carrega o erro
    # do float (3499.90000000000009094...), enquanto str(3499.9) é "3499.9".
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        raise ValueError(f"valor inválido: {value!r}") from None
    if not amount.is_finite():  # rejeita NaN e infinito
        raise ValueError(f"valor inválido: {value!r}")
    return int((amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def brl_to_cents(text: str) -> int:
    """Converte um preço em texto no formato brasileiro para centavos.

    No formato brasileiro, o ponto separa milhares e a vírgula separa os centavos.

    Exemplos:
        "R$ 3.499,90" -> 349990
        "R$ 3.500"    -> 350000

    Levanta ValueError se o texto não tiver um preço válido.
    """
    text = text.replace("R$", "").replace(".", "").replace(",", ".").replace(" ", "")
    return to_cents(text)


def cents_to_brl(cents: int) -> str:
    """Formata centavos como preço brasileiro, para exibir: 349990 -> "R$ 3.499,90".

    Só com inteiros (divmod), sem passar por float.
    """
    reais, centavos = divmod(cents, 100)
    reais_com_milhar = f"{reais:,}".replace(",", ".")  # 3499 -> "3,499" -> "3.499"
    return f"R$ {reais_com_milhar},{centavos:02d}"
