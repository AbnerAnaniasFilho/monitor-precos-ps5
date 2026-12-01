"""Regra de alerta: decide se uma oferta merece um aviso no Telegram.

É uma função pura: recebe só valores e devolve True/False, sem acessar banco
nem rede. Quem busca os valores no banco é o pipeline. Por isso ela é fácil
de testar com uma tabela de cenários.
"""


def should_alert(
    *,
    current_total: int | None,
    price_limit: int,
    last_alerted_total: int | None,
    previous_total: int | None,
) -> bool:
    """Decide se a oferta deve gerar alerta. Todos os valores em centavos.

    Args:
        current_total: total parcelado da oferta agora (None = sem parcelamento informado).
        price_limit: limite do total parcelado; a oferta é elegível se total <= limite.
        last_alerted_total: total do último alerta já enviado desta oferta
            (None = nunca foi alertada).
        previous_total: total desta oferta na última coleta BEM-SUCEDIDA da loja
            (None = a oferta não apareceu naquela coleta, ou não houve coleta anterior).

    Regras:
        1. Só alerta se a oferta está elegível agora (tem total e total <= limite).
        2. Se nunca foi alertada: alerta.
        3. Se o total caiu abaixo do último valor alertado: alerta.
        4. Se não estava elegível na coleta anterior (sumiu, ou estava acima do
           limite) e agora voltou: alerta.
        5. Em qualquer outro caso: não alerta (seria repetido).
    """
    if current_total is None or current_total > price_limit:
        return False
    if last_alerted_total is None:
        return True
    if last_alerted_total > current_total:
        return True
    return previous_total is None or previous_total > price_limit
