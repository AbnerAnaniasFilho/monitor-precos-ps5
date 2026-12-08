"""Testes do pipeline de ponta a ponta, com banco em memória e coletor e bot falsos.

Cada teste simula uma ou mais execuções seguidas, como se fossem de hora em hora.
"""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from monitor_ps5.alerts.telegram import TelegramError
from monitor_ps5.collectors.base import Collector, ParseError
from monitor_ps5.http_client import BlockedError
from monitor_ps5.models import ConsoleModel, Offer, RunStatus
from monitor_ps5.pipeline import Pipeline, transform_offers
from monitor_ps5.storage.raw import RawArchive, RawFile, read_raw_file
from monitor_ps5.storage.repository import Repository, make_engine
from monitor_ps5.storage.schema import runs

LIMITE = 350000
PRECO_MINIMO = 150000


class Relogio:
    """Relógio de mentira: cada chamada avança um minuto."""

    def __init__(self) -> None:
        self.agora = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        self.agora += timedelta(minutes=1)
        return self.agora


class ColetorFalso(Collector):
    def __init__(self, name: str = "kabum", offers=(), error: Exception | None = None) -> None:
        self.name = name
        self.offers = list(offers)
        self.error = error

    def collect(self) -> list[Offer]:
        if self.error:
            raise self.error
        return self.offers


class BotFalso:
    def __init__(self, falhar: bool = False) -> None:
        self.mensagens: list[str] = []
        self.falhar = falhar

    def send_message(self, text: str) -> None:
        if self.falhar:
            raise TelegramError("sendMessage: Bad Gateway")
        self.mensagens.append(text)


def oferta(codigo: str = "1", total: int | None = 340000, **alteracoes) -> Offer:
    dados = {
        "store": "kabum",
        "store_product_id": codigo,
        "title": "Console PlayStation 5 Slim Digital",
        "url": f"https://www.kabum.com.br/produto/{codigo}/console",
        "cash_price_cents": 320000,
        "collected_at": datetime(2026, 12, 2, 12, 0, tzinfo=UTC),
        "seller": "KaBuM!",
        "installments": 10,
        "installment_value_cents": None if total is None else total // 10,
        "installment_total_cents": total,
        "interest_free": True,
    }
    return Offer(**(dados | alteracoes))


@pytest.fixture
def engine():
    return make_engine("sqlite://")


@pytest.fixture
def repo(engine) -> Repository:
    repositorio = Repository(engine)
    repositorio.create_schema()
    return repositorio


@pytest.fixture
def bot() -> BotFalso:
    return BotFalso()


@pytest.fixture
def pipeline(repo, bot) -> Pipeline:
    return Pipeline(repo, bot, LIMITE, PRECO_MINIMO, clock=Relogio())


def executar(pipeline: Pipeline, *offers: Offer) -> dict[str, RunStatus]:
    return pipeline.run([ColetorFalso(offers=offers)])


# --- Transformação ----------------------------------------------------------


def test_transformacao_classifica_e_descarta_o_que_nao_interessa():
    resultado = transform_offers(
        [
            oferta("1"),
            oferta("2", title="Controle Sem Fio DualSense PS5"),  # acessório
            oferta("3", cash_price_cents=29900),  # barato demais para ser console
            oferta("1"),  # repetida
        ],
        PRECO_MINIMO,
    )
    assert [o.store_product_id for o in resultado] == ["1"]
    assert resultado[0].model == ConsoleModel.SLIM_DIGITAL


# --- Uma execução -----------------------------------------------------------


def test_primeira_execucao_grava_historico_e_alerta_so_o_que_esta_no_limite(repo, bot, pipeline):
    resultado = executar(pipeline, oferta("1", 340000), oferta("2", 380000))

    assert resultado == {"kabum": RunStatus.OK}
    assert len(bot.mensagens) == 1
    assert "R$ 3.400,00" in bot.mensagens[0]
    assert repo.installment_totals_in_run(1) == {"kabum:1": 340000, "kabum:2": 380000}
    assert repo.last_alerted_totals() == {"kabum:1": 340000}


def test_falha_de_uma_loja_nao_derruba_as_outras(engine, bot, pipeline):
    resultado = pipeline.run(
        [
            ColetorFalso("quebrada", error=RuntimeError("página mudou")),
            ColetorFalso("bloqueada", error=BlockedError("HTTP 403")),
            ColetorFalso("kabum", offers=[oferta()]),
        ]
    )
    assert resultado == {
        "quebrada": RunStatus.ERROR,
        "bloqueada": RunStatus.BLOCKED,
        "kabum": RunStatus.OK,
    }
    assert len(bot.mensagens) == 1
    with engine.connect() as conn:
        erros = dict(conn.execute(select(runs.c.store, runs.c.error_message)).all())
    assert "página mudou" in erros["quebrada"]
    assert erros["bloqueada"] == "HTTP 403"


