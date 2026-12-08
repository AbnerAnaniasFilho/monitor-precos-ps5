"""Tabelas do banco, descritas com SQLAlchemy Core.

O SQLAlchemy gera o CREATE TABLE certo para cada banco, então o mesmo código
serve para SQLite e Postgres.
"""

from datetime import UTC, datetime

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
)
from sqlalchemy.engine import Dialect
from sqlalchemy.types import TypeDecorator


class UtcDateTime(TypeDecorator[datetime]):
    """Data e hora sempre em UTC e com fuso, em qualquer banco.

    O SQLite não guarda fuso horário: sem este tipo, uma data gravada como
    "15:00 UTC" voltaria só como "15:00", sem fuso, e o Offer recusaria.
    Na gravação converte para UTC; na leitura, devolve o fuso UTC.
    """

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("data sem fuso horário não pode ir para o banco (use UTC)")
        return value.astimezone(UTC).replace(tzinfo=None)

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        return None if value is None else value.replace(tzinfo=UTC)


metadata = MetaData()

# Uma linha por loja a cada execução: serve para observar a saúde do pipeline
# (quantas coletas deram certo, quais lojas bloquearam) e para a regra de alerta
# saber qual foi a última coleta que funcionou.
runs = Table(
    "runs",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("store", String(50), nullable=False),
    Column("started_at", UtcDateTime, nullable=False),
    Column("finished_at", UtcDateTime),
    Column("status", String(20), nullable=False),
    Column("offers_count", Integer),
    Column("error_message", Text),
    Index("ix_runs_store_status", "store", "status"),
)

# Uma linha por oferta a cada coleta: é o histórico de preços.
price_history = Table(
    "price_history",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("run_id", ForeignKey("runs.id"), nullable=False),
    Column("offer_key", String(200), nullable=False),
    Column("store", String(50), nullable=False),
    Column("store_product_id", String(100), nullable=False),
    Column("seller", String(200)),
    Column("model", String(30), nullable=False),
    Column("title", Text, nullable=False),
    Column("url", Text, nullable=False),
    Column("cash_price_cents", Integer, nullable=False),
    Column("installments", Integer),
    Column("installment_value_cents", Integer),
    Column("installment_total_cents", Integer),
    Column("interest_free", Boolean),
    Column("collected_at", UtcDateTime, nullable=False),
    # Os índices aceleram as consultas mais comuns: tudo de uma execução, e o
    # histórico de uma oferta ao longo do tempo (usado no gráfico).
    Index("ix_price_history_run_id", "run_id"),
    Index("ix_price_history_offer_key_collected_at", "offer_key", "collected_at"),
)

# Um registro por alerta enviado: é o que impede de repetir o mesmo alerta.
alerts_sent = Table(
    "alerts_sent",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("run_id", ForeignKey("runs.id"), nullable=False),
    Column("offer_key", String(200), nullable=False),
    Column("installment_total_cents", Integer, nullable=False),
    Column("price_limit_cents", Integer, nullable=False),  # o limite que valia na hora
    Column("sent_at", UtcDateTime, nullable=False),
    Index("ix_alerts_sent_offer_key", "offer_key"),
)

# Um registro por aviso de "voltou ao estoque" enviado. A unidade é o modelo na
# loja (não a oferta): a regra (alerts/rules.py) só avisa de novo depois de uma
# nova falta.
restock_alerts_sent = Table(
    "restock_alerts_sent",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("run_id", ForeignKey("runs.id"), nullable=False),
    Column("store", String(50), nullable=False),
    Column("model", String(30), nullable=False),
    Column("offer_key", String(200), nullable=False),  # a oferta mostrada no aviso
    Column("sent_at", UtcDateTime, nullable=False),
    Index("ix_restock_alerts_sent_store_model", "store", "model"),
)

# Catálogo da camada bruta: uma linha por resposta de loja guardada em data/raw/.
# O conteúdo fica no arquivo (ver storage/raw.py); aqui, só o que é preciso para
# achá-lo e conferi-lo.
raw_responses = Table(
    "raw_responses",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("run_id", ForeignKey("runs.id"), nullable=False),
    Column("store", String(50), nullable=False),
    Column("url", Text, nullable=False),
    Column("status_code", Integer, nullable=False),
    Column("content_type", String(200), nullable=False),
    Column("size_bytes", Integer, nullable=False),  # sem compressão
    Column("sha256", String(64), nullable=False),
    Column("path", Text, nullable=False),  # relativo a data/raw/
    Column("fetched_at", UtcDateTime, nullable=False),
    Index("ix_raw_responses_run_id", "run_id"),
)

# Configurações que mudam em tempo de execução, como o limite definido pelo /limite.
settings = Table(
    "settings",
    metadata,
    Column("key", String(100), primary_key=True),
    Column("value", Text, nullable=False),
    Column("updated_at", UtcDateTime, nullable=False),
)
