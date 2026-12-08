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
- Python 3.12 no ambiente conda `monitor-ps5`. Instalação do projeto: `pip install -e ".[dev,plot]"` (o `plot` só é preciso para o gráfico).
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
- **KaBuM!**: lê o JSON `__NEXT_DATA__` da categoria `/gamer/playstation/consoles-playstation` (sem query string: o robots.txt proíbe buscas com `?` e ordenações). `price` = cartão, `priceWithDiscount` = Pix. Se `offer` (oferta relâmpago) estiver dentro de `startsAt`/`endsAt`, os preços dela valem. Preços Prime e cupons são ignorados. Total parcelado = preço no cartão, com tolerância de 1 centavo por parcela para o arredondamento da parcela exibida (`card_installment_total` em `transform/prices.py`, usada também pela Pichau, que arredonda a parcela para cima).
- **Americanas** (plataforma VTEX): API pública de catálogo `/api/catalog_system/pub/products/search` com `fq=C:/1979/2018/2023/` (categoria Playstation 5), páginas de 50 (`_from`/`_to`, máximo da API) até vir uma página incompleta, com trava de 5 páginas. O robots.txt permite `/api/`. A VTEX responde 206 em páginas parciais (o `HttpClient` aceita qualquer 2xx).
  - Marketplace: cada SKU (`items[]`) × vendedor (`sellers[]`) com `AvailableQuantity > 0` e `Price > 0` vira uma oferta; `store_product_id = "<itemId>-<sellerId>"`. Vendedores aceitos no `config.toml`: `AMERICANAS SA` e `Magazine Luiza` (decisão de 03/12/2026: a Magalu vende lá como lojista e é por aí que o preço dela entra).
  - `commertialOffer` (grafia da VTEX): `Price` = cartão; à vista = opção `Pix` de `Installments` (já com desconto), senão `Price`. Parcelamento: bandeira Visa, senão Mastercard (cartão da loja, "Cartão Cliente A", fica de fora); vale o **maior parcelamento sem juros** com mais de 1 parcela; se não houver, o maior com juros (total = `TotalValuePlusInterestRate`).
- **Pichau** (Next.js novo, atrás do Cloudflare): lê a categoria `/video-games/consoles`, que tem uma página só (`page_info.total_pages`; o robots.txt proíbe qualquer endereço com `?`, inclusive a paginação). Os dados vêm em pedaços `self.__next_f.push([1, "<texto em JSON>"])`: o coletor junta os pedaços (cada um passa por `json.loads`), acha `"products":{"items":` e lê o objeto com `json.JSONDecoder().raw_decode`. Formato interno do Next.js: é o mais sujeito a mudar.
  - Por produto: `stock_status` (`IN_STOCK`), `is_openbox` (descartado), `pichau_prices.avista` = Pix, `final_price` = cartão, `max_installments` × `min_installment_price` = parcelamento. A Pichau não é marketplace: vendedor fixo "Pichau", sem `allowed_sellers`.
  - Fixture (`tests/fixtures/pichau/consoles.html`): página real de 04/12/2026 reduzida aos scripts `self.__next_f`, sem alterar o conteúdo deles. Nela, os 8 PS5 estavam esgotados; os testes de preço trocam o estoque de um produto real.
  - **Desligada** (`enabled = false`, decisão de 04/12/2026): na primeira coleta no Actions (04/12/2026, 00:59 UTC), o Cloudflare respondeu 403 para os servidores do GitHub; de casa a página abre sem desafio. KaBuM! e Americanas não foram afetadas. Coletor e testes continuam no projeto; para testar em casa, ligar e rodar com `--dry-run` (o `--store` não roda loja desligada).
