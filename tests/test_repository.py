"""Testes do repositório com SQLite em memória: cada teste ganha um banco novo e vazio."""

from datetime import UTC, datetime, timedelta, timezone

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from monitor_ps5.models import ConsoleModel, Offer, RunStatus
from monitor_ps5.storage.raw import RawFile
from monitor_ps5.storage.repository import Repository, make_engine
from monitor_ps5.storage.schema import price_history, runs

AGORA = datetime(2026, 12, 1, 15, 0, tzinfo=UTC)


@pytest.fixture
def engine():
    return make_engine("sqlite://")  # "sqlite://" sem caminho = banco só na memória


@pytest.fixture
def repo(engine) -> Repository:
    repositorio = Repository(engine)
    repositorio.create_schema()
    return repositorio


def criar_oferta(**alteracoes) -> Offer:
    dados = {
        "store": "kabum",
        "store_product_id": "1050570",
        "title": "Console Sony PlayStation 5 Edição Digital Slim",
        "url": "https://www.kabum.com.br/produto/1050570/console",
        "cash_price_cents": 437007,
        "collected_at": AGORA,
        "seller": "KaBuM!",
        "installments": 10,
        "installment_value_cents": 46990,
        "installment_total_cents": 469900,
        "interest_free": True,
        "model": ConsoleModel.SLIM_DIGITAL,
    }
    return Offer(**(dados | alteracoes))


def executar_coleta(repo: Repository, store: str, status: RunStatus) -> int:
    run_id = repo.start_run(store, AGORA)
    repo.finish_run(run_id, status, AGORA)
    return run_id


# --- Execuções -------------------------------------------------------------


def test_execucao_comeca_como_running_e_termina_com_status(repo, engine):
    run_id = repo.start_run("kabum", AGORA)
    with engine.connect() as conn:
        assert conn.execute(select(runs.c.status)).scalar() == "running"

    repo.finish_run(run_id, RunStatus.BLOCKED, AGORA, error_message="HTTP 403")
    with engine.connect() as conn:
        linha = conn.execute(select(runs)).one()
    assert linha.status == "blocked"
    assert linha.error_message == "HTTP 403"


def test_ultima_coleta_ok_pula_erros_bloqueios_e_outras_lojas(repo):
    ok_antiga = executar_coleta(repo, "kabum", RunStatus.OK)
    executar_coleta(repo, "kabum", RunStatus.BLOCKED)
    executar_coleta(repo, "magalu", RunStatus.OK)
    executar_coleta(repo, "kabum", RunStatus.ERROR)
    atual = repo.start_run("kabum", AGORA)

    assert repo.previous_successful_run_id("kabum", before_run_id=atual) == ok_antiga


def test_primeira_coleta_nao_tem_anterior(repo):
    atual = repo.start_run("kabum", AGORA)
    assert repo.previous_successful_run_id("kabum", before_run_id=atual) is None


# --- Histórico de preços ---------------------------------------------------


def test_grava_ofertas_e_le_totais_da_execucao(repo):
    run_id = repo.start_run("kabum", AGORA)
    repo.save_offers(
        run_id,
        [
            criar_oferta(),
            criar_oferta(store_product_id="999", installment_total_cents=None),
        ],
    )
    assert repo.installment_totals_in_run(run_id) == {
        "kabum:1050570": 469900,
        "kabum:999": None,  # oferta sem parcelamento também é guardada
    }


def test_data_volta_do_banco_em_utc_e_com_fuso(repo, engine):
    horario_de_brasilia = datetime(2026, 12, 1, 12, 0, tzinfo=timezone(timedelta(hours=-3)))
    run_id = repo.start_run("kabum", AGORA)
    repo.save_offers(run_id, [criar_oferta(collected_at=horario_de_brasilia)])

    with engine.connect() as conn:
        gravado = conn.execute(select(price_history.c.collected_at)).scalar()
    assert gravado == datetime(2026, 12, 1, 15, 0, tzinfo=UTC)  # 12h em Brasília = 15h UTC
    assert gravado.tzinfo == UTC


def test_nao_grava_oferta_sem_modelo(repo):
    run_id = repo.start_run("kabum", AGORA)
    with pytest.raises(ValueError, match="sem modelo"):
        repo.save_offers(run_id, [criar_oferta(model=None)])


def test_chave_estrangeira_e_conferida(repo):
    with pytest.raises(IntegrityError):
        repo.save_offers(run_id=999, offers=[criar_oferta()])  # execução 999 não existe


