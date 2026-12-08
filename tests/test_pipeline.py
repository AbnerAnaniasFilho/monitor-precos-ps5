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


# --- Volta ao estoque -------------------------------------------------------

ACIMA_DO_LIMITE = 380000  # o aviso de estoque sai com qualquer preço


def com_aviso_de_estoque(repo, bot, **opcoes) -> Pipeline:
    return Pipeline(
        repo, bot, LIMITE, PRECO_MINIMO, clock=Relogio(), restock_min_missed_runs=2, **opcoes
    )


def coletas(pipeline: Pipeline, *execucoes) -> None:
    """Roda uma coleta do KaBuM! por item: lista de ofertas ou exceção (ex.: bloqueio)."""
    for execucao in execucoes:
        if isinstance(execucao, Exception):
            pipeline.run([ColetorFalso(error=execucao)])
        else:
            pipeline.run([ColetorFalso(offers=execucao)])


def slim(codigo: str = "1", total: int = ACIMA_DO_LIMITE, **alteracoes) -> Offer:
    return oferta(codigo, total, **alteracoes)


def test_modelo_que_faltou_2_coletas_e_voltou_avisa_uma_vez(repo, bot):
    pipeline = com_aviso_de_estoque(repo, bot)
    coletas(pipeline, [slim()], [], [], [slim()])

    assert len(bot.mensagens) == 1
    assert bot.mensagens[0].startswith("📦 <b>PS5 Slim Digital</b> voltou ao estoque!")
    assert "R$ 3.800,00" in bot.mensagens[0]  # acima do limite, e mesmo assim avisa

    coletas(pipeline, [slim()], [slim()])
    assert len(bot.mensagens) == 1  # continua em estoque: não repete


def test_falta_de_uma_coleta_so_nao_avisa(bot, repo):
    coletas(com_aviso_de_estoque(repo, bot), [slim()], [], [slim()])
    assert bot.mensagens == []


def test_coleta_bloqueada_nao_conta_como_falta(bot, repo):
    coletas(com_aviso_de_estoque(repo, bot), [slim()], [], BlockedError("HTTP 403"), [slim()])
    assert bot.mensagens == []


def test_modelo_novo_na_loja_apareceu_no_estoque(bot, repo):
    pro = slim("9", title="Console PlayStation 5 Pro 2TB")
    coletas(com_aviso_de_estoque(repo, bot), [slim()], [slim()], [slim(), pro])

    assert len(bot.mensagens) == 1
    assert bot.mensagens[0].startswith("📦 <b>PS5 Pro</b> apareceu no estoque!")


def test_primeiras_coletas_da_loja_nao_avisam(bot, repo):
    coletas(com_aviso_de_estoque(repo, bot), [slim()], [slim()])
    assert bot.mensagens == []


def test_aviso_mostra_a_oferta_mais_barata_do_modelo(bot, repo):
    caro, barato = slim("1", total=390000), slim("2", total=381000)
    coletas(com_aviso_de_estoque(repo, bot), [], [], [caro, barato])

    [mensagem] = bot.mensagens
    assert "R$ 3.810,00" in mensagem
    assert "/produto/2/" in mensagem
    assert repo.last_restock_alert_run_ids("kabum") == {"ps5_slim_digital": 3}


def test_falha_no_telegram_tenta_o_aviso_de_estoque_de_novo(repo):
    coletas(com_aviso_de_estoque(repo, BotFalso(falhar=True)), [slim()], [], [], [slim()])
    assert repo.last_restock_alert_run_ids("kabum") == {}  # o envio falhou: nada registrado

    bot = BotFalso()
    coletas(com_aviso_de_estoque(repo, bot), [slim()], [slim()])
    assert len(bot.mensagens) == 1  # tentou de novo na execução seguinte, e só uma vez
    assert "voltou ao estoque" in bot.mensagens[0]


def test_preco_no_limite_e_volta_ao_estoque_sao_avisos_separados(bot, repo):
    coletas(com_aviso_de_estoque(repo, bot), [slim(total=340000)], [], [])
    assert len(bot.mensagens) == 1  # o alerta de preço da primeira coleta

    coletas(com_aviso_de_estoque(repo, bot), [slim(total=340000)])
    novas = bot.mensagens[1:]
    assert len(novas) == 2
    assert any("dentro do seu limite" in m for m in novas)
    assert any("voltou ao estoque" in m for m in novas)


def test_aviso_de_estoque_desligado(bot, repo):
    coletas(Pipeline(repo, bot, LIMITE, PRECO_MINIMO), [slim()], [], [], [slim()])
    assert bot.mensagens == []


def test_aviso_de_estoque_em_dry_run_so_vai_para_o_log(repo, caplog):
    caplog.set_level("INFO")
    pipeline = com_aviso_de_estoque(repo, None, dry_run=True)
    coletas(pipeline, [slim()], [], [], [slim()])

    [aviso] = [r for r in caplog.records if getattr(r, "kind", None) == "restock"]
    assert aviso.getMessage() == "alerta (dry-run, não enviado)"
    assert "voltou ao estoque" in aviso.text
    assert caplog.records[-1].restock_alerts == 1  # contado em "coleta concluída"
    assert repo.last_restock_alert_run_ids("kabum") == {}  # mas não registrado
