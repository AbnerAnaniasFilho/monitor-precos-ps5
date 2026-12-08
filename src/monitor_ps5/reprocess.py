"""Reprocessamento: refaz as ofertas a partir das respostas brutas guardadas.

Roda os coletores e o classificador de hoje sobre o que as lojas responderam no
passado (a camada bruta), sem acessar as lojas, e compara com o histórico. Serve
para ver o que uma mudança num coletor ou no classificador mudaria no histórico
e, com --apply, para corrigir o histórico.

python -m monitor_ps5.reprocess                      # compara tudo o que tem bruto guardado
python -m monitor_ps5.reprocess --run 25 --run 26    # só essas execuções
python -m monitor_ps5.reprocess --db data\\actions.db --store kabum
python -m monitor_ps5.reprocess --apply              # grava as diferenças no banco

Nunca envia alertas nem mexe nos alertas e avisos já registrados.
"""

import argparse
import logging
import sys
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from sqlalchemy.exc import OperationalError

from monitor_ps5.collectors import build_collectors
from monitor_ps5.config import (
    DEFAULT_CONFIG_PATH,
    DEFAULT_ENV_PATH,
    ConfigError,
    StoreConfig,
    load_config,
)
from monitor_ps5.logging_setup import setup_logging
from monitor_ps5.models import Offer, RunStatus
from monitor_ps5.pipeline import transform_offers
from monitor_ps5.storage.raw import DEFAULT_RAW_DIR, ReplayClient, ReplayError
from monitor_ps5.storage.repository import Repository, make_engine
from monitor_ps5.transform.prices import cents_to_brl

# Campos comparados entre a oferta gravada e a refeita. A data da coleta fica de
# fora: na oferta refeita, ela é a hora em que a página foi baixada.
COMPARED_FIELDS = (
    "model",
    "seller",
    "title",
    "url",
    "cash_price_cents",
    "installments",
    "installment_value_cents",
    "installment_total_cents",
    "interest_free",
)


class Outcome(StrEnum):
    """Como terminou o reprocessamento de uma execução."""

    SAME = "igual"
    DIFFERENT = "diferente"
    SKIPPED = "pulada"  # não dá para reprocessar: bruto faltando, coleta bloqueada...
    FAILED = "falhou"  # o coletor de hoje não consegue ler a resposta guardada


@dataclass(frozen=True)
class FieldChange:
    offer_key: str
    field: str
    before: Any
    after: Any


@dataclass(frozen=True)
class OfferDiff:
    added: tuple[str, ...] = ()  # offer_keys que só existem na versão refeita
    removed: tuple[str, ...] = ()  # offer_keys que só existem no histórico
    changed: tuple[FieldChange, ...] = ()

    @property
    def empty(self) -> bool:
        return not (self.added or self.removed or self.changed)


@dataclass(frozen=True)
class RunResult:
    run_id: int
    store: str
    outcome: Outcome
    reason: str | None = None  # por que pulou ou falhou; ou o erro original, se recuperada
    stored_count: int = 0  # ofertas que estavam no histórico
    offers: tuple[Offer, ...] = ()  # as ofertas refeitas
    diff: OfferDiff = field(default_factory=OfferDiff)
    recovered: bool = False  # a coleta tinha falhado e agora deu certo


def utc_now() -> datetime:
    return datetime.now(UTC)


def compare_offers(stored: Sequence[Mapping[str, Any]], offers: Sequence[Offer]) -> OfferDiff:
    """Compara as linhas gravadas de uma execução com as ofertas refeitas."""
    before = {row["offer_key"]: row for row in stored}
    after = {offer.offer_key: offer for offer in offers}
    changed = [
        FieldChange(key, name, before[key][name], getattr(after[key], name))
        for key in sorted(before.keys() & after.keys())
        for name in COMPARED_FIELDS
        if before[key][name] != getattr(after[key], name)
    ]
    return OfferDiff(
        added=tuple(sorted(after.keys() - before.keys())),
        removed=tuple(sorted(before.keys() - after.keys())),
        changed=tuple(changed),
    )


