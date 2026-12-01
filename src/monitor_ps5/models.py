"""Modelo único de oferta, usado por todos os coletores e pelo resto do pipeline."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class RunStatus(StrEnum):
    """Situação da coleta de uma loja numa execução do pipeline."""

    RUNNING = "running"  # começou e ainda não terminou (ou o processo caiu no meio)
    OK = "ok"
    BLOCKED = "blocked"  # a loja recusou o acesso (403) ou o robots.txt proibiu
    ERROR = "error"  # qualquer outra falha: rede, página em formato inesperado...


class ConsoleModel(StrEnum):
    """Modelos de PS5 acompanhados pelo monitor.

    O valor (ex.: "ps5_slim_digital") é o que vai para o banco de dados.
    """

    SLIM_DIGITAL = "ps5_slim_digital"
    SLIM_DISC = "ps5_slim_disc"
    ORIGINAL = "ps5_original"
    PRO = "ps5_pro"
    # Console PS5 novo cujo título não diz qual modelo é (ex.: "Console PlayStation 5").
    # Todos os modelos são válidos, então ele continua no pipeline em vez de ser descartado.
    UNIDENTIFIED = "ps5_unidentified"

    @property
    def label(self) -> str:
        """Nome para exibir no alerta do Telegram."""
        return _LABELS[self]


_LABELS = {
    ConsoleModel.SLIM_DIGITAL: "PS5 Slim Digital",
    ConsoleModel.SLIM_DISC: "PS5 Slim com leitor",
    ConsoleModel.ORIGINAL: "PS5 (modelo original)",
    ConsoleModel.PRO: "PS5 Pro",
    ConsoleModel.UNIDENTIFIED: "PS5 (modelo não informado)",
}


@dataclass(frozen=True)
class Offer:
    """Uma oferta de PS5 numa loja, no momento da coleta.

    Valores em dinheiro ficam em centavos inteiros (R$ 3.499,90 -> 349990),
    nunca em float, para não haver erro de arredondamento.
    """

    store: str  # identificador da loja, ex.: "mercado_livre"
    store_product_id: str  # id do produto na loja, ex.: "MLB4271839220"
    title: str
    url: str
    cash_price_cents: int  # preço à vista
    collected_at: datetime  # sempre com fuso horário (UTC)
    seller: str | None = None
    installments: int | None = None  # número de parcelas no cartão
    installment_value_cents: int | None = None  # valor de cada parcela
    installment_total_cents: int | None = None  # total parcelado: o critério do alerta
    interest_free: bool | None = None  # parcelamento sem juros?
    model: ConsoleModel | None = None  # preenchido na transformação, pelo classificador

    def __post_init__(self) -> None:
        # Falhar cedo: um dado errado barrado aqui não chega ao banco nem ao alerta.
        if self.collected_at.tzinfo is None:
            raise ValueError("collected_at precisa ter fuso horário (use UTC)")
        if self.cash_price_cents <= 0:
            raise ValueError(f"preço à vista inválido: {self.cash_price_cents}")

    @property
    def offer_key(self) -> str:
        """Chave que identifica a mesma oferta entre coletas, ex.: "mercado_livre:MLB123"."""
        return f"{self.store}:{self.store_product_id}"