- **Lojas descartadas por bloqueio** (sondagem de 03/12/2026, uma requisição educada cada): Magalu e Casas Bahia respondem 403 do Akamai Bot Manager até no robots.txt; a API VTEX do Carrefour responde 403; Fast Shop deu 503. Coletar delas exigiria burlar proteção contra robôs, o que o projeto não faz.
- **Sondagem de 04/12/2026:** Submarino saiu do ar (o domínio não resolve); Shoptime redireciona para a Americanas (já coberta). Terabyte permite robôs, mas os 17 consoles estavam "Todos vendidos" e esgotado não mostra preço; a página da categoria não tem JSON com preços (a de produto tem JSON-LD: ver a sondagem de 08/12/2026). Buscapé e Zoom (mesma empresa) bloqueiam assistentes de IA no robots.txt (`ClaudeBot`, `Claude-User`, `Anthropic-AI`, com o comentário "Protecao do catalogo e dados de preco"); por isso o Claude não analisa as páginas deles, nem salvas.
- **Sondagem de 08/12/2026** (etapa 16, JSON-LD; uma requisição educada por endereço):
  - Terabyte: a página de produto (`/produto/<id>/...`) tem JSON-LD schema.org `Product` com `offers` (`price`, `availability`, `itemCondition`, `sku`, `gtin13`). Mas o `price` é o preço Pix (R$ 4.559,99 = 95% dos R$ 4.799,99 da página), sem parcelamento no JSON-LD nem no HTML; os PS5 estavam `OutOfStock` (o JSON-LD traz preço mesmo esgotado); e o site fica atrás do Cloudflare com desafio anti-robô (um `curl` no robots.txt levou 403 com `cf-mitigated: challenge`; o `HttpClient` passou de uma conexão residencial). É o cenário da Pichau: provável 403 no Actions.
  - Fast Shop: as páginas de produto vindas da busca deram 404, mas a API VTEX (`site.fastshop.com.br/api/catalog_system/pub/products/search`) responde, com parcelamento, como a da Americanas. Só que a loja não vende PS5: as buscas "playstation 5", "console playstation 5" e "ps5" trouxeram jogos, controles e volantes, quase todos de lojistas parceiros (o estoque da própria Fast Shop estava zerado).
  - Gazin: 403 até no robots.txt.
  - Conclusão: nenhuma loja em que um coletor de JSON-LD rodaria no Actions, e o alerta principal (total no cartão) não funcionaria só com o preço Pix. **Etapa 16 descartada.** Se a Fast Shop voltar a vender PS5, o caminho é generalizar o coletor da Americanas (mesma API), não o JSON-LD.
- **Amazon descartada** (decisão de 03/12/2026): a PA-API 5 foi desligada em maio de 2026; a substituta, Creators API, só dá acesso a conta de Associados com ~10 vendas qualificadas nos últimos 30 dias, contadas por país (amazon.com.br), e corta o acesso se as vendas pararem (requisito conferido em fontes de terceiros; a página oficial exige login). Ler o HTML vai contra os termos de uso da Amazon, que proíbem robôs, e o site mostra captcha para IPs de datacenter. Rever só se houver conta de afiliado com vendas.
- **Carga:** SQLAlchemy Core (sem ORM), para trocar SQLite por Postgres só mudando a `DATABASE_URL`. Tabelas: `runs`, `price_history`, `alerts_sent`, `restock_alerts_sent`, `settings`, `raw_responses`. Todo acesso ao banco passa por `storage/repository.py`.
  - Datas: tipo `UtcDateTime` grava em UTC sem fuso (o SQLite não guarda fuso) e devolve com `tzinfo=UTC`.
  - SQLite: `PRAGMA foreign_keys = ON` em cada conexão (`make_engine`); sem isso as chaves estrangeiras não são conferidas.
  - `runs.status`: `running` → `ok` / `blocked` (403 ou robots.txt) / `error`. "Última coleta bem-sucedida" = maior `id` com `status = 'ok'` da loja.
  - `price_history` só recebe ofertas já classificadas (`model` obrigatório).
  - `settings` é chave-valor; upsert portátil (UPDATE, e INSERT se nenhuma linha mudou).
