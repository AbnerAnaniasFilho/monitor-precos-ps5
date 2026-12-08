"""Camada de acesso ao banco: toda leitura e escrita do pipeline passa por aqui.

O resto do código não escreve SQL; se o banco mudar, só este arquivo muda.
"""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import asdict
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Engine,
    create_engine,
    delete,
    event,
    exists,
    func,
    insert,
    select,
    update,
)

from monitor_ps5.models import ConsoleModel, Offer, RunStatus
from monitor_ps5.storage.raw import RawFile
from monitor_ps5.storage.schema import (
    alerts_sent,
    metadata,
    price_history,
    raw_responses,
    restock_alerts_sent,
    runs,
    settings,
)


def make_engine(database_url: str) -> Engine:
    """Cria a conexão com o banco a partir da URL (ex.: "sqlite:///data/monitor.db")."""
    engine = create_engine(database_url)
    if engine.dialect.name == "sqlite":
        # O SQLite só confere chaves estrangeiras se isso for ligado em cada conexão.
        @event.listens_for(engine, "connect")
        def _enable_foreign_keys(dbapi_connection: Any, _connection_record: Any) -> None:
            dbapi_connection.execute("PRAGMA foreign_keys = ON")

    return engine


class Repository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def create_schema(self) -> None:
        """Cria as tabelas que ainda não existem (as existentes não são alteradas)."""
        metadata.create_all(self._engine)

    # --- Execuções ---------------------------------------------------------

    def start_run(self, store: str, started_at: datetime) -> int:
        """Registra o início da coleta de uma loja e devolve o id da execução."""
        with self._engine.begin() as conn:
            result = conn.execute(
                insert(runs).values(store=store, started_at=started_at, status=RunStatus.RUNNING)
            )
            return result.inserted_primary_key[0]

    def finish_run(
        self,
        run_id: int,
        status: RunStatus,
        finished_at: datetime,
        offers_count: int | None = None,
        error_message: str | None = None,
    ) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                update(runs)
                .where(runs.c.id == run_id)
                .values(
                    status=status,
                    finished_at=finished_at,
                    offers_count=offers_count,
                    error_message=error_message,
                )
            )

    def previous_successful_run_id(self, store: str, before_run_id: int) -> int | None:
        """Id da última coleta que deu certo nessa loja, antes da execução atual.

        É a base da regra "a oferta sumiu e voltou": coletas com erro ou bloqueio
        são puladas, porque nelas a oferta não sumiu, só não foi vista.
        """
        query = select(func.max(runs.c.id)).where(
            runs.c.store == store,
            runs.c.status == RunStatus.OK,
            runs.c.id < before_run_id,
        )
        with self._engine.connect() as conn:
            return conn.execute(query).scalar()

    # --- Histórico de preços -----------------------------------------------

    def save_offers(self, run_id: int, offers: Sequence[Offer]) -> None:
        """Grava as ofertas de uma coleta, todas numa única transação."""
        if not offers:
            return
        rows = [_offer_to_row(run_id, offer) for offer in offers]
        with self._engine.begin() as conn:
            conn.execute(insert(price_history), rows)

    def installment_totals_in_run(self, run_id: int) -> dict[str, int | None]:
        """Total parcelado de cada oferta vista numa execução: {offer_key: total}."""
        query = select(price_history.c.offer_key, price_history.c.installment_total_cents).where(
            price_history.c.run_id == run_id
        )
        with self._engine.connect() as conn:
            return {row.offer_key: row.installment_total_cents for row in conn.execute(query)}

    def models_in_previous_runs(
        self, store: str, before_run_id: int, limit: int
    ) -> list[tuple[int, set[str]]]:
        """Modelos vistos em cada uma das últimas `limit` coletas bem-sucedidas da
        loja, antes da execução atual, da mais antiga para a mais nova.

        Ex.: [(3, {"ps5_pro"}), (5, set()), (8, {"ps5_pro", "ps5_slim_digital"})].
        Coletas bloqueadas ou com erro ficam de fora, como na regra de preço.
        """
        last_runs = (
            select(runs.c.id)
            .where(runs.c.store == store, runs.c.status == RunStatus.OK, runs.c.id < before_run_id)
            .order_by(runs.c.id.desc())
            .limit(limit)
        )
        with self._engine.connect() as conn:
            run_ids = list(conn.execute(last_runs).scalars())
            seen = select(price_history.c.run_id, price_history.c.model).where(
                price_history.c.run_id.in_(run_ids)
            )
            models: dict[int, set[str]] = defaultdict(set)
            for row in conn.execute(seen):
                models[row.run_id].add(row.model)
        return [(run_id, models[run_id]) for run_id in reversed(run_ids)]

    def model_seen_before(self, store: str, model: ConsoleModel, before_run_id: int) -> bool:
        """O modelo já apareceu nesta loja em alguma coleta anterior?"""
        query = select(
            exists().where(
                price_history.c.store == store,
                price_history.c.model == model,
                price_history.c.run_id < before_run_id,
            )
        )
        with self._engine.connect() as conn:
            return bool(conn.execute(query).scalar())

    def price_history_rows(self) -> list[dict[str, Any]]:
        """Todo o histórico de preços, da coleta mais antiga para a mais nova (para o gráfico)."""
        query = select(
            price_history.c.collected_at,
            price_history.c.store,
            price_history.c.model,
            price_history.c.installment_total_cents,
            price_history.c.cash_price_cents,
        ).order_by(price_history.c.collected_at, price_history.c.id)
        with self._engine.connect() as conn:
            # row._mapping é a linha como dicionário: {"collected_at": ..., "store": ...}
            return [dict(row._mapping) for row in conn.execute(query)]

    # --- Camada bruta -----------------------------------------------------

    def save_raw_responses(self, run_id: int, store: str, files: Sequence[RawFile]) -> None:
        """Registra no catálogo as respostas brutas guardadas numa coleta."""
        if not files:
            return
        rows = [{"run_id": run_id, "store": store, **asdict(file)} for file in files]
        with self._engine.begin() as conn:
            conn.execute(insert(raw_responses), rows)

    def raw_responses_in_run(self, run_id: int) -> list[dict[str, Any]]:
        """Catálogo das respostas brutas de uma execução, na ordem em que foram baixadas."""
        query = (
            select(raw_responses)
            .where(raw_responses.c.run_id == run_id)
            .order_by(raw_responses.c.id)
        )
        with self._engine.connect() as conn:
            return [dict(row._mapping) for row in conn.execute(query)]

    # --- Reprocessamento ----------------------------------------------------

    def runs_with_raw_responses(
        self, run_ids: Sequence[int] | None = None, store: str | None = None
    ) -> list[dict[str, Any]]:
        """Execuções com respostas brutas no catálogo, da mais antiga para a mais nova.

        Filtra pelos ids e pela loja, quando informados.
        """
        has_raw = exists().where(raw_responses.c.run_id == runs.c.id)
        query = select(runs).where(has_raw).order_by(runs.c.id)
        if run_ids is not None:
            query = query.where(runs.c.id.in_(run_ids))
        if store is not None:
            query = query.where(runs.c.store == store)
        with self._engine.connect() as conn:
            return [dict(row._mapping) for row in conn.execute(query)]

    def offers_in_run(self, run_id: int) -> list[dict[str, Any]]:
        """As ofertas gravadas numa execução, como linhas de price_history."""
        query = (
            select(price_history)
            .where(price_history.c.run_id == run_id)
            .order_by(price_history.c.id)
        )
        with self._engine.connect() as conn:
            return [dict(row._mapping) for row in conn.execute(query)]

    def replace_run_offers(
        self, run_id: int, offers: Sequence[Offer], error_message: str | None
    ) -> None:
        """Troca as ofertas de uma execução e a marca como ok, numa transação só.

        É o que o reprocessamento grava: se algo falhar no meio, nada muda.
        """
        rows = [_offer_to_row(run_id, offer) for offer in offers]  # valida antes de apagar
        with self._engine.begin() as conn:
            conn.execute(delete(price_history).where(price_history.c.run_id == run_id))
            if rows:
                conn.execute(insert(price_history), rows)
            conn.execute(
                update(runs)
                .where(runs.c.id == run_id)
                .values(status=RunStatus.OK, offers_count=len(rows), error_message=error_message)
            )

    # --- Alertas -----------------------------------------------------------

    def record_alert(
        self, run_id: int, offer: Offer, price_limit_cents: int, sent_at: datetime
    ) -> None:
        if offer.installment_total_cents is None:
            raise ValueError("só dá para registrar alerta de oferta com total parcelado")
        with self._engine.begin() as conn:
            conn.execute(
                insert(alerts_sent).values(
                    run_id=run_id,
                    offer_key=offer.offer_key,
                    installment_total_cents=offer.installment_total_cents,
                    price_limit_cents=price_limit_cents,
                    sent_at=sent_at,
                )
            )

    def last_alerted_totals(self) -> dict[str, int]:
        """Total do alerta mais recente de cada oferta: {offer_key: total}.

        Equivale a este SQL:
            SELECT a.offer_key, a.installment_total_cents
            FROM alerts_sent a
            JOIN (SELECT offer_key, MAX(id) AS last_id
                  FROM alerts_sent GROUP BY offer_key) latest
              ON a.id = latest.last_id
        """
        latest = (
            select(alerts_sent.c.offer_key, func.max(alerts_sent.c.id).label("last_id"))
            .group_by(alerts_sent.c.offer_key)
            .subquery("latest")
        )
        query = select(alerts_sent.c.offer_key, alerts_sent.c.installment_total_cents).join(
            latest, alerts_sent.c.id == latest.c.last_id
        )
        with self._engine.connect() as conn:
            return {row.offer_key: row.installment_total_cents for row in conn.execute(query)}

    # --- Avisos de volta ao estoque ----------------------------------------

    def record_restock_alert(self, run_id: int, offer: Offer, sent_at: datetime) -> None:
        """Registra o aviso de volta ao estoque do modelo da oferta, nesta loja."""
        if offer.model is None:
            raise ValueError("só dá para registrar aviso de oferta classificada")
        with self._engine.begin() as conn:
            conn.execute(
                insert(restock_alerts_sent).values(
                    run_id=run_id,
                    store=offer.store,
                    model=offer.model,
                    offer_key=offer.offer_key,
                    sent_at=sent_at,
                )
            )

    def last_restock_alert_run_ids(self, store: str) -> dict[str, int]:
        """Execução do último aviso de volta ao estoque de cada modelo na loja: {modelo: run_id}."""
        query = (
            select(restock_alerts_sent.c.model, func.max(restock_alerts_sent.c.run_id))
            .where(restock_alerts_sent.c.store == store)
            .group_by(restock_alerts_sent.c.model)
        )
        with self._engine.connect() as conn:
            return {model: run_id for model, run_id in conn.execute(query)}

    # --- Configurações -----------------------------------------------------

    def get_setting(self, key: str) -> str | None:
        with self._engine.connect() as conn:
            return conn.execute(select(settings.c.value).where(settings.c.key == key)).scalar()

    def set_setting(self, key: str, value: str, updated_at: datetime) -> None:
        """Grava ou substitui uma configuração.

        "Tenta atualizar; se nenhuma linha mudou, insere" funciona igual em
        qualquer banco. Os comandos prontos para isso (ON CONFLICT no SQLite e no
        Postgres, MERGE em outros) têm sintaxe diferente em cada um.
        """
        with self._engine.begin() as conn:
            result = conn.execute(
                update(settings)
                .where(settings.c.key == key)
                .values(value=value, updated_at=updated_at)
            )
            if result.rowcount == 0:
                conn.execute(insert(settings).values(key=key, value=value, updated_at=updated_at))

    def delete_setting(self, key: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(delete(settings).where(settings.c.key == key))


def _offer_to_row(run_id: int, offer: Offer) -> dict[str, Any]:
    if offer.model is None:
        raise ValueError(f"oferta {offer.offer_key} sem modelo: classifique antes de gravar")
    return {
        "run_id": run_id,
        "offer_key": offer.offer_key,
        "store": offer.store,
        "store_product_id": offer.store_product_id,
        "seller": offer.seller,
        "model": offer.model,
        "title": offer.title,
        "url": offer.url,
        "cash_price_cents": offer.cash_price_cents,
        "installments": offer.installments,
        "installment_value_cents": offer.installment_value_cents,
        "installment_total_cents": offer.installment_total_cents,
        "interest_free": offer.interest_free,
        "collected_at": offer.collected_at,
    }
