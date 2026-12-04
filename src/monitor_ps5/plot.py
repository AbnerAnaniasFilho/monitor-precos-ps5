"""Gráfico do histórico: o menor total parcelado de cada modelo ao longo do tempo.

Precisa das dependências opcionais do gráfico: pip install -e ".[plot]"

python -m monitor_ps5.plot                       # banco do config (data/monitor.db), por hora
python -m monitor_ps5.plot --daily               # um ponto por dia
python -m monitor_ps5.plot --db data\\actions.db  # outro banco (ex.: o baixado do GitHub Actions)
"""

import argparse
import sys
from pathlib import Path

from sqlalchemy.exc import OperationalError

try:
    import pandas as pd
    from matplotlib.dates import AutoDateLocator, ConciseDateFormatter
    from matplotlib.figure import Figure
    from matplotlib.ticker import FuncFormatter
except ImportError as exc:
    raise ImportError(
        'o gráfico precisa do pandas e do matplotlib: pip install -e ".[plot]"'
    ) from exc

from monitor_ps5.alerts.commands import current_limit
from monitor_ps5.config import DEFAULT_CONFIG_PATH, DEFAULT_ENV_PATH, ConfigError, load_config
from monitor_ps5.models import ConsoleModel
from monitor_ps5.storage.repository import Repository, make_engine
from monitor_ps5.transform.prices import cents_to_brl

LOCAL_TZ = "America/Sao_Paulo"
COLUMNS = ["collected_at", "store", "model", "installment_total_cents", "cash_price_cents"]
DEFAULT_OUTPUT = Path("historico_precos.png")  # o .gitignore ignora *.png

# Formatos das datas do eixo x no padrão brasileiro. O matplotlib escolhe a posição
# conforme o intervalo entre as marcas: [anos, meses, dias, horas, minutos, segundos].
_DATE_FORMATS = ["%Y", "%m/%Y", "%d/%m", "%H:%M", "%H:%M", "%H:%M:%S"]
# Marca que cai na virada (meia-noite, dia 1...) mostra a unidade de cima: o dia, o mês.
_ZERO_FORMATS = ["", "%Y", "%m/%Y", "%d/%m", "%H:%M", "%H:%M"]
# O que fica escrito no canto do eixo para completar as marcas (ex.: "03/12/2026").
_OFFSET_FORMATS = ["", "%Y", "%m/%Y", "%d/%m/%Y", "%d/%m/%Y", "%d/%m/%Y %H:%M"]


def load_history(repo: Repository) -> pd.DataFrame:
    """Lê o histórico de preços numa tabela do pandas, uma linha por oferta coletada."""
    history = pd.DataFrame(repo.price_history_rows(), columns=COLUMNS)
    # No banco as datas estão em UTC. Convertidas para o horário de Brasília, o "dia"
    # do gráfico vira o dia daqui (em UTC, a coleta das 22h já seria o dia seguinte).
    collected_at = pd.to_datetime(history["collected_at"], utc=True)
    return history.assign(collected_at=collected_at.dt.tz_convert(LOCAL_TZ))


def lowest_by_model(history: pd.DataFrame, freq: str = "h") -> pd.DataFrame:
    """Menor total parcelado de cada modelo em cada período, juntando todas as lojas.

    `freq` é o tamanho do período: "h" (hora) ou "D" (dia). Ofertas sem total
    parcelado ficam de fora. A tabela recebida não é alterada.

    Entrada (uma linha por oferta):

        collected_at      model          installment_total_cents
        03/12 10:17       ps5_slim_disc  519900
        03/12 10:18       ps5_slim_disc  499900
        03/12 10:18       ps5_pro        789900
        03/12 11:17       ps5_slim_disc  509900

    Saída (uma linha por período, uma coluna por modelo; vazio = modelo não visto):

                          ps5_pro   ps5_slim_disc
        03/12 10:00       789900    499900
        03/12 11:00       (vazio)   509900
    """
    history = history.dropna(subset=["installment_total_cents"])
    history = history.assign(period=history["collected_at"].dt.floor(freq))
    return history.pivot_table(
        index="period", columns="model", values="installment_total_cents", aggfunc="min"
    )