- **Camada bruta** (`storage/raw.py`, etapa 14, decisão de 07/12/2026): guarda a resposta original de cada página das lojas, para reprocessar e para investigar coletas que falharam.
  - Fluxo: o `HttpClient` recebe um `RawArchive` e chama `record()` com a resposta **final** de cada página (depois das novas tentativas; inclusive 403 e o último 5xx quando as tentativas acabam). O `robots.txt` e o Telegram ficam de fora. No fim de cada loja, com ou sem falha, o pipeline chama `flush(store, run_id)` e `repo.save_raw_responses()`. A fila é esvaziada antes de gravar, para a resposta de uma loja nunca cair na seguinte. Falha ao guardar o bruto só vai para o log: nunca derruba a coleta. Os coletores não sabem que a camada existe.
  - Arquivos: `data/raw/<data UTC>/<loja>/<HHMMSS>_run<id>_<n>.<html|json>.gz`, com `gzip.compress(mtime=0)`, para o mesmo conteúdo gerar sempre o mesmo arquivo. A pasta é ignorada pelo git. No banco, a tabela `raw_responses` é o catálogo: `run_id`, loja, URL pedida, status, `content_type`, tamanho original, sha256 do conteúdo original e `path` relativo a `data/raw/`, sempre com `/`.
  - Fora do banco porque cada execução gera uns 150 KB comprimidos (medido em 08/12/2026: KaBuM! 52 KB, Americanas 2 páginas com 95 KB). Dentro do SQLite seriam ~100 MB por mês, enviados inteiros para a branch pública `dados` a cada hora, e o GitHub recusa arquivo acima de 100 MB.
  - No Actions: artefato `bruto-<número da execução>`, com retenção de 30 dias, `if: !cancelled()` (sobe até se a coleta falhar) e `if-no-files-found: ignore`. Os caminhos dentro do artefato são os da coluna `path`.
  - `config.toml`: `save_raw_responses = true` em `[collection]`. Se a chave faltar, fica desligado. Vale também em `--dry-run`.
  - `read_raw_file(base_dir, path)` devolve os bytes originais. `DEFAULT_RAW_DIR` (`data/raw`) fica em `raw.py` e é usado pelo `__main__` e pelo reprocessamento.
- **Reprocessamento** (`reprocess.py`, etapa 18, decisão de 08/12/2026): `python -m monitor_ps5.reprocess [--db arquivo] [--raw-dir pasta] [--run ID ...] [--store loja] [--apply] [-v]`. Roda os coletores e o `transform_offers` de hoje sobre o bruto guardado, sem acessar as lojas, e compara com `price_history`.
  - `ReplayClient` (em `raw.py`) faz o papel do `HttpClient`: `get_text(url)` devolve a resposta guardada daquela URL na execução. Levanta `ReplayError` se a URL não foi guardada, se o status não é 2xx, se o arquivo sumiu, está ilegível ou não confere com o sha256 do catálogo. O texto é montado com `httpx.Response(status, headers={"content-type": ...}, content=body).text`, igual à coleta original. Os coletores recebem um `PageFetcher` (`Protocol` em `collectors/base.py`, só com `get_text`), então aceitam os dois clientes sem mudança de lógica.
  - Lojas desligadas também são reprocessadas (`replace(store, enabled=True)`): não há acesso à loja. Vale o `config.toml` atual (vendedores aceitos, preço mínimo). `collected_at` das ofertas refeitas = maior `fetched_at` das respostas da execução.
  - Resultado por execução (`Outcome`): `igual`, `diferente` (ofertas novas, sumidas e campos de `COMPARED_FIELDS` alterados; `collected_at` fica fora), `pulada` (status diferente de `ok`/`error`, loja fora do config ou `ReplayError`) ou `falhou` (o coletor de hoje levanta exceção: é um achado).
  - Padrão: só compara. `--apply`: para cada `diferente`, `repo.replace_run_offers()` apaga e regrava as ofertas da execução numa transação e marca `ok`; uma coleta `error` recuperada fica com `error_message = "reprocessada em <data> UTC; erro original: ..."`. Nunca envia alerta nem mexe em `alerts_sent`/`restock_alerts_sent`.
  - Código de saída: 0 sem pendências; 1 com `diferente` não gravada ou `falhou`; 2 erro de uso (config, banco ou pasta inexistente, banco sem `raw_responses`).
  - Dados do Actions: banco com `git show origin/dados:monitor.db > data\actions.db` e artefato `bruto-<n>`. O "Extrair tudo" do Windows cria a pasta `data\raw\bruto-<n>`, então é preciso `--raw-dir data\raw\bruto-<n>`; sem isso, as execuções saem como `pulada` ("arquivo bruto não encontrado"). O `--apply` não volta para a branch `dados` (exigiria subir o banco entre duas coletas).
  - Primeira execução real (08/12/2026): as coletas 25 e 26 do Actions (artefato `bruto-13`) e os brutos locais deram `igual`; numa cópia adulterada do banco, o relatório mostrou as diferenças, o `--apply` corrigiu e a nova comparação deu `igual`.
