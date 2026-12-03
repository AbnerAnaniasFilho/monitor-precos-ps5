# Monitor de preços do PS5

Projeto de portfólio para vaga de Engenheiro de Dados Júnior. Um mini pipeline de dados coleta de hora em hora os preços de consoles PS5 novos nas lojas online do Brasil, guarda o histórico em banco e manda alerta no Telegram quando o **total parcelado no cartão** fica igual ou abaixo de um limite.

## Como quero trabalhar

- Sou estudante de ADS e estou aprendendo engenharia de dados. Este projeto vai para o meu GitHub, e preciso conseguir explicar cada linha numa entrevista.
- Faça uma etapa do roteiro por vez. Antes de escrever código, explique em poucas linhas o que vai fazer e por quê. No fim de cada etapa, rode ruff e pytest, diga o que foi feito e o que vem a seguir.
- Quando aparecer um conceito novo para mim, explique com um exemplo curto antes de usar.
- De vez em quando, proponha que eu mesmo escreva uma função pequena e depois revise o meu código.
- Prefira código simples e legível a soluções espertas. Não adicione dependências fora da lista abaixo sem me perguntar.
- **Commits eu mesmo faço.** No fim de cada etapa, sugira a mensagem (Conventional Commits, em português) e os comandos. Só comece a etapa seguinte depois do commit.
- Nomes no código em inglês; comentários, docstrings, logs, README e commits em português.
- Responda em português.

## Ambiente

- Windows. Rodo os comandos no **Anaconda Prompt (cmd)**, não no PowerShell. Dê comandos no formato do cmd.
- Python 3.12 no ambiente conda `monitor-ps5`. Instalação do projeto: `pip install -e ".[dev]"`.
- Segredos só no `.env` (modelo em `.env.example`). Configurações em `config.toml`.

Dependências: `httpx`, `beautifulsoup4`, `lxml`, `SQLAlchemy`, `python-dotenv`, `protego` (robots.txt com curingas; o `urllib.robotparser` não entende `*`); dev: `pytest`, `ruff`; gráfico: `pandas`, `matplotlib`.

## Regras de negócio

- Modelos válidos: PS5 Slim Digital, PS5 Slim com leitor, PS5 original e PS5 Pro. Kits com jogo também valem.
- Excluir: usados, recondicionados, vitrine, acessórios avulsos (controle, leitor de disco, PlayStation Portal) e importados sem nota.
- Critério do alerta: **total parcelado no cartão ≤ limite** (ex.: 10x de R$ 350 = R$ 3.500 → válido). Preço baixo só no Pix não basta. O preço à vista também é guardado.
- Marketplaces: só loja oficial ou vendedor com boa reputação. Nas demais lojas, por padrão só a própria loja como vendedora.
- Não repetir alerta da mesma oferta. Alerta de novo só se: (a) o total cair abaixo do último valor alertado, ou (b) a oferta não estava elegível na **última coleta bem-sucedida** daquela loja (sumiu ou passou do limite, e voltou). Coleta bloqueada ou com erro não conta como "sumiu".
- O limite padrão fica em `config.toml`; o comando `/limite <valor>` no Telegram sobrepõe esse valor (guardado no banco), aceito só do `TELEGRAM_CHAT_ID` configurado. `/limite padrao` volta ao valor do arquivo.

## Decisões de arquitetura

