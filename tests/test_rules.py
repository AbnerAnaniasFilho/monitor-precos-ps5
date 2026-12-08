"""Cenários das regras de alerta. Valores em centavos: 350000 = R$ 3.500,00."""

import pytest

from monitor_ps5.alerts.rules import should_alert, should_alert_restock

LIMITE = 350000


@pytest.mark.parametrize(
    ("current_total", "last_alerted_total", "previous_total", "esperado"),
    [
        # --- Elegível agora? ---------------------------------------------
        pytest.param(340000, None, None, True, id="nova oferta abaixo do limite"),
        pytest.param(350000, None, None, True, id="exatamente no limite vale"),
        pytest.param(350001, None, None, False, id="1 centavo acima do limite"),
        pytest.param(None, None, None, False, id="sem parcelamento informado"),
        # --- Já alertada: não repetir ------------------------------------
        # Se a loja bloqueou numa execução no meio, previous_total vem da última coleta
        # que deu certo (o repositório pula as bloqueadas), então cai neste caso:
        pytest.param(340000, 340000, 340000, False, id="mesmo preco, continuava elegivel"),
        pytest.param(345000, 340000, 340000, False, id="subiu, mas continua no limite"),
        # --- Já alertada: alertar de novo --------------------------------
        pytest.param(330000, 340000, 340000, True, id="caiu abaixo do ultimo alerta"),
        pytest.param(340000, 340000, None, True, id="sumiu e voltou"),
        pytest.param(340000, 340000, 360000, True, id="passou do limite e voltou"),
        # --- Já alertada, mas não está elegível agora ---------------------
        pytest.param(360000, 340000, 340000, False, id="alertada antes, agora acima do limite"),
        pytest.param(None, 340000, 340000, False, id="alertada antes, agora sem parcelamento"),
    ],
)
def test_should_alert(current_total, last_alerted_total, previous_total, esperado):
    resultado = should_alert(
        current_total=current_total,
        price_limit=LIMITE,
        last_alerted_total=last_alerted_total,
        previous_total=previous_total,
    )
    assert resultado is esperado


def test_aumentar_o_limite_libera_oferta_que_estava_acima():
    # Oferta a R$ 3.800 nunca foi alertada; o limite sobe de R$ 3.500 para R$ 4.000.
    assert should_alert(
        current_total=380000, price_limit=400000, last_alerted_total=None, previous_total=380000
    )


def test_argumentos_precisam_ter_nome():
    # O "*" na assinatura obriga a escrever o nome de cada argumento: com quatro
    # números seguidos, seria fácil trocar a ordem sem perceber.
    with pytest.raises(TypeError):
        should_alert(340000, LIMITE, None, None)


# --- Volta ao estoque -------------------------------------------------------


def historico(desenho: str) -> list[tuple[int, bool]]:
    """Histórico desenhado: "#" = em estoque, "." = faltou. As execuções são 1, 2, 3...

    Ex.: "#.." = estava na coleta 1 e faltou nas coletas 2 e 3.
    """
    return [(run_id, marca == "#") for run_id, marca in enumerate(desenho, start=1)]


@pytest.mark.parametrize(
    ("desenho", "ultimo_aviso", "minimo", "esperado"),
    [
        # --- Sem falta suficiente: não avisa --------------------------------
        pytest.param("", None, 2, False, id="primeira coleta da loja"),
        pytest.param(".", None, 2, False, id="historico curto demais"),
        pytest.param("##", None, 2, False, id="estava na coleta anterior"),
        pytest.param("##.", None, 2, False, id="faltou so 1 coleta"),
        pytest.param("#.#.#", None, 2, False, id="oscila a cada coleta"),
        # --- Faltou o suficiente e voltou: avisa ----------------------------
        pytest.param("#..", None, 2, True, id="faltou 2 coletas e voltou"),
        pytest.param("#....", None, 2, True, id="faltou 4 coletas e voltou"),
        pytest.param("..", None, 2, True, id="apareceu pela primeira vez"),
        pytest.param("#.#.", None, 1, True, id="com minimo 1, qualquer falta conta"),
        # --- Já avisou esta volta? ------------------------------------------
        pytest.param("#..##", 4, 2, False, id="ja avisou esta volta"),
        pytest.param("#..##", None, 2, True, id="envio falhou, tenta de novo"),
        pytest.param("#..##", 1, 2, True, id="aviso anterior foi de outra volta"),
        pytest.param("#..#..", 4, 2, True, id="nova falta depois do ultimo aviso"),
        pytest.param("#..#.#", 4, 2, False, id="falta curta depois do aviso nao conta"),
    ],
)
def test_should_alert_restock(desenho, ultimo_aviso, minimo, esperado):
    resultado = should_alert_restock(
        history=historico(desenho), last_alert_run_id=ultimo_aviso, min_missed_runs=minimo
    )
    assert resultado is esperado


def test_restock_argumentos_precisam_ter_nome():
    with pytest.raises(TypeError):
        should_alert_restock(historico("#.."), None, 2)