- **Alerta:** `alerts/rules.py` tem a regra como função pura (`should_alert`, argumentos só por nome). `alerts/telegram.py` envia por POST direto na API (sem biblioteca) com `parse_mode=HTML` e `html.escape` no título e na URL. O alerta só deve ser registrado em `alerts_sent` **depois** do envio dar certo, para ser tentado de novo na próxima execução se falhar.
- **Volta ao estoque** (etapa 15, decisão de 08/12/2026): aviso com qualquer preço quando um **modelo** reaparece numa loja depois de faltar `restock_min_missed_runs` (padrão 2) coletas `ok` seguidas. Interruptor `restock_alerts` em `[alert]`; se a chave faltar, fica desligado.
  - Sinal: ausência. A página do KaBuM! traz a categoria inteira (`totalItemsCount` 25, `totalPagesCount` 1, página de 40) e só lista produtos disponíveis; Americanas (estoque 0) e Pichau (`OUT_OF_STOCK`) já são descartadas pelos coletores. Não há campo "esgotado" a guardar.
  - Escolha pelos dados: simulação nas 23 coletas reais (03 a 07/12): por oferta com 1 falta = 8 avisos em 4 dias (o KaBuM! tira e põe a mesma oferta a cada coleta, ex.: `kabum:1049973` `##.#.#.#....`); por oferta com 2 = 3; **por modelo com 2 = 2**; por modelo com 3 = 1. Essas coletas tinham ~8 h entre si: com a coleta de hora em hora (etapa 17), refazer a simulação depois de alguns dias e rever o mínimo.
  - `should_alert_restock(history, last_alert_run_id, min_missed_runs)`: percorre o histórico da coleta mais nova para a mais antiga, acha a falta mais recente com pelo menos `min_missed_runs` coletas e avisa se ela terminou depois do último aviso (`restock_alerts_sent`). Isso dá: nada na primeira coleta da loja (sem histórico), um aviso por volta e nova tentativa se o Telegram falhou. Efeito colateral: ao ligar num banco com histórico, uma volta recente ainda não avisada sai na primeira execução (no banco do Actions de 08/12/2026: "PS5 (modelo não informado)" no KaBuM!, ausente nas coletas 10 e 11).
  - O pipeline olha as últimas `RESTOCK_HISTORY_RUNS` = 100 coletas `ok` (`models_in_previous_runs`), usa a oferta mais barata do modelo (`cheapest_by_model`, pelo total no cartão ou, sem ele, à vista) e escolhe "voltou" ou "apareceu no estoque" com `model_seen_before`. É independente do alerta de preço: se os dois valerem, saem duas mensagens.
