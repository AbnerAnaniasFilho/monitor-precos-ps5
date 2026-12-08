"""Testes do reprocessamento.

As "coletas passadas" são feitas pelo pipeline de verdade, com os coletores reais
e páginas salvas das lojas (o httpx.MockTransport faz o papel dos sites, sem
rede). Assim, o bruto guardado é exatamente o que uma coleta real guardaria.
"""

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from sqlalchemy import delete, select, update

from monitor_ps5.collectors.americanas import AmericanasCollector
from monitor_ps5.collectors.base import ParseError
from monitor_ps5.collectors.kabum import CATALOG_URL, KabumCollector
from monitor_ps5.config import load_config
from monitor_ps5.http_client import HttpClient
from monitor_ps5.models import ConsoleModel, Offer, RunStatus
from monitor_ps5.pipeline import Pipeline
from monitor_ps5.reprocess import (
    FieldChange,
    OfferDiff,
    Outcome,
    RunResult,
    compare_offers,
    format_result,
    main,
    reprocess,
)
from monitor_ps5.storage.raw import RawArchive
from monitor_ps5.storage.repository import Repository, make_engine
from monitor_ps5.storage.schema import price_history, raw_responses, runs

FIXTURES = Path(__file__).parent / "fixtures"
PAGINA_KABUM = (FIXTURES / "kabum" / "consoles_playstation.html").read_bytes()
JSON_AMERICANAS = (FIXTURES / "americanas" / "ps5_categoria.json").read_bytes()
CONFIG_DO_PROJETO = Path(__file__).parent.parent / "config.toml"
CONFIG = load_config(CONFIG_DO_PROJETO, env_path=None)
LOJAS = CONFIG.stores
PRECO_MINIMO = CONFIG.min_sane_price_cents

COLETA = datetime(2026, 12, 8, 1, 36, 50, tzinfo=UTC)
AGORA = datetime(2026, 12, 9, 10, 0, tzinfo=UTC)  # hora do reprocessamento