- **Extração:** um coletor por loja com interface comum; cada coletor roda isolado (a falha de uma loja não derruba as outras). Cliente HTTP compartilhado com User-Agent realista, timeout, retry com backoff exponencial só para erros temporários (timeout, 429, 5xx) e respeito ao robots.txt. 403 = bloqueio, não repetir.
- **Parsing:** preferir dados estruturados da página (JSON-LD, `__NEXT_DATA__`) a seletores CSS.
- **Dinheiro em centavos inteiros** (nunca float). Datas em UTC no banco.
- **Classificador de títulos** (`transform/classifier.py`): rejeita por condição (usado, recondicionado, vitrine, importado), depois por tipo (o console precisa aparecer nas 3 primeiras palavras e antes de qualquer palavra de acessório), depois identifica o modelo. Slim = "slim", CFI-2xxx ou 1 TB; sem "digital" no título = com leitor. Original só pelo código CFI-1xxx: 825 GB é ambíguo, porque existe no original e no Slim digital de 2025. Console novo sem modelo identificável é **aceito** como `UNIDENTIFIED` (todos os modelos valem, descartar só perderia ofertas). O preço mínimo de sanidade do `config.toml` é a segunda linha de defesa contra acessórios e jogos.
- **KaBuM!**: lê o JSON `__NEXT_DATA__` da categoria `/gamer/playstation/consoles-playstation` (sem query string: o robots.txt proíbe buscas com `?` e ordenações). `price` = cartão, `priceWithDiscount` = Pix. Se `offer` (oferta relâmpago) estiver dentro de `startsAt`/`endsAt`, os preços dela valem. Preços Prime e cupons são ignorados. Total parcelado = preço no cartão, com tolerância de 1 centavo por parcela para o arredondamento da parcela exibida.
- **Carga:** SQLAlchemy Core (sem ORM), para trocar SQLite por Postgres só mudando a `DATABASE_URL`. Tabelas: `runs`, `price_history`, `alerts_sent`, `settings`. Todo acesso ao banco passa por `storage/repository.py`.
  - Datas: tipo `UtcDateTime` grava em UTC sem fuso (o SQLite não guarda fuso) e devolve com `tzinfo=UTC`.
  - SQLite: `PRAGMA foreign_keys = ON` em cada conexão (`make_engine`); sem isso as chaves estrangeiras não são conferidas.
  - `runs.status`: `running` → `ok` / `blocked` (403 ou robots.txt) / `error`. "Última coleta bem-sucedida" = maior `id` com `status = 'ok'` da loja.
  - `price_history` só recebe ofertas já classificadas (`model` obrigatório).
  - `settings` é chave-valor; upsert portátil (UPDATE, e INSERT se nenhuma linha mudou).
- **Alerta:** `alerts/rules.py` tem a regra como função pura (`should_alert`, argumentos só por nome). `alerts/telegram.py` envia por POST direto na API (sem biblioteca) com `parse_mode=HTML` e `html.escape` no título e na URL. O alerta só deve ser registrado em `alerts_sent` **depois** do envio dar certo, para ser tentado de novo na próxima execução se falhar.
- **Token do Telegram:** vai na URL da API. Erros do módulo nunca mostram a URL (`raise ... from None`), e `setup_logging` deixa os loggers `httpx` e `httpcore` em WARNING: no nível INFO eles registram a URL de cada requisição, com o token.
- `scripts/telegram_check.py`: mostra o `chat_id` (se `TELEGRAM_CHAT_ID` estiver vazio) ou manda um alerta de exemplo.
- **Configuração** (`config.py`): `load_config(path, env_path)` lê o `config.toml` (tomllib) e o `.env` (python-dotenv, que não sobrescreve variáveis já definidas, como as do GitHub Secrets). O caminho do `.env` é explícito: os testes passam `env_path=None` para nunca ler o `.env` real. Erro de configuração vira `ConfigError` com mensagem em português.
- **Logging** (`logging_setup.py`): uma linha JSON por evento, com os campos do `extra=`. O stdout é reconfigurado para UTF-8: no Windows, com a saída redirecionada, o Python usaria cp1252, que não tem emoji, e o texto do alerta derrubaria a linha de log.
- **Pipeline** (`pipeline.py`): para cada loja, `start_run` → coleta → `transform_offers` (classifica, descarta rejeitados, preço abaixo do mínimo de sanidade e repetidos) → `save_offers` → alertas → `finish_run`. 403/robots.txt = `blocked`; qualquer outra exceção = `error`, sem derrubar as outras lojas.
- **Dry-run:** coleta e grava o histórico normalmente, mas os alertas só aparecem no log (contam no campo `alerts`); não são enviados nem registrados em `alerts_sent`. Quem decide o dry-run é o pipeline, não o `TelegramBot`.
- **Comandos do Telegram** (`alerts/commands.py`): polling, não webhook (o monitor não fica ligado). No começo de cada execução, `getUpdates` com o `offset` guardado em `settings` (`telegram_update_offset`); os comandos vêm **antes** da coleta, então um limite novo já vale na mesma execução. A resposta só chega na execução seguinte ao envio do comando (até ~1 h).
  - O offset só avança **depois** da resposta: se o envio falhar, a mensagem é tratada de novo na próxima execução (pelo menos uma vez; o `/limite` é idempotente).
  - Só aceita mensagens do `TELEGRAM_CHAT_ID`; outros chats são ignorados sem resposta (log de aviso). Qualquer outra mensagem do chat recebe a ajuda.
  - `/limite <valor>` só no formato brasileiro (`3200`, `3.200,50`); `3200.50` é recusado por ser ambíguo. Mínimo = `min_sane_price` do `config.toml` (abaixo disso nada alertaria). O limite fica em `settings` (`price_limit_cents`) e `current_limit()` o prefere ao do `config.toml`.
  - Falha no Telegram ao tratar comandos nunca derruba a coleta: segue com o limite guardado.
  - O dry-run não lê comandos (não usa o Telegram), mas usa o limite guardado.
  - **Só um lugar pode tratar os comandos.** Cada banco tem o seu offset e o seu limite: se o monitor rodar sem `--dry-run` no PC e no GitHub Actions, quem rodar primeiro consome o `/limite` e o outro nunca o vê. Com o agendamento no ar, rodar localmente só com `--dry-run`.
