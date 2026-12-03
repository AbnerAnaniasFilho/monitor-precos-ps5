"""Comandos que o usuário manda para o bot do Telegram.

O monitor não fica ligado esperando mensagens: no começo de cada execução ele
pede ao Telegram as mensagens novas (getUpdates), trata os comandos e responde.
Por isso a resposta só chega na execução seguinte ao envio do comando.

Hoje existe só o /limite, que troca o limite de preço sem mexer no config.toml:

    /limite           mostra o limite em uso
    /limite 3.200,50  troca o limite
    /limite padrao    volta ao valor do config.toml
"""

import html
import logging
import re
from datetime import UTC, datetime
from typing import Any

from monitor_ps5.alerts.telegram import TelegramBot, TelegramError
from monitor_ps5.storage.repository import Repository
from monitor_ps5.transform.prices import brl_to_cents, cents_to_brl

logger = logging.getLogger(__name__)

# Chaves na tabela settings.
LIMIT_KEY = "price_limit_cents"
UPDATE_OFFSET_KEY = "telegram_update_offset"

HELP_TEXT = "\n".join(
    [
        "Comandos:",
        "/limite: mostra o limite em uso",
        "/limite 3.200,50: troca o limite (vírgula só nos centavos)",
        "/limite padrao: volta ao limite do config.toml",
    ]
)

# Formato brasileiro: "3200", "3.200", "3200,5" ou "3.200,50".
# Ponto só como separador de milhar (grupos de 3 dígitos); centavos só depois da vírgula.
_BRL_VALUE = re.compile(r"[0-9]{1,3}(?:\.[0-9]{3})+(?:,[0-9]{1,2})?|[0-9]+(?:,[0-9]{1,2})?")


def split_command(text: str) -> tuple[str, str]:
    """Separa o comando do argumento numa mensagem do Telegram.

    O comando volta em minúsculas e sem o "@nome_do_bot" que o Telegram
    acrescenta quando o comando é usado num grupo. O argumento volta como foi
    digitado, só sem espaços nas pontas.

        "/limite 3.200,50"         -> ("/limite", "3.200,50")
        "/Limite@MeuBot  Padrão "  -> ("/limite", "Padrão")
        "/limite"                  -> ("/limite", "")
        ""                         -> ("", "")
    """
    parts = text.split(maxsplit=1)
    if len(parts) == 0:
        return "", ""
    command = parts[0].partition("@")[0].lower()
    resto = parts[1] if len(parts) > 1 else ""
    argument = resto.strip()
    return command, argument


def parse_limit_value(text: str) -> int | None:
    """Converte o valor do /limite para centavos, ou None se o formato for inválido.

    "3200.50" é recusado de propósito: no Brasil o ponto separa milhar, então
    o valor é ambíguo (R$ 3.200,50 ou R$ 320.050,00?). Melhor pedir de novo
    do que adivinhar.
    """
    text = text.strip().removeprefix("R$").strip()
    if not _BRL_VALUE.fullmatch(text):
        return None
    return brl_to_cents(text)


def current_limit(repo: Repository, default_cents: int) -> int:
    """Limite em uso: o definido pelo /limite, se houver; senão, o do config.toml."""
    value = repo.get_setting(LIMIT_KEY)
    return default_cents if value is None else int(value)


class TelegramCommands:
    """Lê as mensagens novas do bot e responde aos comandos.

    Só aceita mensagens do chat configurado (TELEGRAM_CHAT_ID). As de qualquer
    outro chat são ignoradas, sem resposta.
    """

    def __init__(
        self,
        bot: TelegramBot,
        repo: Repository,
        *,
        chat_id: str,
        default_limit_cents: int,
        min_limit_cents: int,
    ) -> None:
        self._bot = bot
        self._repo = repo
        self._chat_id = chat_id
        self._default_limit_cents = default_limit_cents
        self._min_limit_cents = min_limit_cents

    def process(self) -> None:
        """Trata as mensagens novas. Nunca levanta erro: sem os comandos, a coleta segue
        com o limite que já estava guardado."""
        try:
            self._process_updates()
        except TelegramError as exc:
            logger.warning("falha ao falar com o Telegram", extra={"error": str(exc)})
        except Exception:
            logger.exception("falha ao tratar os comandos do Telegram")

    def _process_updates(self) -> None:
        offset = self._repo.get_setting(UPDATE_OFFSET_KEY)
        for update in self._bot.get_updates(offset=None if offset is None else int(offset)):
            self._handle(update)
            # Confirma a leitura só depois da resposta. Se o envio falhar, a mensagem
            # volta na próxima execução e é tratada de novo, o que não tem problema:
            # repetir um /limite dá no mesmo resultado (é idempotente).
            next_offset = str(update["update_id"] + 1)
            self._repo.set_setting(UPDATE_OFFSET_KEY, next_offset, datetime.now(UTC))

    def _handle(self, update: dict[str, Any]) -> None:
        message = update.get("message")
        if message is None:  # mensagem editada, entrada em grupo etc.
            return
        chat_id = str(message.get("chat", {}).get("id"))
        if chat_id != self._chat_id:
            logger.warning("mensagem de outro chat ignorada", extra={"chat_id": chat_id})
            return
        command, argument = split_command(message.get("text", ""))
        reply = self._limit(argument) if command == "/limite" else HELP_TEXT
        self._bot.send_message(reply)

    def _limit(self, argument: str) -> str:
        """Executa o /limite e devolve o texto da resposta."""
        if not argument:
            return self._describe_limit()
        if argument.lower() in ("padrao", "padrão"):
            self._repo.delete_setting(LIMIT_KEY)
            default = self._default_limit_cents
            logger.info("limite voltou ao padrão", extra={"price_limit_cents": default})
            return f"✅ Limite de volta ao padrão do config.toml: {cents_to_brl(default)}"

        cents = parse_limit_value(argument)
        if cents is None:
            # html.escape: a resposta vai em HTML, e o argumento foi digitado pelo usuário.
            return f"Não entendi o valor “{html.escape(argument)}”.\n\n{HELP_TEXT}"
        if cents < self._min_limit_cents:
            # Ofertas abaixo do preço mínimo de sanidade são descartadas antes da regra
            # de alerta, então um limite menor nunca alertaria: é erro de digitação.
            return f"O limite precisa ser de pelo menos {cents_to_brl(self._min_limit_cents)}."
        self._repo.set_setting(LIMIT_KEY, str(cents), datetime.now(UTC))
        logger.info("limite alterado pelo Telegram", extra={"price_limit_cents": cents})
        return f"✅ Limite alterado para {cents_to_brl(cents)}. Já vale nesta coleta."

    def _describe_limit(self) -> str:
        value = self._repo.get_setting(LIMIT_KEY)
        if value is None:
            default = cents_to_brl(self._default_limit_cents)
            return f"🎯 Limite em uso: {default} (padrão do config.toml)"
        return (
            f"🎯 Limite em uso: {cents_to_brl(int(value))} (definido pelo /limite)\n"
            f"Para voltar ao padrão de {cents_to_brl(self._default_limit_cents)}: /limite padrao"
        )
