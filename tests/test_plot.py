"""Testes do gráfico. Pulados se o pandas e o matplotlib não estiverem instalados."""

from datetime import UTC, datetime
from pathlib import Path

import pytest

pd = pytest.importorskip("pandas")
pytest.importorskip("matplotlib")

from monitor_ps5.models import ConsoleModel, Offer  # noqa: E402
from monitor_ps5.plot import (  # noqa: E402
    COLUMNS,
    LOCAL_TZ,
    load_history,
    lowest_by_model,
    main,
    plot_history,
)
from monitor_ps5.storage.repository import Repository, make_engine  # noqa: E402

CONFIG_DO_PROJETO = Path(__file__).parent.parent / "config.toml"  # limite de R$ 3.500


def oferta_pro(total: int | None, coletada_em: datetime) -> Offer:
    return Offer(
        store="kabum",
        store_product_id="1",
        title="Console PlayStation 5 Pro",
        url="https://www.kabum.com.br/produto/1/ps5-pro",
        cash_price_cents=700000,
        collected_at=coletada_em,
        installment_total_cents=total,
        model=ConsoleModel.PRO,
    )


def banco(caminho: Path | None = None, *totais: int | None) -> Repository:
    """Banco com uma coleta por hora a partir das 13:17 UTC, uma oferta do PS5 Pro em cada.

    Sem caminho, o banco fica só na memória.
    """
    url = f"sqlite:///{caminho.as_posix()}" if caminho else "sqlite://"
    repo = Repository(make_engine(url))
    repo.create_schema()
    for hora, total in enumerate(totais):
        coletada_em = datetime(2026, 12, 3, 13 + hora, 17, tzinfo=UTC)
        run_id = repo.start_run("kabum", coletada_em)
        repo.save_offers(run_id, [oferta_pro(total, coletada_em)])
    return repo


def quando(texto: str) -> pd.Timestamp:
    """Data e hora no horário de Brasília: quando("2026-12-03 10:00")."""
    return pd.Timestamp(texto, tz=LOCAL_TZ)


def historico(*linhas: tuple[str, str, int | None]) -> pd.DataFrame:
    """Tabela no formato de load_history, a partir de (data e hora, modelo, total parcelado)."""
    return pd.DataFrame(
        {
            "collected_at": [quando(data) for data, _, _ in linhas],
            "store": "kabum",
            "model": [modelo for _, modelo, _ in linhas],
            "installment_total_cents": [total for _, _, total in linhas],
            "cash_price_cents": 300000,
        }
    )


# --- Ler o histórico do banco -----------------------------------------------


def test_load_history_traz_o_banco_com_as_datas_no_horario_de_brasilia():
    tabela = load_history(banco(None, 789900))

    assert list(tabela.columns) == COLUMNS
    assert tabela.loc[0, "collected_at"] == quando("2026-12-03 10:17")  # 13:17 UTC
    assert tabela.loc[0, "model"] == "ps5_pro"
    assert tabela.loc[0, "installment_total_cents"] == 789900


def test_load_history_de_banco_vazio_traz_tabela_vazia_com_as_colunas():
    tabela = load_history(banco())
    assert tabela.empty
    assert list(tabela.columns) == COLUMNS


# --- Menor total por modelo e período (exercício) ---------------------------


def test_menor_total_de_cada_modelo_em_cada_hora():
    tabela = lowest_by_model(
        historico(
            ("2026-12-03 10:17", "ps5_slim_disc", 519900),  # KaBuM!
            ("2026-12-03 10:18", "ps5_slim_disc", 499900),  # Americanas, mais barata
            ("2026-12-03 10:18", "ps5_pro", 789900),
            ("2026-12-03 11:17", "ps5_slim_disc", 509900),
        )
    )
    assert len(tabela) == 2  # uma linha por hora
    assert tabela.loc[quando("2026-12-03 10:00"), "ps5_slim_disc"] == 499900
    assert tabela.loc[quando("2026-12-03 10:00"), "ps5_pro"] == 789900
    assert tabela.loc[quando("2026-12-03 11:00"), "ps5_slim_disc"] == 509900


def test_modelo_que_nao_apareceu_na_hora_fica_vazio():
    tabela = lowest_by_model(
        historico(
            ("2026-12-03 10:17", "ps5_pro", 789900),
            ("2026-12-03 11:17", "ps5_slim_disc", 509900),
        )
    )
    assert pd.isna(tabela.loc[quando("2026-12-03 11:00"), "ps5_pro"])


def test_oferta_sem_total_parcelado_fica_de_fora():
    tabela = lowest_by_model(
        historico(
            ("2026-12-03 10:17", "ps5_pro", None),  # loja sem parcelamento
            ("2026-12-03 10:17", "ps5_slim_disc", 499900),
        )
    )
    assert list(tabela.columns) == ["ps5_slim_disc"]