- **CLI** (`python -m monitor_ps5`): `--dry-run`, `--store <loja>`, `--loop` (repete a cada `interval_minutes`), `-v` (DEBUG). Código de saída: 0 se pelo menos uma loja terminou `ok`, 1 se nenhuma terminou (o GitHub Actions marca falha e avisa por e-mail), 2 para erro de configuração.
- **Agendamento:** GitHub Actions com cron `17 * * * *` (de hora em hora, fora do minuto 0, que é o mais congestionado). O banco fica na branch `dados`, sempre com um único commit (amend + force-push), e também vai como artefato com retenção de 7 dias, como backup.
- **Mercado Livre:** o endpoint público `/sites/MLB/search` responde 403 (conferido em 30/11/2026). Usar os endpoints de catálogo (`/products/search`, `/products/{id}/items`) com token de aplicativo (client_credentials). A criação de app passa por análise do Mercado Livre: pedido enviado em 30/11/2026 (uso pessoal, só leitura), aguardando aprovação. Por isso a etapa 2 virou o KaBuM!.

## Estrutura do projeto (planejada)

```
monitor-precos-ps5/
├── pyproject.toml            # dependências + config do ruff e pytest
├── config.toml               # limite, lojas, intervalo, timeouts
├── .env.example
├── src/monitor_ps5/
│   ├── __main__.py           # python -m monitor_ps5 [--dry-run] [--store kabum] [--loop]
│   ├── config.py
│   ├── models.py             # dataclass Offer + enum ConsoleModel
│   ├── http_client.py
│   ├── logging_setup.py      # logs em JSON
│   ├── collectors/           # base.py + um arquivo por loja
│   ├── transform/            # prices.py, classifier.py
│   ├── storage/              # schema.py, repository.py
│   ├── alerts/               # rules.py, telegram.py, commands.py
│   └── pipeline.py
├── scripts/plot_history.py
├── tests/                    # pytest, sem acessar a rede (fixtures em tests/fixtures/<loja>/)
├── data/                     # monitor.db local
└── .github/workflows/        # ci.yml, collect.yml
```

## Roteiro

| Etapa | Entrega | Status |
|---|---|---|
| 0 | Esqueleto: pyproject, config, ambiente, git | feito |
| 1 | Modelo `Offer`, conversão de preço, classificador + testes | feito |
| 2 | Cliente HTTP (retry, robots.txt) + coletor KaBuM! + testes | feito |
| 3 | Banco: schema + repositório + testes | feito |
| 4 | Regra de alerta + Telegram + testes | feito |
| 5 | Pipeline ponta a ponta + logging + CLI | feito |
| 6 | Comando `/limite` no Telegram | feito |
| 7 | GitHub Actions: CI + coleta agendada + branch `dados` | |
| 8–10 | Coletores Magalu, Amazon e Mercado Livre (quando o app for aprovado) | |
| 11 | Script do gráfico do histórico | |
| 12 | README final com Mermaid e limitações | |
| depois | Casas Bahia, Americanas, Carrefour, Fast Shop | |