def test_historico_completo_em_ordem_de_coleta(repo):
    depois = AGORA + timedelta(hours=1)
    run_1 = executar_coleta(repo, "kabum", RunStatus.OK)
    run_2 = executar_coleta(repo, "americanas", RunStatus.OK)
    # gravadas fora de ordem de propósito: a consulta é quem ordena
    repo.save_offers(run_2, [criar_oferta(store="americanas", collected_at=depois)])
    repo.save_offers(run_1, [criar_oferta(installment_total_cents=None)])

    linhas = repo.price_history_rows()

    assert [(linha["store"], linha["collected_at"]) for linha in linhas] == [
        ("kabum", AGORA),
        ("americanas", depois),
    ]
    assert linhas[0] == {
        "collected_at": AGORA,
        "store": "kabum",
        "model": "ps5_slim_digital",
        "installment_total_cents": None,
        "cash_price_cents": 437007,
    }


def test_historico_vazio(repo):
    assert repo.price_history_rows() == []


# --- Alertas ---------------------------------------------------------------


def test_ultimo_alerta_de_cada_oferta(repo):
    run_id = repo.start_run("kabum", AGORA)
    repo.record_alert(run_id, criar_oferta(installment_total_cents=349900), 350000, AGORA)
    repo.record_alert(run_id, criar_oferta(installment_total_cents=339900), 350000, AGORA)
    repo.record_alert(
        run_id, criar_oferta(store_product_id="2", installment_total_cents=345000), 350000, AGORA
    )

    assert repo.last_alerted_totals() == {
        "kabum:1050570": 339900,  # o mais recente, não o primeiro
        "kabum:2": 345000,
    }


def test_sem_alertas_devolve_dicionario_vazio(repo):
    assert repo.last_alerted_totals() == {}


# --- Volta ao estoque ------------------------------------------------------


def test_modelos_vistos_em_cada_coleta_anterior_da_loja(repo):
    primeira = repo.start_run("kabum", AGORA)
    repo.save_offers(
        primeira,
        [criar_oferta(), criar_oferta(store_product_id="636960", model=ConsoleModel.PRO)],
    )
    repo.finish_run(primeira, RunStatus.OK, AGORA)
    executar_coleta(repo, "kabum", RunStatus.ERROR)  # coleta com erro não entra
    outra_loja = executar_coleta(repo, "americanas", RunStatus.OK)
    repo.save_offers(outra_loja, [criar_oferta(store="americanas")])
    vazia = executar_coleta(repo, "kabum", RunStatus.OK)  # deu certo, mas sem PS5
    atual = repo.start_run("kabum", AGORA)

    assert repo.models_in_previous_runs("kabum", before_run_id=atual, limit=10) == [
        (primeira, {"ps5_slim_digital", "ps5_pro"}),
        (vazia, set()),
    ]
    assert repo.models_in_previous_runs("kabum", before_run_id=atual, limit=1) == [(vazia, set())]
    assert repo.models_in_previous_runs("kabum", before_run_id=primeira, limit=10) == []


def test_modelo_ja_visto_na_loja(repo):
    primeira = repo.start_run("kabum", AGORA)
    repo.save_offers(primeira, [criar_oferta(model=ConsoleModel.PRO)])
    atual = repo.start_run("kabum", AGORA)

    assert repo.model_seen_before("kabum", ConsoleModel.PRO, before_run_id=atual)
    assert not repo.model_seen_before("kabum", ConsoleModel.SLIM_DISC, before_run_id=atual)
    assert not repo.model_seen_before("americanas", ConsoleModel.PRO, before_run_id=atual)
    assert not repo.model_seen_before("kabum", ConsoleModel.PRO, before_run_id=primeira)


def test_ultimo_aviso_de_estoque_de_cada_modelo_na_loja(repo):
    primeira = repo.start_run("kabum", AGORA)
    segunda = repo.start_run("kabum", AGORA)
    pro = criar_oferta(model=ConsoleModel.PRO)
    repo.record_restock_alert(primeira, pro, AGORA)
    repo.record_restock_alert(segunda, pro, AGORA)
    repo.record_restock_alert(primeira, criar_oferta(), AGORA)
    repo.record_restock_alert(segunda, criar_oferta(store="americanas"), AGORA)

    assert repo.last_restock_alert_run_ids("kabum") == {
        "ps5_pro": segunda,
        "ps5_slim_digital": primeira,
    }
    assert repo.last_restock_alert_run_ids("pichau") == {}


