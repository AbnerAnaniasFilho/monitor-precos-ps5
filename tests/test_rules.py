"""Cenários da regra de alerta. Valores em centavos: 350000 = R$ 3.500,00."""

import pytest

from monitor_ps5.alerts.rules import should_alert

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