def sites_falsos(pagina_kabum: bytes = PAGINA_KABUM, status_kabum: int = 200):
    def responder(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /\n")
        if request.url.host == "www.kabum.com.br":
            html = {"content-type": "text/html; charset=utf-8"}
            return httpx.Response(status_kabum, content=pagina_kabum, headers=html)
        json = {"content-type": "application/json; charset=utf-8"}
        return httpx.Response(200, content=JSON_AMERICANAS, headers=json)

    return httpx.MockTransport(responder)


def kabum(cliente) -> KabumCollector:
    return KabumCollector(cliente, allowed_sellers=LOJAS["kabum"].allowed_sellers)


def americanas(cliente) -> AmericanasCollector:
    return AmericanasCollector(cliente, allowed_sellers=LOJAS["americanas"].allowed_sellers)


class KabumComBug(KabumCollector):
    """Baixa a página certa, mas o parser da época tinha um bug."""

    def collect(self) -> list[Offer]:
        self._client.get_text(CATALOG_URL)
        raise ParseError("bug no parser antigo")


def coleta_passada(repo: Repository, raw_dir: Path, *coletores, **site) -> list[RunStatus]:
    """Uma coleta como a do Actions, em dry-run: grava histórico e bruto."""
    arquivo = RawArchive(raw_dir, clock=lambda: COLETA)
    transporte = sites_falsos(**site)
    with HttpClient(transport=transporte, sleep=lambda _: None, raw_archive=arquivo) as cliente:
        pipeline = Pipeline(
            repo,
            None,
            350000,
            PRECO_MINIMO,
            dry_run=True,
            clock=lambda: COLETA,
            raw_archive=arquivo,
        )
        resultado = pipeline.run([fabrica(cliente) for fabrica in coletores])
    return list(resultado.values())


def reprocessar(repo: Repository, raw_dir: Path, lojas=LOJAS, **opcoes) -> list[RunResult]:
    return reprocess(repo, raw_dir, lojas, PRECO_MINIMO, clock=lambda: AGORA, **opcoes)


@pytest.fixture
def engine():
    return make_engine("sqlite://")


@pytest.fixture
def repo(engine) -> Repository:
    repositorio = Repository(engine)
    repositorio.create_schema()
    return repositorio


def oferta_fantasma() -> Offer:
    return Offer(
        store="kabum",
        store_product_id="fantasma",
        title="Console PlayStation 5 Slim Digital",
        url="https://www.kabum.com.br/produto/fantasma",
        cash_price_cents=300000,
        collected_at=COLETA,
        model=ConsoleModel.SLIM_DIGITAL,
    )


def adulterar_historico(repo: Repository, engine, run_id: int) -> tuple[str, str, int]:
    """Simula um histórico gravado por um código antigo, diferente do de hoje.

    Muda o total de uma oferta, apaga outra e inclui uma que não existe na página.
    Devolve (oferta alterada, oferta apagada, total verdadeiro da alterada).
    """
    primeira, segunda = repo.offers_in_run(run_id)[:2]
    with engine.begin() as conn:
        conn.execute(
            update(price_history)
            .where(price_history.c.id == primeira["id"])
            .values(installment_total_cents=1)
        )
        conn.execute(delete(price_history).where(price_history.c.id == segunda["id"]))
    repo.save_offers(run_id, [oferta_fantasma()])
    return primeira["offer_key"], segunda["offer_key"], primeira["installment_total_cents"]


# --- Comparação -------------------------------------------------------------


def test_compara_ofertas_novas_sumidas_e_campos_alterados():
    gravadas = [
        {"offer_key": "kabum:fantasma", "model": "ps5_pro"},
        {
            "offer_key": "kabum:1",
            "model": "ps5_slim_digital",
            "seller": "KaBuM!",
            "title": "PS5",
            "url": "u",
            "cash_price_cents": 300000,
            "installments": 10,
            "installment_value_cents": 33000,
            "installment_total_cents": 330000,
            "interest_free": True,
        },
    ]
    base = Offer(
        store="kabum",
        store_product_id="1",
        title="PS5",
        url="u",
        cash_price_cents=300000,
        collected_at=COLETA,
        seller="KaBuM!",
        installments=10,
        installment_value_cents=33000,
        installment_total_cents=330000,
        interest_free=True,
        model=ConsoleModel.SLIM_DIGITAL,  # StrEnum: igual ao texto gravado no banco
    )
    refeitas = [replace(base, installment_total_cents=320000), replace(base, store_product_id="2")]

    diff = compare_offers(gravadas, refeitas)

    assert diff.added == ("kabum:2",)
    assert diff.removed == ("kabum:fantasma",)
    assert diff.changed == (FieldChange("kabum:1", "installment_total_cents", 330000, 320000),)
    assert compare_offers(gravadas[1:], [base]).empty


# --- Reprocessamento --------------------------------------------------------


def test_sem_mudanca_no_codigo_o_reprocessamento_da_igual(repo, tmp_path):
    assert coleta_passada(repo, tmp_path, kabum, americanas) == [RunStatus.OK, RunStatus.OK]

    resultados = reprocessar(repo, tmp_path)

    assert [(r.store, r.outcome) for r in resultados] == [
        ("kabum", Outcome.SAME),
        ("americanas", Outcome.SAME),
    ]
    kabum_refeito = resultados[0]
    assert len(kabum_refeito.offers) == kabum_refeito.stored_count > 0
    # A data das ofertas refeitas é a da coleta, e não a do reprocessamento.
    assert {oferta.collected_at for oferta in kabum_refeito.offers} == {COLETA}


def test_loja_desligada_tambem_e_reprocessada(repo, tmp_path):
    coleta_passada(repo, tmp_path, americanas)
    desligada = LOJAS | {"americanas": replace(LOJAS["americanas"], enabled=False)}

    [resultado] = reprocessar(repo, tmp_path, lojas=desligada)

    assert resultado.outcome == Outcome.SAME


def test_mostra_o_que_mudaria_sem_gravar(repo, engine, tmp_path):
    coleta_passada(repo, tmp_path, kabum)
    alterada, apagada, total = adulterar_historico(repo, engine, run_id=1)

    [resultado] = reprocessar(repo, tmp_path)

    assert resultado.outcome == Outcome.DIFFERENT
    assert resultado.diff.added == (apagada,)
    assert resultado.diff.removed == ("kabum:fantasma",)
    assert resultado.diff.changed == (FieldChange(alterada, "installment_total_cents", 1, total),)
    # Só comparou: o histórico continua adulterado.
    chaves = {linha["offer_key"] for linha in repo.offers_in_run(1)}
    assert "kabum:fantasma" in chaves and apagada not in chaves


def test_apply_grava_e_a_segunda_vez_da_igual(repo, engine, tmp_path):
    coleta_passada(repo, tmp_path, kabum)
    adulterar_historico(repo, engine, run_id=1)

    [gravado] = reprocessar(repo, tmp_path, apply=True)
    [de_novo] = reprocessar(repo, tmp_path)

    assert (gravado.outcome, de_novo.outcome) == (Outcome.DIFFERENT, Outcome.SAME)
    with engine.connect() as conn:
        status, total = conn.execute(
            select(runs.c.status, runs.c.offers_count).where(runs.c.id == 1)
        ).one()
    assert (status, total) == (RunStatus.OK, len(gravado.offers))


def test_coleta_que_falhou_por_bug_e_recuperada(repo, engine, tmp_path):
    assert coleta_passada(repo, tmp_path, KabumComBug) == [RunStatus.ERROR]

    [resultado] = reprocessar(repo, tmp_path, apply=True)

    assert resultado.outcome == Outcome.DIFFERENT
    assert resultado.recovered
    assert resultado.stored_count == 0 < len(resultado.offers)
    assert resultado.reason == "ParseError('bug no parser antigo')"
    with engine.connect() as conn:
        status, mensagem = conn.execute(
            select(runs.c.status, runs.c.error_message).where(runs.c.id == 1)
        ).one()
    assert status == RunStatus.OK
    assert mensagem == (
        "reprocessada em 2026-12-09 10:00 UTC; erro original: ParseError('bug no parser antigo')"
    )
    assert len(repo.offers_in_run(1)) == len(resultado.offers)


def test_pagina_que_o_coletor_de_hoje_nao_le_falha_e_nada_muda(repo, engine, tmp_path):
    pagina_quebrada = b"<html>sem os dados do Next.js</html>"
    assert coleta_passada(repo, tmp_path, kabum, pagina_kabum=pagina_quebrada) == [RunStatus.ERROR]

    [resultado] = reprocessar(repo, tmp_path, apply=True)

    assert resultado.outcome == Outcome.FAILED
    assert "ParseError" in resultado.reason
    with engine.connect() as conn:
        assert conn.execute(select(runs.c.status).where(runs.c.id == 1)).scalar() == "error"


def test_coleta_bloqueada_e_pulada(repo, tmp_path):
    assert coleta_passada(repo, tmp_path, kabum, status_kabum=403) == [RunStatus.BLOCKED]

    [resultado] = reprocessar(repo, tmp_path)

    assert (resultado.outcome, resultado.reason) == (Outcome.SKIPPED, "coleta com status 'blocked'")


def test_arquivo_bruto_que_falta_e_pulado(repo, tmp_path):
    coleta_passada(repo, tmp_path, kabum)
    for arquivo in tmp_path.rglob("*.gz"):
        arquivo.unlink()

    [resultado] = reprocessar(repo, tmp_path)

    assert resultado.outcome == Outcome.SKIPPED
    assert "arquivo bruto não encontrado" in resultado.reason


def test_coletor_que_pede_outro_endereco_e_pulado(repo, engine, tmp_path):
    coleta_passada(repo, tmp_path, kabum)
    with engine.begin() as conn:  # como se a página tivesse sido baixada de outro endereço
        conn.execute(update(raw_responses).values(url="https://www.kabum.com.br/antigo"))

    [resultado] = reprocessar(repo, tmp_path)

    assert resultado.outcome == Outcome.SKIPPED
    assert resultado.reason == f"nenhuma resposta guardada para {CATALOG_URL}"


def test_loja_fora_do_config_e_pulada(repo, tmp_path):
    coleta_passada(repo, tmp_path, kabum)
    [resultado] = reprocessar(repo, tmp_path, lojas={})
    assert (resultado.outcome, resultado.reason) == (
        Outcome.SKIPPED,
        "loja sem seção no config.toml",
    )


def test_filtra_por_execucao_e_loja(repo, tmp_path):
    coleta_passada(repo, tmp_path, kabum, americanas)  # execuções 1 e 2
    coleta_passada(repo, tmp_path, kabum)  # execução 3

    assert [r.run_id for r in reprocessar(repo, tmp_path, store="kabum")] == [1, 3]
    assert [r.run_id for r in reprocessar(repo, tmp_path, run_ids=[2])] == [2]


# --- Relatório e linha de comando -------------------------------------------


def test_relatorio_mostra_as_diferencas_com_precos_em_reais():
    resultado = RunResult(
        7,
        "kabum",
        Outcome.DIFFERENT,
        stored_count=2,
        diff=OfferDiff(
            added=("kabum:2",),
            removed=("kabum:3",),
            changed=(FieldChange("kabum:1", "installment_total_cents", 349990, 339990),),
        ),
    )
    assert format_result(resultado) == [
        "Execução 7 (kabum): diferente, 2 -> 0 ofertas",
        "  + kabum:2 (nova)",
        "  - kabum:3 (sumiu)",
        "  ~ kabum:1 installment_total_cents: R$ 3.499,90 -> R$ 3.399,90",
    ]


@pytest.fixture
def banco_em_arquivo(tmp_path, monkeypatch) -> tuple[Path, Path, Repository]:
    # O setup_logging mexe no logging global; nos testes, os logs ficam como estão.
    monkeypatch.setattr("monitor_ps5.reprocess.setup_logging", lambda level: None)
    banco, brutos = tmp_path / "monitor.db", tmp_path / "raw"
    brutos.mkdir()
    repositorio = Repository(make_engine(f"sqlite:///{banco.as_posix()}"))
    repositorio.create_schema()
    return banco, brutos, repositorio


def rodar(banco: Path, brutos: Path, *args: str) -> int:
    argumentos = ["--db", str(banco), "--raw-dir", str(brutos), *args]
    return main(argumentos, config_path=CONFIG_DO_PROJETO, env_path=None)


def test_linha_de_comando_compara_grava_e_confere(banco_em_arquivo, capsys):
    banco, brutos, repositorio = banco_em_arquivo
    coleta_passada(repositorio, brutos, kabum)
    repositorio.save_offers(1, [oferta_fantasma()])

    assert rodar(banco, brutos) == 1  # diferença não gravada
    saida = capsys.readouterr().out
    assert "Execução 1 (kabum): diferente" in saida
    assert "  - kabum:fantasma (sumiu)" in saida
    assert "Nada foi gravado: use --apply para gravar as diferenças." in saida

    assert rodar(banco, brutos, "--apply") == 0
    assert "Diferenças gravadas no banco: 1 execução." in capsys.readouterr().out

    assert rodar(banco, brutos) == 0
    assert "Resumo de 1 execução: igual 1, diferente 0, pulada 0, falhou 0" in (
        capsys.readouterr().out
    )


def test_linha_de_comando_sem_bruto_no_catalogo(banco_em_arquivo, capsys):
    banco, brutos, _ = banco_em_arquivo
    assert rodar(banco, brutos) == 0
    assert "Nenhuma execução com respostas brutas no catálogo." in capsys.readouterr().out


def test_linha_de_comando_com_banco_ou_pasta_que_nao_existem(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("monitor_ps5.reprocess.setup_logging", lambda level: None)
    assert rodar(tmp_path / "nao_existe.db", tmp_path) == 2
    assert "não existe" in capsys.readouterr().err
    assert not (tmp_path / "nao_existe.db").exists()  # e não cria o arquivo
    (tmp_path / "vazio.db").touch()
    assert rodar(tmp_path / "vazio.db", tmp_path / "sem_pasta") == 2