def test_nao_registra_aviso_de_estoque_sem_modelo(repo):
    run_id = repo.start_run("kabum", AGORA)
    with pytest.raises(ValueError, match="classificada"):
        repo.record_restock_alert(run_id, criar_oferta(model=None), AGORA)


# --- Camada bruta ----------------------------------------------------------


def arquivo_bruto(numero: int) -> RawFile:
    return RawFile(
        url=f"https://loja.test/api?p={numero}",
        status_code=200,
        content_type="application/json",
        size_bytes=1000 * numero,
        sha256=f"{numero:064x}",
        path=f"2026-12-01/americanas/150000_run1_{numero}.json.gz",
        fetched_at=AGORA,
    )


def test_catalogo_da_camada_bruta_por_execucao(repo):
    primeira = repo.start_run("americanas", AGORA)
    segunda = repo.start_run("americanas", AGORA)
    repo.save_raw_responses(primeira, "americanas", [arquivo_bruto(1), arquivo_bruto(2)])
    repo.save_raw_responses(segunda, "americanas", [])  # nada baixado: nada gravado

    linhas = repo.raw_responses_in_run(primeira)

    assert [linha["path"] for linha in linhas] == [arquivo_bruto(1).path, arquivo_bruto(2).path]
    assert linhas[0]["store"] == "americanas"
    assert linhas[0]["fetched_at"] == AGORA  # volta em UTC, com fuso
    assert repo.raw_responses_in_run(segunda) == []


# --- Reprocessamento --------------------------------------------------------


def test_execucoes_com_bruto_filtradas_por_id_e_loja(repo):
    kabum = executar_coleta(repo, "kabum", RunStatus.OK)
    executar_coleta(repo, "kabum", RunStatus.OK)  # sem bruto: fica de fora
    americanas = executar_coleta(repo, "americanas", RunStatus.ERROR)
    for run_id, store in ((kabum, "kabum"), (americanas, "americanas")):
        repo.save_raw_responses(run_id, store, [arquivo_bruto(run_id)])

    assert [run["id"] for run in repo.runs_with_raw_responses()] == [kabum, americanas]
    [so_kabum] = repo.runs_with_raw_responses(store="kabum")
    assert (so_kabum["id"], so_kabum["status"]) == (kabum, RunStatus.OK)
    assert [run["id"] for run in repo.runs_with_raw_responses(run_ids=[americanas])] == [americanas]


def test_troca_as_ofertas_da_execucao_e_marca_ok(repo, engine):
    run_id = repo.start_run("kabum", AGORA)
    repo.finish_run(run_id, RunStatus.ERROR, AGORA, error_message="ParseError('x')")
    outra = repo.start_run("kabum", AGORA)
    repo.save_offers(outra, [criar_oferta()])
    repo.save_offers(run_id, [criar_oferta(store_product_id="velha")])

    novas = [criar_oferta(store_product_id="1"), criar_oferta(store_product_id="2")]
    repo.replace_run_offers(run_id, novas, error_message="reprocessada")

    linhas = repo.offers_in_run(run_id)
    assert [linha["offer_key"] for linha in linhas] == ["kabum:1", "kabum:2"]
    assert len(repo.offers_in_run(outra)) == 1  # as outras execuções não mudam
    with engine.connect() as conn:
        status, total, mensagem = conn.execute(
            select(runs.c.status, runs.c.offers_count, runs.c.error_message).where(
                runs.c.id == run_id
            )
        ).one()
    assert (status, total, mensagem) == (RunStatus.OK, 2, "reprocessada")


def test_troca_que_falha_nao_apaga_nada(repo):
    run_id = executar_coleta(repo, "kabum", RunStatus.OK)
    repo.save_offers(run_id, [criar_oferta()])

    with pytest.raises(ValueError, match="sem modelo"):
        repo.replace_run_offers(run_id, [criar_oferta(model=None)], error_message=None)

    assert len(repo.offers_in_run(run_id)) == 1


# --- Configurações ---------------------------------------------------------


def test_configuracao_grava_substitui_e_apaga(repo):
    assert repo.get_setting("price_limit_cents") is None

    repo.set_setting("price_limit_cents", "330000", AGORA)
    assert repo.get_setting("price_limit_cents") == "330000"

    repo.set_setting("price_limit_cents", "320000", AGORA)  # a mesma chave de novo
    assert repo.get_setting("price_limit_cents") == "320000"

    repo.delete_setting("price_limit_cents")
    assert repo.get_setting("price_limit_cents") is None
