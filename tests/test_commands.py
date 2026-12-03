import pytest

from monitor_ps5.alerts.commands import (
    HELP_TEXT,
    TelegramCommands,
    current_limit,
    parse_limit_value,
    split_command,
)
from monitor_ps5.alerts.telegram import TelegramError
from monitor_ps5.storage.repository import Repository, make_engine

# --- Separar comando e argumento (exercício) --------------------------------


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("/limite 3.200,50", ("/limite", "3.200,50")),
        ("/limite", ("/limite", "")),
        ("/LIMITE 3500", ("/limite", "3500")),  # o comando volta em minúsculas
        ("  /limite   Padrão  ", ("/limite", "Padrão")),  # o argumento mantém as maiúsculas
        ("/limite R$ 3.500,00", ("/limite", "R$ 3.500,00")),  # espaço dentro do argumento fica
        ("/limite@MonitorPs5Bot 3500", ("/limite", "3500")),  # em grupos vem o nome do bot
        ("/Limite@MonitorPs5Bot", ("/limite", "")),
        ("", ("", "")),  # foto ou figurinha: mensagem sem texto
    ],
)
def test_split_command(texto, esperado):
    assert split_command(texto) == esperado


# --- Valor do limite --------------------------------------------------------


@pytest.mark.parametrize(
    ("texto", "centavos"),
    [
        ("3500", 350000),
        ("3.500", 350000),
        ("3.200,50", 320050),
        ("3200,5", 320050),
        ("R$ 3.500,00", 350000),
        ("  3500  ", 350000),
        ("12.345.678", 1234567800),
    ],
)
def test_valor_no_formato_brasileiro(texto, centavos):
    assert parse_limit_value(texto) == centavos


@pytest.mark.parametrize(
    "texto",
    [
        "3200.50",  # ambíguo: ponto é separador de milhar no Brasil
        "3,500",  # vírgula com 3 dígitos: estilo americano, também ambíguo
        "3.20",
        "35.00.0",
        "-3500",
        "3 500",
        "abc",
        "",
    ],
)
def test_valor_invalido_volta_none(texto):
    assert parse_limit_value(texto) is None


# --- Comando /limite --------------------------------------------------------

CHAT = 42
PADRAO = 350000
MINIMO = 150000


class TelegramFalso:
    """Faz o papel do Telegram: guarda as mensagens recebidas e, como a API de
    verdade, só devolve as que ainda não foram confirmadas pelo offset."""

    def __init__(self, *textos: str) -> None:
        self.updates: list[dict] = []
        self.enviadas: list[str] = []
        self.falhar_leitura = False
        self.falhar_envio = False
        for texto in textos:
            self.receber(texto)

    def receber(self, texto: str, chat_id: int = CHAT) -> None:
        update_id = 100 + len(self.updates)
        mensagem = {"chat": {"id": chat_id}, "text": texto}
        self.updates.append({"update_id": update_id, "message": mensagem})

    def get_updates(self, offset: int | None = None) -> list[dict]:
        if self.falhar_leitura:
            raise TelegramError("getUpdates: Bad Gateway")
        return [u for u in self.updates if offset is None or u["update_id"] >= offset]

    def send_message(self, text: str) -> None:
        if self.falhar_envio:
            raise TelegramError("sendMessage: Bad Gateway")
        self.enviadas.append(text)


@pytest.fixture
def repo() -> Repository:
    repositorio = Repository(make_engine("sqlite://"))
    repositorio.create_schema()
    return repositorio


def processar(telegram: TelegramFalso, repo: Repository) -> None:
    """Uma execução do monitor: trata as mensagens novas."""
    TelegramCommands(
        telegram,
        repo,
        chat_id=str(CHAT),
        default_limit_cents=PADRAO,
        min_limit_cents=MINIMO,
    ).process()


def limite(repo: Repository) -> int:
    return current_limit(repo, PADRAO)


