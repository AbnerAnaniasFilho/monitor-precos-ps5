"""Configuração: junta o config.toml (regras e lojas) e o .env (segredos) num objeto só."""

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from monitor_ps5.transform.prices import to_cents

DEFAULT_CONFIG_PATH = Path("config.toml")
DEFAULT_ENV_PATH = Path(".env")


class ConfigError(Exception):
    """Configuração ausente ou inválida."""


@dataclass(frozen=True)
class StoreConfig:
    enabled: bool
    allowed_sellers: tuple[str, ...] = ()


@dataclass(frozen=True)
class Config:
    price_limit_cents: int
    restock_alerts: bool
    restock_min_missed_runs: int
    interval_minutes: int
    timeout_seconds: float
    max_retries: int
    delay_between_requests_seconds: float
    min_sane_price_cents: int
    save_raw_responses: bool
    stores: dict[str, StoreConfig]
    database_url: str
    telegram_bot_token: str
    telegram_chat_id: str


def load_config(
    path: Path = DEFAULT_CONFIG_PATH, env_path: Path | None = DEFAULT_ENV_PATH
) -> Config:
    """Lê o config.toml e as variáveis de ambiente.

    O .env só preenche variáveis que ainda não existem no ambiente. No GitHub
    Actions não há .env: os segredos chegam como variáveis de ambiente.
    Os testes passam env_path=None para não carregar o .env de verdade.
    """
    if env_path is not None:
        load_dotenv(env_path)
    try:
        with path.open("rb") as file:
            raw = tomllib.load(file)
    except FileNotFoundError:
        raise ConfigError(f"{path} não encontrado (rode o comando na pasta do projeto)") from None
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path} com erro de sintaxe: {exc}") from None

    alert = _section(raw, "alert")
    collection = _section(raw, "collection")
    try:
        return Config(
            price_limit_cents=to_cents(alert["price_limit"]),
            restock_alerts=bool(alert.get("restock_alerts", False)),
            restock_min_missed_runs=_at_least_one(
                alert.get("restock_min_missed_runs", 2), "restock_min_missed_runs"
            ),
            interval_minutes=int(collection["interval_minutes"]),
            timeout_seconds=float(collection["timeout_seconds"]),
            max_retries=int(collection["max_retries"]),
            delay_between_requests_seconds=float(collection["delay_between_requests_seconds"]),
            min_sane_price_cents=to_cents(collection["min_sane_price"]),
            save_raw_responses=bool(collection.get("save_raw_responses", False)),
            stores={
                name: StoreConfig(
                    enabled=bool(store.get("enabled", False)),
                    allowed_sellers=tuple(store.get("allowed_sellers", ())),
                )
                for name, store in raw.get("stores", {}).items()
            },
            database_url=os.getenv("DATABASE_URL", "sqlite:///data/monitor.db"),
            telegram_bot_token=os.getenv("TELEGRAM_BOT_TOKEN", ""),
            telegram_chat_id=os.getenv("TELEGRAM_CHAT_ID", ""),
        )
    except KeyError as exc:
        raise ConfigError(f"{path}: falta a chave {exc}") from None
    except ValueError as exc:
        raise ConfigError(f"{path}: valor inválido ({exc})") from None


def _at_least_one(value: Any, name: str) -> int:
    number = int(value)
    if number < 1:
        raise ValueError(f"{name} precisa ser pelo menos 1")
    return number


def _section(raw: dict[str, Any], name: str) -> dict[str, Any]:
    if name not in raw:
        raise ConfigError(f"config.toml: falta a seção [{name}]")
    return raw[name]
