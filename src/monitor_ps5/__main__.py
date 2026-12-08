"""Linha de comando do monitor. Rode na pasta do projeto:

python -m monitor_ps5               # uma execução completa
python -m monitor_ps5 --dry-run     # coleta e grava, mas não envia alertas
python -m monitor_ps5 --store kabum # só uma loja
python -m monitor_ps5 --loop        # repete a cada interval_minutes do config.toml
"""

import argparse
import logging
import sys
import time
from collections.abc import Mapping
from pathlib import Path

import httpx

from monitor_ps5.alerts.commands import TelegramCommands, current_limit
from monitor_ps5.alerts.telegram import TelegramBot
from monitor_ps5.collectors import build_collectors
from monitor_ps5.config import Config, ConfigError, StoreConfig, load_config
from monitor_ps5.http_client import HttpClient
from monitor_ps5.logging_setup import setup_logging
from monitor_ps5.models import RunStatus
from monitor_ps5.pipeline import Pipeline
from monitor_ps5.storage.raw import RawArchive
from monitor_ps5.storage.repository import Repository, make_engine

logger = logging.getLogger("monitor_ps5")

# Camada bruta: no GitHub Actions, esta pasta vira um artefato (ver collect.yml).
RAW_DIR = Path("data") / "raw"


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    setup_logging(logging.DEBUG if args.verbose else logging.INFO)
    try:
        config = load_config()
    except ConfigError as exc:
        logger.error("configuração inválida", extra={"error": str(exc)})
        return 2

    if not args.dry_run and not (config.telegram_bot_token and config.telegram_chat_id):
        logger.error("preencha TELEGRAM_BOT_TOKEN e TELEGRAM_CHAT_ID no .env, ou use --dry-run")
        return 2
    stores = config.stores
    if args.store:
        if args.store not in stores:
            logger.error("loja não está no config.toml", extra={"store": args.store})
            return 2
        stores = {args.store: stores[args.store]}

    repo = Repository(make_engine(config.database_url))
    repo.create_schema()
    while True:
        results = _run_once(config, repo, stores, dry_run=args.dry_run)
        if not args.loop:
            # Código de saída 1 se nenhuma loja deu certo: no GitHub Actions,
            # isso marca a execução como falha e o GitHub avisa por e-mail.
            return 0 if RunStatus.OK in results.values() else 1
        logger.info("aguardando a próxima execução", extra={"minutes": config.interval_minutes})
        time.sleep(config.interval_minutes * 60)


def _run_once(
    config: Config, repo: Repository, stores: Mapping[str, StoreConfig], dry_run: bool
) -> dict[str, RunStatus]:
    raw_archive = RawArchive(RAW_DIR) if config.save_raw_responses else None
    with (
        HttpClient(
            timeout_seconds=config.timeout_seconds,
            max_retries=config.max_retries,
            delay_between_requests_seconds=config.delay_between_requests_seconds,
            raw_archive=raw_archive,
        ) as client,
        httpx.Client(timeout=15) as telegram_http,
    ):
        bot = None
        if not dry_run:
            bot = TelegramBot(config.telegram_bot_token, config.telegram_chat_id, telegram_http)
            # Os comandos vêm antes da coleta: um /limite novo já vale nesta execução.
            TelegramCommands(
                bot,
                repo,
                chat_id=config.telegram_chat_id,
                default_limit_cents=config.price_limit_cents,
                min_limit_cents=config.min_sane_price_cents,
            ).process()
        price_limit_cents = current_limit(repo, config.price_limit_cents)
        pipeline = Pipeline(
            repo,
            bot,
            price_limit_cents=price_limit_cents,
            min_sane_price_cents=config.min_sane_price_cents,
            dry_run=dry_run,
            raw_archive=raw_archive,
            restock_min_missed_runs=(
                config.restock_min_missed_runs if config.restock_alerts else None
            ),
        )
        results = pipeline.run(build_collectors(stores, client))
    logger.info(
        "execução terminada", extra={"results": results, "price_limit_cents": price_limit_cents}
    )
    return results


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m monitor_ps5",
        description="Monitor de preços do PS5 nas lojas online do Brasil.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="coleta e grava o histórico, mas não usa o Telegram: os alertas só aparecem no log",
    )
    parser.add_argument("--store", help="roda só esta loja (ex.: kabum)")
    parser.add_argument(
        "--loop", action="store_true", help="repete a cada interval_minutes do config.toml"
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="mostra logs de depuração")
    return parser.parse_args(argv)


if __name__ == "__main__":
    sys.exit(main())
