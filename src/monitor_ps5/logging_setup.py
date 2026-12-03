"""Logging estruturado: cada linha do log é um objeto JSON.

Em vez de "3 ofertas lidas no kabum", o log sai como
{"ts": "...", "level": "INFO", "message": "ofertas lidas", "store": "kabum", "total": 3}.
Os campos extras vêm do parâmetro `extra` das chamadas, por exemplo
logger.info("ofertas lidas", extra={"store": "kabum", "total": 3}),
e dá para filtrar por eles (ex.: todas as linhas com "store": "kabum").
"""

import json
import logging
import sys
from datetime import UTC, datetime

# Atributos que todo LogRecord já tem; o que sobrar veio do `extra`.
_STANDARD_ATTRS = set(vars(logging.makeLogRecord({}))) | {"message", "asctime"}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="seconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        entry |= {k: v for k, v in vars(record).items() if k not in _STANDARD_ATTRS}
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        # default=str: valores que o JSON não conhece (datas, enums) viram texto.
        return json.dumps(entry, ensure_ascii=False, default=str)


def setup_logging(level: int = logging.INFO) -> None:
    # No Windows, quando a saída vai para um arquivo ou outro programa, o Python
    # usa a codificação antiga do sistema (cp1252), que não tem emoji: o alerta
    # "🎮 PS5..." derrubaria a linha de log. UTF-8 funciona em todo lugar.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=level, handlers=[handler], force=True)
    # O httpx registra a URL de cada requisição no nível INFO. A URL da API do
    # Telegram contém o token do bot, então esses logs ficam desligados.
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