- **Token do Telegram:** vai na URL da API. Erros do módulo nunca mostram a URL (`raise ... from None`), e `setup_logging` deixa os loggers `httpx` e `httpcore` em WARNING: no nível INFO eles registram a URL de cada requisição, com o token.
- `scripts/telegram_check.py`: mostra o `chat_id` (se `TELEGRAM_CHAT_ID` estiver vazio) ou manda um alerta de exemplo.
- **Configuração** (`config.py`): `load_config(path, env_path)` lê o `config.toml` (tomllib) e o `.env` (python-dotenv, que não sobrescreve variáveis já definidas, como as do GitHub Secrets). O caminho do `.env` é explícito: os testes passam `env_path=None` para nunca ler o `.env` real. Erro de configuração vira `ConfigError` com mensagem em português.
- **Logging** (`logging_setup.py`): uma linha JSON por evento, com os campos do `extra=`. O stdout é reconfigurado para UTF-8: no Windows, com a saída redirecionada, o Python usaria cp1252, que não tem emoji, e o texto do alerta derrubaria a linha de log.
- **Pipeline** (`pipeline.py`): para cada loja, `start_run` → coleta → `transform_offers` (classifica, descarta rejeitados, preço abaixo do mínimo de sanidade e repetidos) → `save_offers` → alertas de preço → avisos de volta ao estoque → camada bruta (sempre, até com falha) → `finish_run`. O envio dos dois tipos de aviso passa por `Pipeline._deliver` (dry-run só no log; registro só depois do envio). 403/robots.txt = `blocked`; qualquer outra exceção = `error`, sem derrubar as outras lojas.
- **Dry-run:** coleta e grava o histórico normalmente, mas os alertas só aparecem no log (contam no campo `alerts`); não são enviados nem registrados em `alerts_sent`. Quem decide o dry-run é o pipeline, não o `TelegramBot`.
- **Comandos do Telegram** (`alerts/commands.py`): polling, não webhook (o monitor não fica ligado). No começo de cada execução, `getUpdates` com o `offset` guardado em `settings` (`telegram_update_offset`); os comandos vêm **antes** da coleta, então um limite novo já vale na mesma execução. A resposta só chega na execução seguinte ao envio do comando (até ~1 h).
  - O offset só avança **depois** da resposta: se o envio falhar, a mensagem é tratada de novo na próxima execução (pelo menos uma vez; o `/limite` é idempotente).
  - Só aceita mensagens do `TELEGRAM_CHAT_ID`; outros chats são ignorados sem resposta (log de aviso). Qualquer outra mensagem do chat recebe a ajuda.
  - `/limite <valor>` só no formato brasileiro (`3200`, `3.200,50`); `3200.50` é recusado por ser ambíguo. Mínimo = `min_sane_price` do `config.toml` (abaixo disso nada alertaria). O limite fica em `settings` (`price_limit_cents`) e `current_limit()` o prefere ao do `config.toml`.
  - Falha no Telegram ao tratar comandos nunca derruba a coleta: segue com o limite guardado.
  - O dry-run não lê comandos (não usa o Telegram), mas usa o limite guardado.
  - **Só um lugar pode tratar os comandos.** Cada banco tem o seu offset e o seu limite: se o monitor rodar sem `--dry-run` no PC e no GitHub Actions, quem rodar primeiro consome o `/limite` e o outro nunca o vê. Com o agendamento no ar, rodar localmente só com `--dry-run`.
