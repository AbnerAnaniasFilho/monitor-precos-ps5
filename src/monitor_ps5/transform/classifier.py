"""Classifica o título de um anúncio: qual modelo de PS5 é, ou por que foi rejeitado.

As regras são aplicadas em três passos, nesta ordem:
1. condição do produto: usado, recondicionado, vitrine, importado -> rejeita;
2. tipo de produto: acessório ou algo que não é PS5 -> rejeita;
3. modelo do console: Pro, Slim (digital ou com leitor), original ou não informado.
"""

import re
import unicodedata
from dataclasses import dataclass
from enum import StrEnum

from monitor_ps5.models import ConsoleModel


class RejectionReason(StrEnum):
    USED = "usado"
    REFURBISHED = "recondicionado"
    DISPLAY = "vitrine"
    IMPORTED = "importado"
    ACCESSORY = "acessorio"  # acessório, jogo ou outro produto que não é o console
    NOT_PS5 = "nao_e_ps5"


@dataclass(frozen=True)
class Classification:
    """Resultado da classificação: um modelo (aceito) ou um motivo de rejeição."""

    model: ConsoleModel | None = None
    rejection: RejectionReason | None = None

    @property
    def accepted(self) -> bool:
        return self.model is not None


# Passo 1: condição do produto. Os padrões são aplicados ao título normalizado
# (minúsculo e sem acento), por isso "recondicionado" e não "Recondicionado".
_CONDITION_RULES: list[tuple[RejectionReason, re.Pattern[str]]] = [
    (RejectionReason.USED, re.compile(r"\b(usad[oa]s?|seminov[oa]s?|defeito|retirada de pecas)\b")),
    (
        RejectionReason.REFURBISHED,
        re.compile(r"\b(recondicionad[oa]s?|reembalad[oa]s?|refurbished)\b"),
    ),
    (RejectionReason.DISPLAY, re.compile(r"\b(vitrine|mostruario|caixa aberta|open box)\b")),
    (
        RejectionReason.IMPORTED,
        re.compile(r"\b(importad[oa]|sem nota|sem nf|versao (americana|japonesa|europeia))\b"),
    ),
]

# Passo 2: o título precisa citar o PS5...
_MENTIONS_PS5 = re.compile(r"\b(playstation ?5|ps ?5)\b")
# ...e o produto principal é o que aparece primeiro no título:
# - o console precisa estar nas 3 primeiras palavras ("Resident Evil Village PS5" é jogo);
# - e antes de qualquer acessório: em "Controle DualSense para PS5" o controle vem
#   primeiro (acessório); em "Console PS5 Slim + Controle extra", o console (kit válido).
_CONSOLE_WORDS = re.compile(r"\b(console|video ?game|playstation ?5|ps ?5)\b")
_MAX_WORDS_BEFORE_CONSOLE = 2
_ACCESSORY_WORDS = re.compile(
    r"\b(controles?|dualsense|joystick|leitor|drive|base|suporte|dock|capa|case|skin"
    r"|adesivo|pelicula|tampa|cabo|carregador|fonte|headset|fone|pulse|jogos?|ssd|hd"
    r"|cooler|ventilador|volante|camera|vr ?2|portal|bolsa|mochila)\b"
)

# Passo 3: modelo. Os códigos CFI são o número de modelo da Sony
# (CFI-1xxx = original, CFI-2xxx = Slim, CFI-7xxx = Pro).
_PRO = re.compile(r"\bpro\b|\bcfi-?7\d{3}")
# 1 TB indica Slim: o original só teve 825 GB, e o Pro tem 2 TB.
_SLIM = re.compile(r"\bslim\b|\bcfi-?2\d{3}|\b1 ?tb\b")
_DIGITAL = re.compile(r"\b(digital|sem leitor)\b")
# Só pelo código: 825 GB não serve, porque existe no original e também no Slim
# digital lançado em 2025 (o próprio KaBuM! vende um "Edição Digital Slim, SSD 825GB").
_ORIGINAL = re.compile(r"\bcfi-?1\d{3}")


def normalize(title: str) -> str:
    """Deixa o título minúsculo, sem acentos e só com letras, números, "-" e "+".

    Exemplo: "PlayStation®5 Slim — Mídia Física" -> "playstation 5 slim midia fisica"
    """
    # NFD separa a letra do acento ("í" vira "i" + acento), e aí descartamos o acento.
    decomposed = unicodedata.normalize("NFD", title)
    without_accents = "".join(c for c in decomposed if not unicodedata.combining(c))
    only_words = re.sub(r"[^a-z0-9+\-]+", " ", without_accents.lower())
    return only_words.strip()


def classify(title: str) -> Classification:
    """Classifica o título de um anúncio."""
    text = normalize(title)

    for reason, pattern in _CONDITION_RULES:
        if pattern.search(text):
            return Classification(rejection=reason)

    if not _MENTIONS_PS5.search(text):
        return Classification(rejection=RejectionReason.NOT_PS5)
    console = _CONSOLE_WORDS.search(text)
    if console is None or len(text[: console.start()].split()) > _MAX_WORDS_BEFORE_CONSOLE:
        return Classification(rejection=RejectionReason.ACCESSORY)
    accessory = _ACCESSORY_WORDS.search(text)
    if accessory and accessory.start() < console.start():
        return Classification(rejection=RejectionReason.ACCESSORY)

    return Classification(model=_detect_model(text))


def _detect_model(text: str) -> ConsoleModel:
    if _PRO.search(text):
        return ConsoleModel.PRO
    if _SLIM.search(text):
        # O Slim digital sempre se anuncia como "digital"; sem isso, é o com leitor.
        return ConsoleModel.SLIM_DIGITAL if _DIGITAL.search(text) else ConsoleModel.SLIM_DISC
    if _ORIGINAL.search(text):
        return ConsoleModel.ORIGINAL
    return ConsoleModel.UNIDENTIFIED