def plot_history(table: pd.DataFrame, limit_cents: int, output: Path) -> Figure:
    """Desenha uma linha por modelo e a linha tracejada do limite, e salva em PNG.

    `table` é a saída de lowest_by_model. Devolve a figura (os testes conferem a legenda).
    """
    # Figure direto, sem pyplot: não abre janela nem depende de interface gráfica.
    figure = Figure(figsize=(10, 5), dpi=120)
    axes = figure.subplots()
    # O matplotlib desenha a hora como ela está; tirando o fuso, fica a hora de Brasília.
    when = table.index.tz_localize(None)
    # Ordem fixa dos modelos, cada um com a sua cor ("C0", "C1"...): assim a cor de
    # um modelo não muda de um gráfico para o outro quando outro modelo some.
    for position, model in enumerate(ConsoleModel):
        if model.value in table.columns:
            axes.plot(
                when,
                table[model.value],
                marker="o",
                markersize=3,
                color=f"C{position}",
                label=model.label,
            )
    axes.axhline(
        limit_cents, color="gray", linestyle="--", label=f"Seu limite ({cents_to_brl(limit_cents)})"
    )
    # Os valores estão em centavos; o eixo mostra em reais ("R$ 4.739,00").
    axes.yaxis.set_major_formatter(FuncFormatter(lambda cents, _: cents_to_brl(round(cents))))
    if len(when) == 1:
        # Com um ponto só, o matplotlib abriria o eixo em anos; uma hora para cada lado basta.
        axes.set_xlim(when[0] - pd.Timedelta(hours=1), when[0] + pd.Timedelta(hours=1))
    # O "Concise" escolhe marcas e rótulos curtos conforme o período do gráfico:
    # horas num gráfico de um dia, dias num gráfico de um mês.
    locator = AutoDateLocator()
    axes.xaxis.set_major_locator(locator)
    axes.xaxis.set_major_formatter(
        ConciseDateFormatter(
            locator,
            formats=_DATE_FORMATS,
            zero_formats=_ZERO_FORMATS,
            offset_formats=_OFFSET_FORMATS,
        )
    )
    axes.set_title("Menor total parcelado no cartão, por modelo")
    axes.grid(alpha=0.3)
    # Legenda fora da área do gráfico, à direita, para não cobrir as linhas.
    axes.legend(loc="upper left", bbox_to_anchor=(1.01, 1))
    figure.savefig(output, bbox_inches="tight")  # "tight": inclui a legenda de fora na imagem
    return figure


def main(
    argv: list[str] | None = None,
    *,
    config_path: Path = DEFAULT_CONFIG_PATH,
    env_path: Path | None = DEFAULT_ENV_PATH,
) -> int:
    """Gera o gráfico e mostra um resumo. Código de saída: 0 ok, 1 sem dados, 2 erro."""
    args = _parse_args(argv)
    try:
        config = load_config(config_path, env_path)
    except ConfigError as exc:
        print(f"Erro: {exc}", file=sys.stderr)
        return 2
    if args.db is not None and not args.db.is_file():
        print(f"Erro: o banco {args.db} não existe", file=sys.stderr)
        return 2
    database_url = f"sqlite:///{args.db.as_posix()}" if args.db else config.database_url

    repo = Repository(make_engine(database_url))
    try:
        history = load_history(repo)
        limit_cents = current_limit(repo, config.price_limit_cents)
    except OperationalError:
        print("Erro: o banco não tem as tabelas do monitor (rode o monitor antes)", file=sys.stderr)
        return 2

    table = lowest_by_model(history, "D" if args.daily else "h")
    if table.empty:
        print("Ainda não há preços parcelados no histórico.", file=sys.stderr)
        return 1

    plot_history(table, limit_cents, args.output)
    print(f"Gráfico salvo em {args.output}")
    print(f"Período: {table.index[0]:%d/%m/%Y %H:%M} a {table.index[-1]:%d/%m/%Y %H:%M}")
    print(f"Limite em uso: {cents_to_brl(limit_cents)}")
    print("Menor total parcelado no período:")
    for model in ConsoleModel:
        if model.value in table.columns:
            lowest = int(table[model.value].min())  # min() ignora os períodos vazios
            print(f"  {model.label}: {cents_to_brl(lowest)}")
    return 0


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m monitor_ps5.plot",
        description="Gráfico do menor total parcelado de cada modelo de PS5 ao longo do tempo.",
    )
    parser.add_argument(
        "--db", type=Path, help="arquivo SQLite a usar (padrão: DATABASE_URL do .env/config)"
    )
    parser.add_argument("--daily", action="store_true", help="um ponto por dia, e não por hora")
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help=f"arquivo PNG (padrão: {DEFAULT_OUTPUT})",
    )
    return parser.parse_args(argv)


if __name__ == "__main__":
    sys.exit(main())
