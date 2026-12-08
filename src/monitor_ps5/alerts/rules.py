"""Regras de alerta: decidem se algo merece um aviso no Telegram.

São funções puras: recebem só valores e devolvem True/False, sem acessar banco
nem rede. Quem busca os valores no banco é o pipeline. Por isso elas são fáceis
de testar com uma tabela de cenários.
"""

from collections.abc import Sequence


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


def should_alert_restock(
    *,
    history: Sequence[tuple[int, bool]],
    last_alert_run_id: int | None,
    min_missed_runs: int,
) -> bool:
    """Decide se um modelo que está em estoque AGORA numa loja "voltou ao estoque".

    Args:
        history: (id da execução, o modelo estava em estoque?) das coletas
            BEM-SUCEDIDAS anteriores da loja, da mais antiga para a mais nova.
            Coletas bloqueadas ou com erro não entram: nelas o modelo não sumiu,
            só não foi visto.
        last_alert_run_id: execução do último aviso de volta ao estoque deste
            modelo nesta loja (None = nunca avisou).
        min_missed_runs: quantas coletas seguidas o modelo precisa ter faltado
            para a volta contar. Com 1, qualquer sumiço conta; um número maior
            ignora ofertas que somem e voltam de uma coleta para outra.

    Regra: procura, da coleta mais recente para a mais antiga, a última vez em
    que o modelo faltou `min_missed_runs` coletas seguidas. Avisa se essa falta
    existe e terminou depois do último aviso. Assim:
        - sem histórico suficiente (ex.: primeira coleta da loja), não avisa;
        - cada volta avisa uma vez só, porque o aviso fica depois da falta;
        - se o envio falhou (nada registrado), a próxima execução tenta de novo.
    """
    missed = 0
    gap_end: int | None = None  # última coleta (a mais recente) da falta que está sendo contada
    for run_id, in_stock in reversed(history):
        if in_stock:
            missed, gap_end = 0, None
            continue
        if gap_end is None:
            gap_end = run_id
        missed += 1
        if missed >= min_missed_runs:
            return last_alert_run_id is None or last_alert_run_id < gap_end
    return False
