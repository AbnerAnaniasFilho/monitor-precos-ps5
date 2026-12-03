import json
import logging
import sys

from monitor_ps5.logging_setup import JsonFormatter, setup_logging


def registro(msg: str, **extra) -> logging.LogRecord:
    record = logging.makeLogRecord({"name": "monitor_ps5.teste", "levelname": "INFO", "msg": msg})
    record.__dict__.update(extra)  # é o que o parâmetro extra= faz por baixo
    return record


def test_cada_linha_e_um_json_com_os_campos_extras():
    linha = JsonFormatter().format(registro("coleta concluída", store="kabum", accepted=6))
    dados = json.loads(linha)
    assert dados["message"] == "coleta concluída"
    assert dados["level"] == "INFO"
    assert dados["store"] == "kabum"
    assert dados["accepted"] == 6
    assert "ts" in dados


def test_inclui_o_erro_quando_ha_excecao():
    try:
        raise RuntimeError("boom")
    except RuntimeError:
        record = registro("coleta falhou")
        record.exc_info = sys.exc_info()
    dados = json.loads(JsonFormatter().format(record))
    assert "RuntimeError: boom" in dados["exception"]


def test_logs_do_httpx_ficam_desligados_para_nao_vazar_o_token():
    raiz = logging.getLogger()
    handlers, nivel = raiz.handlers[:], raiz.level
    try:
        setup_logging()
        assert logging.getLogger("httpx").level == logging.WARNING
    finally:
        raiz.handlers, raiz.level = handlers, nivel  # devolve o logging do pytest
