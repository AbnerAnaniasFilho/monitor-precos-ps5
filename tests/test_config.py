import os
from pathlib import Path

import pytest

from monitor_ps5.config import ConfigError, StoreConfig, load_config

CONFIG_COMPLETA = """
[alert]
price_limit = 3500.00
restock_alerts = true
restock_min_missed_runs = 3

[collection]
interval_minutes = 60
timeout_seconds = 15
max_retries = 3
delay_between_requests_seconds = 2
min_sane_price = 1500.00
save_raw_responses = true

[stores.kabum]
enabled = true
allowed_sellers = ["KaBuM!", "Magalu"]

[stores.americanas]
enabled = false
"""


@pytest.fixture(autouse=True)
def ambiente_limpo(monkeypatch):
    """Os testes não podem depender das variáveis de ambiente de quem roda."""
    for nome in ("DATABASE_URL", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"):
        monkeypatch.delenv(nome, raising=False)


def escrever(tmp_path: Path, conteudo: str) -> Path:
    arquivo = tmp_path / "config.toml"
    arquivo.write_text(conteudo, encoding="utf-8")
    return arquivo


def test_le_o_config_toml_e_as_variaveis_de_ambiente(tmp_path, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:abc")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")
    config = load_config(escrever(tmp_path, CONFIG_COMPLETA), env_path=None)

    assert config.price_limit_cents == 350000  # reais no arquivo, centavos no código
    assert config.restock_alerts is True
    assert config.restock_min_missed_runs == 3
    assert config.min_sane_price_cents == 150000
    assert config.interval_minutes == 60
    assert config.save_raw_responses is True
    assert config.stores == {
        "kabum": StoreConfig(enabled=True, allowed_sellers=("KaBuM!", "Magalu")),
        "americanas": StoreConfig(enabled=False),
    }
    assert config.telegram_bot_token == "123:abc"
    assert config.telegram_chat_id == "42"


def test_aviso_de_estoque_desligado_e_com_minimo_2_se_as_chaves_faltarem(tmp_path):
    sem_chaves = CONFIG_COMPLETA.replace("restock_alerts = true\n", "").replace(
        "restock_min_missed_runs = 3\n", ""
    )
    config = load_config(escrever(tmp_path, sem_chaves), env_path=None)
    assert config.restock_alerts is False
    assert config.restock_min_missed_runs == 2


def test_minimo_de_coletas_sem_o_modelo_precisa_ser_pelo_menos_1(tmp_path):
    texto = CONFIG_COMPLETA.replace("restock_min_missed_runs = 3", "restock_min_missed_runs = 0")
    with pytest.raises(ConfigError, match="pelo menos 1"):
        load_config(escrever(tmp_path, texto), env_path=None)


def test_camada_bruta_fica_desligada_se_a_chave_faltar(tmp_path):
    sem_chave = CONFIG_COMPLETA.replace("save_raw_responses = true\n", "")
    config = load_config(escrever(tmp_path, sem_chave), env_path=None)
    assert config.save_raw_responses is False


def test_banco_padrao_e_sqlite_local(tmp_path):
    config = load_config(escrever(tmp_path, CONFIG_COMPLETA), env_path=None)
    assert config.database_url == "sqlite:///data/monitor.db"


def test_le_o_env_quando_informado(tmp_path):
    env = tmp_path / ".env"
    env.write_text("DATABASE_URL=sqlite:///outro.db\n", encoding="utf-8")
    try:
        config = load_config(escrever(tmp_path, CONFIG_COMPLETA), env_path=env)
    finally:
        os.environ.pop("DATABASE_URL", None)  # o load_dotenv grava no ambiente do processo
    assert config.database_url == "sqlite:///outro.db"


def test_arquivo_inexistente(tmp_path):
    with pytest.raises(ConfigError, match="não encontrado"):
        load_config(tmp_path / "nao_existe.toml", env_path=None)


def test_falta_uma_secao(tmp_path):
    with pytest.raises(ConfigError, match=r"\[collection\]"):
        load_config(escrever(tmp_path, "[alert]\nprice_limit = 3500\n"), env_path=None)


def test_falta_uma_chave(tmp_path):
    sem_limite = CONFIG_COMPLETA.replace("price_limit = 3500.00", "")
    with pytest.raises(ConfigError, match="price_limit"):
        load_config(escrever(tmp_path, sem_limite), env_path=None)


def test_valor_invalido(tmp_path):
    texto = CONFIG_COMPLETA.replace("price_limit = 3500.00", 'price_limit = "barato"')
    with pytest.raises(ConfigError, match="inválido"):
        load_config(escrever(tmp_path, texto), env_path=None)


def test_o_config_toml_do_projeto_e_valido():
    projeto = Path(__file__).parent.parent
    config = load_config(projeto / "config.toml", env_path=None)
    assert config.stores["kabum"].enabled
    assert config.save_raw_responses
    assert config.restock_alerts
    assert config.restock_min_missed_runs == 2
    assert config.stores["americanas"].allowed_sellers == ("AMERICANAS SA", "Magazine Luiza")
    assert "pichau" in config.stores  # desligada, mas com a seção pronta para religar