def replay_offers(
    store: str,
    catalog: Sequence[Mapping[str, Any]],
    raw_dir: Path,
    stores: Mapping[str, StoreConfig],
    min_sane_price_cents: int,
) -> list[Offer]:
    """Refaz as ofertas de uma execução com o código de hoje e as respostas guardadas.

    Levanta ReplayError se a resposta pedida pelo coletor não puder ser repetida.
    """
    # A loja entra mesmo se estiver desligada: reprocessar não acessa a loja.
    stores_to_build = {store: replace(stores[store], enabled=True)}
    [collector] = build_collectors(stores_to_build, ReplayClient(raw_dir, catalog))
    offers = transform_offers(collector.collect(), min_sane_price_cents)
    # O coletor marca as ofertas com a hora de agora; o certo é a hora da coleta.
    fetched_at = max(row["fetched_at"] for row in catalog)
    return [replace(offer, collected_at=fetched_at) for offer in offers]


def reprocess_run(
    repo: Repository,
    run: Mapping[str, Any],
    raw_dir: Path,
    stores: Mapping[str, StoreConfig],
    min_sane_price_cents: int,
) -> RunResult:
    """Reprocessa uma execução e compara com o histórico, sem gravar nada."""
    run_id, store, status = run["id"], run["store"], run["status"]
    if status not in (RunStatus.OK, RunStatus.ERROR):
        reason = f"coleta com status '{status}'"
        return RunResult(run_id, store, Outcome.SKIPPED, reason)
    if store not in stores:
        return RunResult(run_id, store, Outcome.SKIPPED, "loja sem seção no config.toml")
    catalog = repo.raw_responses_in_run(run_id)
    try:
        offers = replay_offers(store, catalog, raw_dir, stores, min_sane_price_cents)
    except ReplayError as exc:
        return RunResult(run_id, store, Outcome.SKIPPED, str(exc))
    except Exception as exc:  # o coletor de hoje não lê a resposta guardada: é um achado
        return RunResult(run_id, store, Outcome.FAILED, repr(exc))

    stored = repo.offers_in_run(run_id)
    diff = compare_offers(stored, offers)
    recovered = status == RunStatus.ERROR
    return RunResult(
        run_id,
        store,
        Outcome.DIFFERENT if recovered or not diff.empty else Outcome.SAME,
        reason=run["error_message"] if recovered else None,
        stored_count=len(stored),
        offers=tuple(offers),
        diff=diff,
        recovered=recovered,
    )


def reprocess(
    repo: Repository,
    raw_dir: Path,
    stores: Mapping[str, StoreConfig],
    min_sane_price_cents: int,
    *,
    run_ids: Sequence[int] | None = None,
    store: str | None = None,
    apply: bool = False,
    clock: Callable[[], datetime] = utc_now,
) -> list[RunResult]:
    """Reprocessa as execuções com bruto guardado. Com `apply`, grava as diferenças.

    Cada execução diferente é gravada numa transação própria: o histórico dela é
    trocado pelo refeito, e uma coleta que tinha falhado passa a ok, guardando o
    erro original na mensagem.
    """
    results = []
    for run in repo.runs_with_raw_responses(run_ids, store):
        result = reprocess_run(repo, run, raw_dir, stores, min_sane_price_cents)
        if apply and result.outcome == Outcome.DIFFERENT:
            message = run["error_message"]
            if result.recovered:
                message = f"reprocessada em {clock():%Y-%m-%d %H:%M} UTC; erro original: {message}"
            repo.replace_run_offers(result.run_id, result.offers, error_message=message)
        results.append(result)
    return results


# --- Relatório --------------------------------------------------------------


def format_result(result: RunResult) -> list[str]:
    """As linhas do relatório de uma execução."""
    head = f"Execução {result.run_id} ({result.store}): {result.outcome}"
    if result.outcome in (Outcome.SKIPPED, Outcome.FAILED):
        return [f"{head}: {result.reason}"]
    if result.outcome == Outcome.SAME:
        return [f"{head}, {_count(len(result.offers), 'oferta', 'ofertas')}"]
    lines = [f"{head}, {result.stored_count} -> {len(result.offers)} ofertas"]
    if result.recovered:
        lines.append(f"  a coleta tinha falhado ({result.reason}) e agora deu certo")
    lines += [f"  + {key} (nova)" for key in result.diff.added]
    lines += [f"  - {key} (sumiu)" for key in result.diff.removed]
    lines += [
        f"  ~ {change.offer_key} {change.field}: "
        f"{_show(change.field, change.before)} -> {_show(change.field, change.after)}"
        for change in result.diff.changed
    ]
    return lines