- **CLI** (`python -m monitor_ps5`): `--dry-run`, `--store <loja>`, `--loop` (repete a cada `interval_minutes`), `-v` (DEBUG). Código de saída: 0 se pelo menos uma loja terminou `ok`, 1 se nenhuma terminou (o GitHub Actions marca falha e avisa por e-mail), 2 para erro de configuração.
- **Agendamento** (`.github/workflows/collect.yml`, etapa 17, decisão de 08/12/2026): quem dispara de hora em hora é o **cron-job.org** (gratuito, conta do usuário), com `POST https://api.github.com/repos/AbnerAnaniasFilho/monitor-precos-ps5/actions/workflows/collect.yml/dispatches`, corpo `{"ref":"main"}` e cabeçalhos `Authorization: Bearer <token>`, `Accept: application/vnd.github+json`, `X-GitHub-Api-Version: 2026-03-10` (conferida em 08/12/2026: responde 200; versão inexistente dá 400) e `Content-Type: application/json`. Sucesso = 200 com `workflow_run_id`, `run_url` e `html_url` (nessa versão da API; as antigas davam 204 sem corpo). Primeiro teste em 08/12/2026, 01:36 UTC: execução 47963983718, `verificar` pulado, `coleta` ok, e saiu o aviso de volta ao estoque previsto na etapa 15 (`ps5_unidentified` no KaBuM!, `kabum:989702`).
  - Token fine-grained do usuário: só este repositório, só `Actions: Read and write`, validade de até 1 ano, guardado só no cron-job.org (nunca no chat, no `.env` nem no repositório). Se vazar: dispara e cancela coletas e apaga execuções e artefatos; não mexe no código nem na branch `dados`. Token vencido → falha na chamada → e-mail do cron-job.org.
  - Reserva: o cron do GitHub continua. O job `verificar` (só no evento `schedule`) lê a hora do commit da branch `dados` com `gh api` (toda coleta grava lá, até com falha) e devolve `pular=true` se ela tiver menos de `LIMITE_MINUTOS` = 90. O job `coleta` tem `needs: verificar` e `if: !cancelled() && needs.verificar.outputs.pular != 'true'`: coleta também quando a verificação nem rodou (`workflow_dispatch`) ou falhou (se a API falhar, o passo só registra um aviso).
  - Workflow: cron `23 * * * *` (em UTC, fora do minuto 0, que é o mais congestionado) + `workflow_dispatch` (cron-job.org e botão "Run workflow"). `concurrency` com `cancel-in-progress: false` (duas coletas juntas apagariam uma à outra no push), `timeout-minutes: 15`, `permissions: contents: write`. Segredos `TELEGRAM_BOT_TOKEN` e `TELEGRAM_CHAT_ID` em GitHub Secrets; no Actions não existe `.env`.
  - O cron era `17 * * * *` e nunca disparou: em ~1 dia, só a execução manual (problema conhecido do GitHub, o agendamento às vezes não é registrado). Em 03/12/2026 o minuto foi trocado para 23, porque mudar a linha do `schedule` faz o GitHub registrar o agendamento de novo, e o workflow foi desligado e religado na aba Actions. Para conferir se o agendamento roda: execuções com evento `schedule` na aba Actions.
  - Mesmo registrado, o agendamento dispara pouco: de 04 a 07/12/2026 foram 10 execuções `schedule` em 3 dias (em vez de 72), com intervalos de 5,4 a 11,2 horas. Foi isso que levou ao cron-job.org.
  - O banco fica na branch `dados`, sempre com **um único commit sem pai**: `scripts/save_db.sh` monta o commit com o encanamento do git (`hash-object` → `mktree` → `commit-tree`) e faz `push --force`, sem trocar de branch. Commit novo a cada hora faria o repositório crescer sem parar, porque o git guarda cada versão inteira do arquivo; o histórico de preços já está dentro do banco.
  - `scripts/restore_db.sh` baixa o banco antes da coleta. Se a branch não existe (código 2 do `git ls-remote --exit-code`), começa com banco novo; qualquer outro erro **para** o job, porque seguir com banco vazio e salvá-lo apagaria o histórico.
  - Guardar o banco e o artefato rodam com `!cancelled() && steps.restore.outcome == 'success'`: salvam mesmo se a coleta falhar (a falha fica registrada em `runs`), mas nunca se o banco não foi baixado.
  - Backup: artefato `banco-<número da execução>` com retenção de 7 dias. Respostas brutas: artefato `bruto-<número da execução>` com 30 dias (ver camada bruta).
  - Os scripts foram testados contra um repositório de mentira (primeira execução, clone raso, banco binário, um único commit, erro de rede sem tocar no banco). `.gitattributes` força LF nos `.sh`.
- **CI** (`.github/workflows/ci.yml`): push na `main` e pull requests; instala `.[dev,plot]` e roda `ruff format --check`, `ruff check` e `pytest` no Ubuntu com Python 3.12, `permissions: contents: read`. O ruff fica preso em `>=0.17,<0.18` no `pyproject.toml`, porque versões novas podem mudar o estilo de formatação e quebrar o CI sem mudança no código.
- **Gráfico** (`plot.py`, `python -m monitor_ps5.plot [--db arquivo] [--daily] [--output arquivo.png]`): pandas e matplotlib são dependências opcionais (`.[plot]`), porque a coleta no Actions não precisa delas. Sem elas, o import falha com uma mensagem que mostra o comando de instalação, e o pytest pula os testes do gráfico (`importorskip`).
  - `load_history` lê `Repository.price_history_rows()` e converte as datas de UTC para `America/Sao_Paulo`: o "dia" do gráfico é o dia de Brasília.
  - `lowest_by_model` (exercício): descarta ofertas sem total parcelado, arredonda a hora para baixo (`dt.floor`) e faz `pivot_table` com o menor total de cada modelo por hora ou por dia, juntando as lojas.
  - Desenho com `Figure` direto, sem `pyplot` (não abre janela nem precisa de interface gráfica). Modelos na ordem do `ConsoleModel`, cada um com cor fixa; linha tracejada do limite em uso (o do Telegram, se houver); eixo y em reais; eixo x com `ConciseDateFormatter` em formato brasileiro; legenda fora da área do gráfico. Com uma coleta só, o eixo x mostra uma hora para cada lado (sem isso, abriria em anos).
  - Código de saída: 0 ok, 1 sem preço parcelado no histórico, 2 erro (configuração, banco sem as tabelas, `--db` que não existe — conferido antes, porque o SQLite criaria um banco vazio).