def test_sem_comando_vale_o_limite_do_config(repo):
    assert limite(repo) == PADRAO


def test_limite_com_valor_troca_o_limite_e_confirma(repo):
    telegram = TelegramFalso("/limite 3.200,50")
    processar(telegram, repo)
    assert limite(repo) == 320050
    [resposta] = telegram.enviadas
    assert "R$ 3.200,50" in resposta


def test_limite_sem_valor_mostra_o_limite_em_uso(repo):
    telegram = TelegramFalso("/limite", "/limite 3000", "/limite")
    processar(telegram, repo)
    padrao, _, alterado = telegram.enviadas
    assert "R$ 3.500,00" in padrao
    assert "config.toml" in padrao
    assert "R$ 3.000,00" in alterado
    assert "/limite padrao" in alterado  # ensina a voltar ao padrão


@pytest.mark.parametrize("argumento", ["padrao", "padrão", "PADRÃO"])
def test_limite_padrao_volta_ao_valor_do_config(repo, argumento):
    processar(TelegramFalso("/limite 3000", f"/limite {argumento}"), repo)
    assert limite(repo) == PADRAO


def test_valor_invalido_nao_muda_o_limite_e_responde_com_a_ajuda(repo):
    telegram = TelegramFalso("/limite 3200.50")
    processar(telegram, repo)
    assert limite(repo) == PADRAO
    assert "3200.50" in telegram.enviadas[0]
    assert HELP_TEXT in telegram.enviadas[0]


def test_resposta_escapa_o_html_digitado(repo):
    telegram = TelegramFalso("/limite <b>")
    processar(telegram, repo)
    assert "&lt;b&gt;" in telegram.enviadas[0]


def test_limite_abaixo_do_preco_minimo_e_recusado(repo):
    telegram = TelegramFalso("/limite 35")  # erro de digitação de 3500
    processar(telegram, repo)
    assert limite(repo) == PADRAO
    assert "R$ 1.500,00" in telegram.enviadas[0]


def test_outras_mensagens_recebem_a_ajuda(repo):
    telegram = TelegramFalso("/start", "oi", "")
    processar(telegram, repo)
    assert telegram.enviadas == [HELP_TEXT] * 3


def test_mensagem_de_outro_chat_e_ignorada_sem_resposta(repo):
    telegram = TelegramFalso()
    telegram.receber("/limite 9000", chat_id=999)
    processar(telegram, repo)
    assert limite(repo) == PADRAO
    assert telegram.enviadas == []


def test_atualizacao_que_nao_e_mensagem_e_ignorada(repo):
    telegram = TelegramFalso()
    editada = {"chat": {"id": CHAT}, "text": "/limite 3000"}
    telegram.updates.append({"update_id": 100, "edited_message": editada})
    processar(telegram, repo)
    assert limite(repo) == PADRAO
    assert telegram.enviadas == []


def test_cada_mensagem_e_tratada_uma_vez_so(repo):
    telegram = TelegramFalso("/limite")
    processar(telegram, repo)
    processar(telegram, repo)  # execução seguinte: nada de novo
    assert len(telegram.enviadas) == 1

    telegram.receber("/limite 3000")
    processar(telegram, repo)
    assert len(telegram.enviadas) == 2
    assert limite(repo) == 300000


def test_falha_ao_responder_trata_a_mensagem_de_novo_na_execucao_seguinte(repo):
    telegram = TelegramFalso("/limite 3000")
    telegram.falhar_envio = True
    processar(telegram, repo)  # não levanta erro: a coleta precisa seguir
    assert telegram.enviadas == []

    telegram.falhar_envio = False
    processar(telegram, repo)
    assert len(telegram.enviadas) == 1
    assert limite(repo) == 300000


def test_telegram_fora_do_ar_nao_levanta_erro_e_mantem_o_limite(repo):
    telegram = TelegramFalso("/limite 3000")
    telegram.falhar_leitura = True
    processar(telegram, repo)
    assert limite(repo) == PADRAO