# --- Várias execuções seguidas ----------------------------------------------


def test_mesma_oferta_na_execucao_seguinte_nao_repete_o_alerta(bot, pipeline):
    executar(pipeline, oferta())
    executar(pipeline, oferta())
    assert len(bot.mensagens) == 1


def test_preco_caiu_ainda_mais_alerta_de_novo(bot, pipeline):
    executar(pipeline, oferta(total=340000))
    executar(pipeline, oferta(total=330000))
    assert len(bot.mensagens) == 2


def test_oferta_que_sumiu_e_voltou_alerta_de_novo(bot, pipeline):
    executar(pipeline, oferta())
    executar(pipeline)  # a oferta sumiu da loja
    executar(pipeline, oferta())
    assert len(bot.mensagens) == 2


def test_bloqueio_no_meio_nao_conta_como_sumico(repo, bot):
    pipeline = Pipeline(repo, bot, LIMITE, PRECO_MINIMO, clock=Relogio())
    executar(pipeline, oferta())
    pipeline.run([ColetorFalso(error=BlockedError("HTTP 403"))])  # não deu para ver a loja
    executar(pipeline, oferta())
    assert len(bot.mensagens) == 1


def test_falha_no_telegram_nao_registra_o_alerta_e_tenta_de_novo(repo):
    bot_fora_do_ar = BotFalso(falhar=True)
    executar(Pipeline(repo, bot_fora_do_ar, LIMITE, PRECO_MINIMO, clock=Relogio()), oferta())
    assert repo.last_alerted_totals() == {}

    bot = BotFalso()
    executar(Pipeline(repo, bot, LIMITE, PRECO_MINIMO, clock=Relogio()), oferta())
    assert len(bot.mensagens) == 1


def test_dry_run_nao_envia_nem_registra(repo, caplog):
    caplog.set_level("INFO")
    executar(Pipeline(repo, None, LIMITE, PRECO_MINIMO, dry_run=True), oferta())
    assert repo.last_alerted_totals() == {}
    assert "alerta (dry-run, não enviado)" in caplog.messages  # o alerta aparece no log
    [concluida] = [r for r in caplog.records if r.getMessage() == "coleta concluída"]
    assert concluida.alerts == 1  # e entra na contagem

    bot = BotFalso()
    executar(Pipeline(repo, bot, LIMITE, PRECO_MINIMO), oferta())  # a execução de verdade alerta
    assert len(bot.mensagens) == 1


def test_sem_bot_so_roda_em_dry_run(repo):
    with pytest.raises(ValueError, match="dry-run"):
        Pipeline(repo, None, LIMITE, PRECO_MINIMO)


# --- Camada bruta -----------------------------------------------------------


class ColetorQueBaixa(Collector):
    """Faz o que o HttpClient faria: entrega a página baixada à camada bruta."""

    def __init__(self, name: str, arquivo: RawArchive, error: Exception | None = None) -> None:
        self.name = name
        self.arquivo = arquivo
        self.error = error

    def collect(self) -> list[Offer]:
        pagina = f"<html>{self.name}</html>".encode()
        self.arquivo.record(f"https://{self.name}.test/ps5", 200, "text/html", pagina)
        if self.error:
            raise self.error
        return []


class ArquivoQuebrado(RawArchive):
    def flush(self, store: str, run_id: int) -> list[RawFile]:
        raise OSError("disco cheio")


def test_guarda_a_resposta_bruta_de_cada_loja_mesmo_quando_a_coleta_falha(repo, bot, tmp_path):
    arquivo = RawArchive(tmp_path)
    pipeline = Pipeline(repo, bot, LIMITE, PRECO_MINIMO, clock=Relogio(), raw_archive=arquivo)

    resultado = pipeline.run(
        [
            ColetorQueBaixa("kabum", arquivo, error=ParseError("sem __NEXT_DATA__")),
            ColetorQueBaixa("americanas", arquivo),
        ]
    )

    assert resultado == {"kabum": RunStatus.ERROR, "americanas": RunStatus.OK}
    [kabum] = repo.raw_responses_in_run(1)
    [americanas] = repo.raw_responses_in_run(2)
    assert (kabum["store"], americanas["store"]) == ("kabum", "americanas")
    # A página que quebrou o parser ficou guardada para investigar.
    assert read_raw_file(tmp_path, kabum["path"]) == b"<html>kabum</html>"


def test_falha_ao_guardar_o_bruto_nao_derruba_a_coleta(repo, bot, tmp_path, caplog):
    arquivo = ArquivoQuebrado(tmp_path)
    pipeline = Pipeline(repo, bot, LIMITE, PRECO_MINIMO, clock=Relogio(), raw_archive=arquivo)

    resultado = pipeline.run([ColetorFalso(offers=[oferta()])])

    assert resultado == {"kabum": RunStatus.OK}
    assert len(bot.mensagens) == 1
    assert "falha ao guardar as respostas brutas" in caplog.messages