- **Mercado Livre (descartado, sondagem de 07/12/2026):** foi criado um app de uso pessoal com os fluxos Client Credentials, Authorization Code e Refresh Token. Todas as permissões estão em leitura, porque o formulário não aceita "Sem acesso". O token `client_credentials` funciona (HTTP 200, vale 6 horas) e o catálogo responde (`/products/search` com `domain_id=MLB-GAME_CONSOLES` e `/products/{id}`), mas sem preço: `buy_box_winner` vem `null`.
  - Anúncios e preços dão 403:
    - `/sites/MLB/search`: `forbidden`.
    - `/products/{id}/items`: `PA_UNAUTHORIZED_RESULT_FROM_POLICIES`.
    - `/items/{id}`: `access_denied`. Um ID inexistente dá 404, porque a API confere se o anúncio existe antes de checar a permissão.
    - `/items/{id}/prices` e `/items/{id}/sale_price`.
    - `/items?ids=`: `ResourceDeprecated`, "client no longer allowed to consume this resource".
  - Com token de usuário (Authorization Code) o resultado é o mesmo.
  - Conclusão: a API não libera mais dados de anúncios de outros vendedores. Não contornar.
  - A página pública do produto exigiria um coletor de JSON-LD (etapa 16, descartada em 08/12/2026), e só se o `robots.txt` permitir e não houver bloqueio anti-robô.
  - Os scripts de sondagem ficaram fora do repositório. Para quem fez o teste: revogar a autorização do app na conta e apagar os tokens do `.env`.

## Estrutura do projeto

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
│   ├── collectors/           # base.py, kabum.py, americanas.py, pichau.py (um arquivo por loja)
│   ├── transform/            # prices.py, classifier.py
│   ├── storage/              # schema.py, repository.py, raw.py (camada bruta)
│   ├── alerts/               # rules.py, telegram.py, commands.py
│   ├── pipeline.py
│   ├── plot.py               # python -m monitor_ps5.plot [--db arquivo] [--daily]
│   └── reprocess.py          # python -m monitor_ps5.reprocess [--run ID] [--apply]
├── scripts/                  # restore_db.sh e save_db.sh (Actions), telegram_check.py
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
| 7 | GitHub Actions: CI + coleta agendada + branch `dados` | feito |
| 8 | Coletor Americanas (no lugar da Magalu, que bloqueia robôs) | feito |
| 9 | Coletor Amazon | descartada (API só para afiliado com vendas; termos proíbem robôs) |
| 10 | Coletor Mercado Livre | descartada (a API não libera mais preço de anúncios de outros vendedores, 07/12/2026) |
| 11 | Gráfico do histórico (`python -m monitor_ps5.plot`) | feito |
| 12 | README final com Mermaid e limitações | feito |
| 13 | Coletor Pichau | feito (desligada: o Cloudflare bloqueia o Actions) |
| 14 | Camada bruta: guardar as respostas das lojas para reprocessar o histórico | feito |
| 15 | Alerta "voltou ao estoque" | feito |
| 16 | Coletor genérico de JSON-LD (plano B para lojas sem API nem JSON próprio) | descartada (nenhuma loja com JSON-LD e PS5 acessível pelo Actions; o da Terabyte só traz o preço Pix, 08/12/2026) |
| 17 | Disparo externo de hora em hora (cron-job.org), com o cron do GitHub de reserva | feito |
| 18 | Reprocessar o histórico a partir da camada bruta (`python -m monitor_ps5.reprocess`) | feito |
| depois | Refazer a simulação do aviso de volta ao estoque com alguns dias de coleta por hora | |
| depois | Fast Shop quando vender PS5 (mesma API VTEX da Americanas); Terabyte quando tiver PS5 em estoque e se o Cloudflare deixar (o JSON-LD só traz o preço Pix); Pichau, Casas Bahia e Carrefour só se pararem de bloquear | |
| depois | Gráfico no README (`docs/historico.png`, o `.gitignore` já libera) quando houver algumas semanas de histórico | |
