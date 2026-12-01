"""Ajuda a configurar o bot do Telegram.

Uso, na pasta do projeto e com o ambiente ativado:
    python scripts/telegram_check.py

- Se TELEGRAM_CHAT_ID estiver vazio no .env: mostra o chat_id das conversas
  recentes com o bot (mande antes uma mensagem qualquer para ele no Telegram).
- Se estiver preenchido: envia um alerta de exemplo, para conferir que tudo funciona.
"""

import os
import sys
from datetime import UTC, datetime

import httpx
from dotenv import load_dotenv

from monitor_ps5.alerts.telegram import TelegramBot, TelegramError, format_alert
from monitor_ps5.models import ConsoleModel, Offer

EXAMPLE = Offer(
    store="kabum",
    store_product_id="0",
    title="[TESTE] Console PlayStation 5 Slim Digital",
    url="https://www.kabum.com.br/gamer/playstation/consoles-playstation",
    cash_price_cents=329900,
    collected_at=datetime.now(UTC),
    seller="KaBuM!",
    installments=10,
    installment_value_cents=34990,
    installment_total_cents=349900,
    interest_free=True,
    model=ConsoleModel.SLIM_DIGITAL,
)


def main() -> int:
    load_dotenv()
    token = os.getenv("TELEGRAM_BOT_TOKEN", "")
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "")
    if not token:
        print("Preencha TELEGRAM_BOT_TOKEN no .env (o token que o @BotFather enviou).")
        return 1

    with httpx.Client(timeout=15) as http:
        bot = TelegramBot(token, chat_id, http)
        try:
            if not chat_id:
                return show_chat_ids(bot)
            bot.send_message(format_alert(EXAMPLE, price_limit_cents=350000))
        except TelegramError as exc:
            print(f"Erro do Telegram: {exc}")
            return 1
    print("Mensagem de teste enviada. Confira o Telegram.")
    return 0


def show_chat_ids(bot: TelegramBot) -> int:
    chats = {}
    for update in bot.get_updates():
        chat = update.get("message", {}).get("chat")
        if chat:
            chats[chat["id"]] = chat.get("first_name") or chat.get("title") or ""
    if not chats:
        print("Nenhuma mensagem recente. Mande um 'oi' para o seu bot no Telegram e rode de novo.")
        return 1
    for chat_id, name in chats.items():
        print(f"chat_id: {chat_id}  ({name})")
    print("Copie o número para TELEGRAM_CHAT_ID no .env e rode este script de novo.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
