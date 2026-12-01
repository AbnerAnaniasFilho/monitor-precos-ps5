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

Dependências: `httpx`, `beautifulsoup4`, `lxml`, `SQLAlchemy`, `python-dotenv`; dev: `pytest`, `ruff`; gráfico: `pandas`, `matplotlib`.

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
- **Classificador de títulos** (`transform/classifier.py`): rejeita por condição (usado, recondicionado, vitrine, importado), depois por tipo (é acessório quando uma palavra de acessório aparece antes de "console"/"PS5" no título), depois identifica o modelo. Slim sem "digital" no título = com leitor. Console novo sem modelo no título é **aceito** como `UNIDENTIFIED` (todos os modelos valem, descartar só perderia ofertas). O preço mínimo de sanidade do `config.toml` é a segunda linha de defesa contra acessórios.
- **Carga:** SQLAlchemy Core (sem ORM), para trocar SQLite por Postgres só mudando a `DATABASE_URL`. Tabelas: `runs`, `price_history`, `alerts_sent`, `settings`.
- **Agendamento:** GitHub Actions com cron `17 * * * *` (de hora em hora, fora do minuto 0, que é o mais congestionado). O banco fica na branch `dados`, sempre com um único commit (amend + force-push), e também vai como artefato com retenção de 7 dias, como backup.
- **Mercado Livre:** o endpoint público `/sites/MLB/search` responde 403 (conferido em 30/11/2026). Usar os endpoints de catálogo (`/products/search`, `/products/{id}/items`) com token de aplicativo (client_credentials).

## Estrutura do projeto (planejada)

```
monitor-precos-ps5/
├── pyproject.toml            # dependências + config do ruff e pytest
├── config.toml               # limite, lojas, termos de busca, intervalo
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
│   ├── alerts/               # rules.py, telegram.py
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
| 2 | Coletor Mercado Livre (API de catálogo) + testes | |
| 3 | Banco: schema + repositório + testes | |
| 4 | Regra de alerta + Telegram + testes | |
| 5 | Pipeline ponta a ponta + logging + CLI | |
| 6 | Comando `/limite` no Telegram | |
| 7 | GitHub Actions: CI + coleta agendada + branch `dados` | |
| 8–10 | Coletores KaBuM!, Magalu, Amazon | |
| 11 | Script do gráfico do histórico | |
| 12 | README final com Mermaid e limitações | |
| depois | Casas Bahia, Americanas, Carrefour, Fast Shop | |