def _count(number: int, singular: str, plural: str) -> str:
    return f"{number} {singular if number == 1 else plural}"


def _show(field_name: str, value: Any) -> str:
    if value is not None and field_name.endswith("_cents"):
        return cents_to_brl(value)
    return str(value)


def summary(results: Sequence[RunResult], applied: bool) -> list[str]:
    counts = Counter(result.outcome for result in results)
    lines = [
        f"Resumo de {_count(len(results), 'execução', 'execuções')}: "
        + ", ".join(f"{outcome} {counts[outcome]}" for outcome in Outcome)
    ]
    if counts[Outcome.DIFFERENT]:
        if applied:
            gravadas = _count(counts[Outcome.DIFFERENT], "execução", "execuções")
            lines.append(f"Diferenças gravadas no banco: {gravadas}.")
        else:
            lines.append("Nada foi gravado: use --apply para gravar as diferenças.")
    return lines


# --- Linha de comando -------------------------------------------------------


def main(
    argv: list[str] | None = None,
    *,
    config_path: Path = DEFAULT_CONFIG_PATH,
    env_path: Path | None = DEFAULT_ENV_PATH,
) -> int:
    """Código de saída: 0 tudo certo; 1 diferença não gravada ou falha; 2 erro de uso."""
    args = _parse_args(argv)
    # Os avisos dos coletores (ex.: produto com dado estranho) continuam aparecendo.
    setup_logging(logging.DEBUG if args.verbose else logging.WARNING)
    try:
        config = load_config(config_path, env_path)
    except ConfigError as exc:
        print(f"Erro: {exc}", file=sys.stderr)
        return 2
    if args.db is not None and not args.db.is_file():
        print(f"Erro: o banco {args.db} não existe", file=sys.stderr)
        return 2
    if not args.raw_dir.is_dir():
        print(f"Erro: a pasta {args.raw_dir} não existe", file=sys.stderr)
        return 2
    database_url = f"sqlite:///{args.db.as_posix()}" if args.db else config.database_url

    repo = Repository(make_engine(database_url))
    try:
        results = reprocess(
            repo,
            args.raw_dir,
            config.stores,
            config.min_sane_price_cents,
            run_ids=args.run,
            store=args.store,
            apply=args.apply,
        )
    except OperationalError as exc:
        print(f"Erro no banco: {exc.orig}", file=sys.stderr)
        print("O banco precisa ter a camada bruta (tabela raw_responses).", file=sys.stderr)
        return 2

    if not results:
        print("Nenhuma execução com respostas brutas no catálogo.")
        return 0
    for result in results:
        print("\n".join(format_result(result)))
    print("\n".join(summary(results, applied=args.apply)))
    pending = {Outcome.FAILED} if args.apply else {Outcome.FAILED, Outcome.DIFFERENT}
    return 1 if any(result.outcome in pending for result in results) else 0


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m monitor_ps5.reprocess",
        description=(
            "Refaz as ofertas a partir das respostas brutas guardadas e compara com o "
            "histórico, sem acessar as lojas."
        ),
    )
    parser.add_argument(
        "--db", type=Path, help="arquivo SQLite a usar (padrão: DATABASE_URL do .env/config)"
    )
    parser.add_argument(
        "--raw-dir",
        type=Path,
        default=DEFAULT_RAW_DIR,
        help=f"pasta da camada bruta (padrão: {DEFAULT_RAW_DIR})",
    )
    parser.add_argument("--run", type=int, action="append", help="só esta execução (pode repetir)")
    parser.add_argument("--store", help="só esta loja (ex.: kabum)")
    parser.add_argument(
        "--apply", action="store_true", help="grava as diferenças no banco (padrão: só compara)"
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="mostra os logs de depuração")
    return parser.parse_args(argv)


if __name__ == "__main__":
    sys.exit(main())
