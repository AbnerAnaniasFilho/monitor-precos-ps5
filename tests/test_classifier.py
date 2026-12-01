import pytest

from monitor_ps5.models import ConsoleModel
from monitor_ps5.transform.classifier import RejectionReason, classify, normalize


def test_normalize_remove_acentos_simbolos_e_maiusculas():
    assert normalize("PlayStation®5 Slim — Mídia Física") == "playstation 5 slim midia fisica"


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        # Slim digital
        ("Console PlayStation 5 Slim Digital 1TB Branco", ConsoleModel.SLIM_DIGITAL),
        ("Console Sony PlayStation®5 Slim Edição Digital", ConsoleModel.SLIM_DIGITAL),
        ("PS5™ Slim Digital", ConsoleModel.SLIM_DIGITAL),
        ("Videogame Playstation5 Slim Digital Bundle Fortnite", ConsoleModel.SLIM_DIGITAL),
        ("Console Sony PlayStation 5 Edição Digital Slim, SSD 825GB", ConsoleModel.SLIM_DIGITAL),
        # Slim com leitor: "leitor" aparece depois do PS5, então não é acessório
        ("PlayStation 5 Slim com Leitor de Disco 1TB", ConsoleModel.SLIM_DISC),
        ("Sony PlayStation 5 Slim CFI-2014 Standard", ConsoleModel.SLIM_DISC),
        # Sem "slim" no título, mas 1 TB só existe no Slim
        ("Console Sony PlayStation 5, Com Leitor de Discos, SSD 1TB", ConsoleModel.SLIM_DISC),
        # Pro
        ("Console PlayStation 5 Pro 2TB", ConsoleModel.PRO),
        ("Sony PS5 Pro CFI-7014", ConsoleModel.PRO),
        # Original: só dá para ter certeza pelo código CFI-1xxx
        ("Video Game Sony PlayStation 5 CFI-1214A", ConsoleModel.ORIGINAL),
        # Kits com jogo ou controle extra valem: o console vem primeiro no título
        ("Console PS5 Slim Mídia Física 1TB + 2 Jogos", ConsoleModel.SLIM_DISC),
        ("Kit Console PS5 Slim Digital + Controle DualSense Extra", ConsoleModel.SLIM_DIGITAL),
        # Console sem modelo no título: aceito, mas sem modelo definido
        ("Console PlayStation 5", ConsoleModel.UNIDENTIFIED),
        # 825 GB existe no original e no Slim digital de 2025: não dá para saber qual é
        ("Console PlayStation 5 825GB Edição Digital", ConsoleModel.UNIDENTIFIED),
    ],
)
def test_classify_aceita_consoles_novos(title, expected):
    result = classify(title)
    assert result.accepted
    assert result.model == expected


@pytest.mark.parametrize(
    ("title", "reason"),
    [
        ("Console PS5 Slim Digital Usado", RejectionReason.USED),
        ("PlayStation 5 Seminovo com Caixa", RejectionReason.USED),
        ("Console PS5 Recondicionado", RejectionReason.REFURBISHED),
        ("PS5 Slim Digital - Produto de Vitrine", RejectionReason.DISPLAY),
        ("Console PS5 Pro Caixa Aberta", RejectionReason.DISPLAY),
        ("PlayStation 5 Slim Versão Japonesa", RejectionReason.IMPORTED),
        ("Console PS5 Slim Importado Sem Nota", RejectionReason.IMPORTED),
        ("Controle Sem Fio DualSense PS5 Branco", RejectionReason.ACCESSORY),
        ("Leitor de Disco para Console PS5 Slim Digital", RejectionReason.ACCESSORY),
        ("PlayStation Portal Reprodutor Remoto para PS5", RejectionReason.ACCESSORY),
        ("Jogo Ghost of Yotei PS5 Mídia Física", RejectionReason.ACCESSORY),
        ("Suporte Vertical para PS5 Slim", RejectionReason.ACCESSORY),
        ("Capa Protetora Console PS5", RejectionReason.ACCESSORY),
        ("Headset Sem Fio Pulse 3D PS5", RejectionReason.ACCESSORY),
        # Jogo: o PS5 só aparece no fim do título (caso real do KaBuM!)
        ("Resident Evil Village Gold Edition Ps5", RejectionReason.ACCESSORY),
        ("Console Xbox Series X 1TB", RejectionReason.NOT_PS5),
        ("Console PlayStation 4 Slim 1TB", RejectionReason.NOT_PS5),
    ],
)
def test_classify_rejeita_com_motivo(title, reason):
    result = classify(title)
    assert not result.accepted
    assert result.rejection == reason