def test_por_dia_usa_o_dia_de_brasilia():
    tabela = lowest_by_model(
        historico(
            ("2026-12-03 10:17", "ps5_slim_disc", 519900),
            ("2026-12-03 22:17", "ps5_slim_disc", 489900),  # em UTC já seria dia 04
            ("2026-12-04 09:17", "ps5_slim_disc", 509900),
        ),
        freq="D",
    )
    assert len(tabela) == 2
    assert tabela.loc[quando("2026-12-03"), "ps5_slim_disc"] == 489900
    assert tabela.loc[quando("2026-12-04"), "ps5_slim_disc"] == 509900


def test_nao_altera_a_tabela_recebida():
    entrada = historico(("2026-12-03 10:17", "ps5_pro", 789900))
    copia = entrada.copy()
    lowest_by_model(entrada)
    pd.testing.assert_frame_equal(entrada, copia)


# --- Desenho ----------------------------------------------------------------


def test_desenha_os_modelos_em_ordem_fixa_e_a_linha_do_limite(tmp_path):
    horas = pd.DatetimeIndex([quando("2026-12-03 10:00"), quando("2026-12-03 11:00")])
    tabela = pd.DataFrame(
        {"ps5_pro": [789900, None], "ps5_slim_disc": [499900, 509900]}, index=horas
    )
    arquivo = tmp_path / "historico.png"

    figura = plot_history(tabela, limit_cents=350000, output=arquivo)

    assert arquivo.read_bytes().startswith(b"\x89PNG")  # assinatura de todo arquivo PNG
    legenda = [texto.get_text() for texto in figura.axes[0].get_legend().get_texts()]
    # Slim com leitor vem antes do Pro, mesmo estando depois na tabela: a ordem é a do ConsoleModel.
    assert legenda == ["PS5 Slim com leitor", "PS5 Pro", "Seu limite (R$ 3.500,00)"]


def test_com_uma_coleta_so_o_eixo_mostra_duas_horas_e_nao_anos(tmp_path):
    tabela = pd.DataFrame(
        {"ps5_pro": [789900]}, index=pd.DatetimeIndex([quando("2026-12-03 10:00")])
    )
    figura = plot_history(tabela, limit_cents=350000, output=tmp_path / "g.png")
    inicio, fim = figura.axes[0].get_xlim()  # o matplotlib conta as datas em dias
    assert fim - inicio == pytest.approx(2 / 24)


# --- Linha de comando -------------------------------------------------------


def rodar(*args: str) -> int:
    return main(list(args), config_path=CONFIG_DO_PROJETO, env_path=None)


def test_gera_o_png_e_mostra_o_resumo(tmp_path, capsys):
    arquivo_do_banco = tmp_path / "monitor.db"
    banco(arquivo_do_banco, 789900, 769900, None)
    grafico = tmp_path / "grafico.png"

    assert rodar("--db", str(arquivo_do_banco), "--output", str(grafico)) == 0

    assert grafico.read_bytes().startswith(b"\x89PNG")
    saida = capsys.readouterr().out
    assert "Período: 03/12/2026 10:00 a 03/12/2026 11:00" in saida  # a hora sem total fica de fora
    assert "Limite em uso: R$ 3.500,00" in saida
    assert "PS5 Pro: R$ 7.699,00" in saida


def test_usa_o_limite_definido_pelo_telegram(tmp_path, capsys):
    arquivo_do_banco = tmp_path / "monitor.db"
    repo = banco(arquivo_do_banco, 789900)
    repo.set_setting("price_limit_cents", "400000", datetime(2026, 12, 3, tzinfo=UTC))

    assert rodar("--db", str(arquivo_do_banco), "--output", str(tmp_path / "g.png")) == 0
    assert "Limite em uso: R$ 4.000,00" in capsys.readouterr().out


def test_por_dia_junta_as_horas(tmp_path, capsys):
    arquivo_do_banco = tmp_path / "monitor.db"
    banco(arquivo_do_banco, 789900, 769900)
    argumentos = ("--db", str(arquivo_do_banco), "--daily", "--output", str(tmp_path / "g.png"))

    assert rodar(*argumentos) == 0
    assert "Período: 03/12/2026 00:00 a 03/12/2026 00:00" in capsys.readouterr().out


def test_banco_sem_historico_devolve_1(tmp_path):
    arquivo_do_banco = tmp_path / "monitor.db"
    banco(arquivo_do_banco)
    assert rodar("--db", str(arquivo_do_banco), "--output", str(tmp_path / "g.png")) == 1
    assert not (tmp_path / "g.png").exists()


def test_banco_que_nao_existe_devolve_2_sem_criar_arquivo(tmp_path):
    arquivo_do_banco = tmp_path / "nao_existe.db"
    assert rodar("--db", str(arquivo_do_banco)) == 2
    assert not arquivo_do_banco.exists()  # o SQLite criaria um banco vazio se tentasse abrir
