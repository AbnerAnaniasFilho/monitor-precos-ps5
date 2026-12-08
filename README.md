# Monitor de preços do PS5

[![CI](https://github.com/AbnerAnaniasFilho/monitor-precos-ps5/actions/workflows/ci.yml/badge.svg)](https://github.com/AbnerAnaniasFilho/monitor-precos-ps5/actions/workflows/ci.yml)

Pipeline de dados que acompanha, de hora em hora, o preço do PlayStation 5 novo em lojas online do Brasil, guarda o histórico num banco de dados e avisa no Telegram quando o **total parcelado no cartão** fica igual ou abaixo de um limite definido por mim.

É um projeto de portfólio para estudar engenharia de dados de ponta a ponta: extração de sites e APIs, limpeza e classificação dos dados, modelagem e carga em banco, agendamento, testes automatizados e CI.

## O que ele faz

- Coleta os consoles do **KaBuM!** e da **Americanas** (incluindo a Magazine Luiza, que vende lá como lojista). O coletor da **Pichau** está pronto, mas desligado: o Cloudflare da loja bloqueia os servidores do GitHub Actions.
- Separa console de acessório, descarta usados, recondicionados, vitrine e importados, e identifica o modelo: Slim Digital, Slim com leitor, original ou Pro.
- Guarda cada oferta de cada coleta: preço à vista (Pix), parcelamento e total no cartão.
- Avisa no Telegram quando o total parcelado fica dentro do limite, sem repetir o mesmo alerta.
- Avisa também quando um modelo volta ao estoque numa loja, com qualquer preço.
- Aceita o comando `/limite 3.200` no Telegram, para trocar o limite sem mexer no código.
- Gera um gráfico do menor preço de cada modelo ao longo do tempo.
- Roda sozinho no GitHub Actions, sem servidor e sem custo.

Exemplo de alerta (valores ilustrativos):

```text
🎮 PS5 Slim Digital dentro do seu limite!

💳 R$ 3.499,90 no cartão (10x de R$ 349,99 sem juros)
💰 R$ 3.149,91 à vista
🏪 KaBuM!
🎯 Seu limite: R$ 3.500,00

Console Sony PlayStation 5 Edição Digital Slim   (link para a página da loja)
```

O aviso de estoque tem o mesmo corpo, com a oferta mais barata do modelo na loja, e começa com "📦 PS5 Pro voltou ao estoque!".

### Por que o total parcelado?

Muitas lojas anunciam um preço baixo que só vale no Pix. Para quem compra parcelado, o número que importa é quanto vai pagar no fim: 10x de R$ 350 são R$ 3.500. Por isso o alerta olha o total no cartão. O preço à vista também fica guardado no histórico.

## Arquitetura

```mermaid
flowchart TD
    cron["cron-job.org dispara<br/>o GitHub Actions<br/>de hora em hora"] --> restore["Baixa o banco SQLite<br/>da branch dados"]
    restore --> commands["Lê os comandos do Telegram<br/>(/limite)"]
    commands --> extract

    subgraph store["Para cada loja"]
        extract["Extração<br/>KaBuM!: JSON da página<br/>Americanas: API pública da VTEX"]
        transform["Transformação<br/>classifica o modelo e descarta usados,<br/>acessórios e outros vendedores"]
        load["Carga<br/>tabelas runs e price_history"]
        rule{"Total no cartão ≤ limite<br/>ou modelo voltou ao estoque?<br/>(e aviso novo)"}
        raw["Camada bruta<br/>resposta original em .gz<br/>e catálogo em raw_responses"]
        extract --> transform --> load --> rule
        extract -. "mesmo se falhar" .-> raw
    end

    rule -- sim --> telegram["Aviso no Telegram e registro<br/>em alerts_sent ou<br/>restock_alerts_sent"]
    rule -- não --> save
    telegram --> save["Guarda o banco na branch dados;<br/>backup do banco e respostas brutas<br/>como artefatos"]
```

- **Extração** ([`collectors/`](src/monitor_ps5/collectors)): um coletor por loja, todos com a mesma interface. O KaBuM! entrega os produtos num JSON dentro da própria página (`__NEXT_DATA__`), mais estável que ler o HTML com seletores CSS. A Pichau (coletor desligado, veja as limitações) usa a versão nova do Next.js, em que esse JSON vem dividido em pedaços de texto (`self.__next_f.push`) que o coletor junta antes de ler. A Americanas tem uma API pública de catálogo (plataforma VTEX). O cliente HTTP ([`http_client.py`](src/monitor_ps5/http_client.py)) respeita o `robots.txt`, espera entre as requisições e só tenta de novo em erros temporários (timeout, 429, 5xx), com espera crescente.
- **Transformação** ([`transform/`](src/monitor_ps5/transform)): converte os preços para centavos e classifica cada título em um modelo de console ou em descarte ([`classifier.py`](src/monitor_ps5/transform/classifier.py)).
- **Carga** ([`storage/`](src/monitor_ps5/storage)): SQLAlchemy Core. Todo acesso ao banco passa por [`repository.py`](src/monitor_ps5/storage/repository.py); o resto do código não escreve SQL.
- **Camada bruta** ([`raw.py`](src/monitor_ps5/storage/raw.py)): o cliente HTTP entrega cada página baixada (inclusive um 403) a um gravador, e no fim de cada loja o pipeline grava as respostas em arquivos `.gz` em `data/raw/<data>/<loja>/`, mesmo que a coleta tenha falhado. Serve para reprocessar o histórico se um parser tiver bug e para investigar a página que quebrou um coletor. Os coletores nem sabem que ela existe. O [`reprocess.py`](src/monitor_ps5/reprocess.py) faz o caminho de volta: um cliente que repete as respostas guardadas toma o lugar do cliente HTTP, e os coletores rodam como numa coleta normal.
- **Alerta** ([`alerts/`](src/monitor_ps5/alerts)): as duas regras, de preço e de volta ao estoque, são funções puras ([`rules.py`](src/monitor_ps5/alerts/rules.py)), testadas com tabelas de cenários. O envio usa a API HTTP do Telegram diretamente, sem biblioteca.
- **Orquestração** ([`pipeline.py`](src/monitor_ps5/pipeline.py)): roda uma loja de cada vez, isoladas (a falha de uma não derruba as outras), registra cada execução em `runs` com status `ok`, `blocked` ou `error` e escreve os logs em JSON.

### Modelo de dados

```mermaid
erDiagram
    runs ||--o{ price_history : "coleta"
    runs ||--o{ alerts_sent : "dispara"
    runs ||--o{ restock_alerts_sent : "avisa"
    runs ||--o{ raw_responses : "guarda"
    runs {
        int id PK
        string store
        datetime started_at
        datetime finished_at
        string status "running, ok, blocked ou error"
        int offers_count
        text error_message
    }
    price_history {
        int id PK
        int run_id FK
        string offer_key "loja:id do produto"
        string seller
        string model
        int cash_price_cents
        int installments
        int installment_total_cents
        datetime collected_at
    }
    alerts_sent {
        int id PK
        int run_id FK
        string offer_key
        int installment_total_cents
        int price_limit_cents
        datetime sent_at
    }
    settings {
        string key PK
        text value
        datetime updated_at
    }
    restock_alerts_sent {
        int id PK
        int run_id FK
        string store
        string model
        string offer_key "a oferta mostrada"
        datetime sent_at
    }
    raw_responses {
        int id PK
        int run_id FK
        string store
        text url
        int status_code
        int size_bytes "sem compressão"
        string sha256
        text path "arquivo dentro de data/raw/"
        datetime fetched_at
    }
```

- `runs`: uma linha por loja em cada execução. Mostra a saúde do pipeline (quais lojas deram certo, quais bloquearam) e diz qual foi a última coleta bem-sucedida.
- `price_history`: o histórico, uma linha por oferta em cada coleta (a tabela tem também título, link e valor da parcela).
- `alerts_sent`: os alertas enviados, para não repetir.
- `settings`: chave e valor, como o limite definido pelo `/limite`.
- `restock_alerts_sent`: os avisos de volta ao estoque enviados, por modelo em cada loja.
- `raw_responses`: o catálogo da camada bruta. O conteúdo fica no arquivo; a tabela diz de qual execução e URL ele veio, com que status e o sha256 para conferir que o arquivo volta idêntico.

## Decisões técnicas

- **Dinheiro em centavos inteiros.** `float` não representa valores como 0,1 com exatidão; em centavos, `349990` é sempre R$ 3.499,90.
- **Datas em UTC no banco**, convertidas para o horário de Brasília só na hora de mostrar. O gráfico agrupa pelo dia daqui: em UTC, a coleta das 22h já seria o dia seguinte.
- **SQLAlchemy Core**, sem ORM: as consultas continuam visíveis no código, e o mesmo código gera o SQL do SQLite e do Postgres.
- **Banco numa branch do próprio repositório.** O GitHub Actions não guarda arquivos entre uma execução e outra. A branch `dados` tem sempre um único commit, montado com `git commit-tree` e enviado com `push --force` ([`save_db.sh`](scripts/save_db.sh)), para o repositório não crescer a cada hora; o histórico já fica dentro do banco. Um artefato com retenção de 7 dias serve de backup.
- **Relógio externo, com o do GitHub de reserva.** O agendamento do GitHub Actions disparou só 10 vezes em 3 dias, com 5 a 11 horas entre uma coleta e outra. Agora quem dispara é o [cron-job.org](https://cron-job.org), um serviço gratuito que chama a API do GitHub de hora em hora, com um token que só pode mexer no Actions deste repositório. O cron do GitHub continua no workflow como reserva: um job de verificação olha a hora do último commit da branch `dados` e só deixa coletar se a última coleta tiver mais de 90 minutos. Se o serviço externo parar, a coleta continua (no ritmo irregular), e as duas agendas nunca coletam em dobro.
- **Camada bruta fora do banco.** Cada execução gera uns 150 KB de respostas comprimidas: dentro do SQLite, o banco passaria de 100 MB por mês e iria inteiro para a branch `dados` a cada hora. Por isso os arquivos ficam em disco (no Actions, num artefato de 30 dias) e o banco guarda só o catálogo, o mesmo desenho de um data lake: armazenamento barato para os arquivos e uma tabela de metadados apontando para eles.
- **Reprocessar sem mexer nos coletores.** Um coletor só precisa de algo com `get_text(url)`: na coleta, o cliente HTTP; no reprocessamento, um cliente que devolve as respostas guardadas, depois de conferir cada arquivo com o sha256 do catálogo. O comando só compara, a menos que receba `--apply`; aí cada execução é trocada numa transação, e rodar de novo dá "igual".
- **Alerta sem repetição.** A mesma oferta só gera alerta de novo se o total cair abaixo do último valor avisado, ou se ela tinha saído e voltou (comparando com a última coleta que deu certo; coleta bloqueada não conta como "sumiu"). O alerta só é registrado depois que o Telegram confirma o envio: se falhar, é tentado de novo na hora seguinte.
- **Volta ao estoque decidida com dados.** As lojas não dizem "esgotado": o KaBuM! simplesmente tira o produto da lista (a página traz a categoria inteira), e os coletores descartam itens sem estoque. Então "voltou" é o modelo reaparecer depois de faltar. Antes de escolher a regra, simulei as candidatas sobre as 23 coletas reais dos primeiros dias: contar por oferta, com uma coleta de falta, daria 8 avisos em 4 dias, porque o KaBuM! tira e põe a mesma oferta a cada coleta; contar por modelo em cada loja, com 2 coletas seguidas de falta, deu 2. A regra procura a falta mais recente e só avisa se ela terminou depois do último aviso, o que também garante a nova tentativa se o Telegram falhar.
- **Comandos do Telegram por polling**, porque o monitor não fica ligado para receber webhooks. O ponto de leitura das mensagens só avança depois da resposta: se algo falhar no meio, o comando é tratado de novo, e repetir um `/limite` não causa problema.
- **Coleta respeitosa.** O monitor respeita o `robots.txt`, espera entre as requisições e não tenta burlar proteção contra robôs. Loja que bloqueia fica de fora (veja as [limitações](#limitações-conhecidas)).
- **Testes sem rede.** Os coletores são testados com páginas e respostas reais salvas em [`tests/fixtures/`](tests/fixtures), e o HTTP é simulado com `httpx.MockTransport`.
- **Logs em JSON**, uma linha por evento, fáceis de filtrar nos logs do Actions.

## Regras de negócio

- Modelos acompanhados: PS5 Slim Digital, Slim com leitor, original e Pro, incluindo kits com jogo. Console novo cujo título não diz o modelo entra como "modelo não informado".
- Ficam de fora: usados, recondicionados, vitrine, acessórios (controle, leitor de disco, PlayStation Portal) e importados. Ofertas abaixo de R$ 1.500 são descartadas como provável acessório.
- Nos marketplaces só valem a própria loja e os vendedores escolhidos no [`config.toml`](config.toml).
- O limite padrão fica no `config.toml`; o `/limite` do Telegram tem prioridade sobre ele.
- Volta ao estoque: um modelo que faltou numa loja por pelo menos 2 coletas seguidas que deram certo (`restock_min_missed_runs`) e reapareceu. Avisa uma vez por volta, com qualquer preço, mostrando a oferta mais barata do modelo. Se o modelo nunca tinha aparecido na loja, o aviso diz "apareceu no estoque". `restock_alerts = false` desliga.

## Como rodar localmente

Pré-requisito: [Anaconda](https://www.anaconda.com/) ou Miniconda. No Anaconda Prompt, dentro da pasta do projeto:

```
conda create -n monitor-ps5 python=3.12
conda activate monitor-ps5
pip install -e ".[dev,plot]"
copy .env.example .env
```

No Linux ou no macOS, use `cp` no lugar de `copy`. O `plot` instala o pandas e o matplotlib, que só o gráfico usa.

Coleta sem Telegram (os alertas só aparecem no log):

```
python -m monitor_ps5 --dry-run
python -m monitor_ps5 --dry-run --store kabum
```

O banco fica em `data/monitor.db` e é criado na primeira execução. As respostas das lojas vão para `data/raw/` (cerca de 150 KB por execução, sem limpeza automática; `save_raw_responses = false` no `config.toml` desliga). Outras opções: `--loop` repete a coleta a cada `interval_minutes` do `config.toml`, e `-v` mostra os logs de depuração. Código de saída: 0 se pelo menos uma loja deu certo, 1 se nenhuma deu, 2 para erro de configuração.

### Telegram

1. Crie um bot com o [@BotFather](https://t.me/BotFather) e coloque o token em `TELEGRAM_BOT_TOKEN`, no `.env`.
2. Mande uma mensagem qualquer para o bot e rode `python scripts/telegram_check.py`: ele mostra o seu `chat_id`. Coloque-o em `TELEGRAM_CHAT_ID`.
3. Rode o script de novo para receber um alerta de teste.

Depois disso, `python -m monitor_ps5` (sem `--dry-run`) envia os alertas de verdade. Comandos aceitos no chat, só do `TELEGRAM_CHAT_ID` configurado:

| Comando | O que faz |
|---|---|
| `/limite` | mostra o limite em uso |
| `/limite 3.200,50` | troca o limite (vírgula só nos centavos) |
| `/limite padrao` | volta ao limite do `config.toml` |

### Gráfico

```
python -m monitor_ps5.plot
python -m monitor_ps5.plot --daily
```

Gera o `historico_precos.png` com o menor total parcelado de cada modelo por hora (ou por dia, com `--daily`) e a linha do limite em uso.

Para usar o banco que o GitHub Actions guardou (no cmd; no PowerShell 5.1, o `>` corrompe arquivos binários):

```
git fetch origin dados
git show origin/dados:monitor.db > data\actions.db
python -m monitor_ps5.plot --db data\actions.db
```

### Reprocessar as respostas guardadas

```
python -m monitor_ps5.reprocess
python -m monitor_ps5.reprocess --run 25 --store kabum
python -m monitor_ps5.reprocess --apply
```

Roda os coletores e o classificador de hoje sobre as respostas guardadas na camada bruta, sem acessar as lojas, e compara com o histórico. Para cada execução, diz se ficou igual ou o que mudaria: ofertas novas, ofertas que sumiram e campos alterados. Serve para testar uma mudança num coletor ou no classificador com dados reais antes de subir. Por padrão, só compara; com `--apply`, grava as diferenças no banco, cada execução numa transação, e uma coleta que tinha falhado e agora dá certo passa a `ok`. Nunca envia alertas. Código de saída: 0 sem pendências, 1 se houver diferença não gravada ou falha, 2 para erro de uso.

Para reprocessar uma coleta do GitHub Actions, baixe o banco como no gráfico e o artefato `bruto-<número da execução>` na página da execução. O "Extrair tudo" do Windows cria uma pasta com o nome do zip dentro de `data\raw`; aponte para ela com `--raw-dir`:

```
python -m monitor_ps5.reprocess --db data\actions.db --raw-dir data\raw\bruto-13
```

## GitHub Actions

- [`ci.yml`](.github/workflows/ci.yml): a cada push e pull request, roda `ruff format --check`, `ruff check` e `pytest`.
- [`collect.yml`](.github/workflows/collect.yml): coleta de hora em hora, disparada pelo cron-job.org (ou na hora, pelo botão **Run workflow**), baixando o banco da branch `dados` antes e guardando depois. O agendamento do próprio GitHub é reserva: só coleta se a última coleta tiver mais de 90 minutos. As respostas brutas de cada execução ficam 30 dias no artefato `bruto-<número da execução>`, na página da execução ou com `gh run download`. Os caminhos dentro do artefato são os da coluna `path` de `raw_responses`.

Para rodar num fork, cadastre `TELEGRAM_BOT_TOKEN` e `TELEGRAM_CHAT_ID` em *Settings → Secrets and variables → Actions*.

### Disparo de hora em hora (cron-job.org)

1. No GitHub, crie um token em *Settings → Developer settings → Personal access tokens → Fine-grained tokens*, com acesso só a este repositório, a permissão **Actions: Read and write** e validade de até 1 ano.
2. No [cron-job.org](https://cron-job.org), crie um cronjob:
   - URL: `https://api.github.com/repos/<usuário>/<repositório>/actions/workflows/collect.yml/dispatches`;
   - agenda: de hora em hora (aqui, no minuto 23);
   - método `POST`, com o corpo `{"ref":"main"}`;
   - cabeçalhos `Authorization: Bearer <token>`, `Accept: application/vnd.github+json`, `X-GitHub-Api-Version: 2026-03-10` e `Content-Type: application/json`;
   - aviso por e-mail quando a execução falhar.
3. Teste (botão **Test run**, no fim da tela do cronjob): a resposta esperada é `200`, com o número da execução criada (`workflow_run_id`), e uma coleta nova aparece na aba Actions. Versões antigas da API respondiam `204`, sem corpo.

O token fica guardado no cron-job.org, por isso a permissão mínima: com ele dá para disparar e cancelar coletas, mas não para mudar o código nem o banco. Quando ele vencer, as chamadas falham, o cron-job.org avisa por e-mail e é só gerar outro. Sem esse passo, a coleta roda só pelo agendamento do GitHub, no ritmo irregular dele.

## Testes e qualidade

```
ruff format --check .
ruff check .
pytest
```

São mais de 200 testes, nenhum acessa a rede. Os do gráfico são pulados se o pandas e o matplotlib não estiverem instalados.

## Estrutura

```
monitor-precos-ps5/
├── config.toml               # limite, lojas, vendedores aceitos, timeouts
├── .env.example              # modelo do .env (segredos)
├── src/monitor_ps5/
│   ├── __main__.py           # python -m monitor_ps5 [--dry-run] [--store kabum] [--loop]
│   ├── config.py
│   ├── models.py             # Offer e ConsoleModel
│   ├── http_client.py        # retry, robots.txt, espera entre requisições
│   ├── logging_setup.py      # logs em JSON
│   ├── collectors/           # um arquivo por loja: kabum.py, americanas.py, pichau.py
│   ├── transform/            # prices.py, classifier.py
│   ├── storage/              # schema.py, repository.py, raw.py (camada bruta)
│   ├── alerts/               # rules.py, telegram.py, commands.py
│   ├── pipeline.py
│   ├── plot.py               # python -m monitor_ps5.plot
│   └── reprocess.py          # python -m monitor_ps5.reprocess [--run 25] [--apply]
├── scripts/                  # restore_db.sh e save_db.sh (Actions), telegram_check.py
├── tests/                    # pytest; fixtures/ com respostas reais das lojas
└── .github/workflows/        # ci.yml, collect.yml
```

## Limitações conhecidas

- **Poucas lojas.** Em sondagens de dezembro de 2026, Magazine Luiza, Casas Bahia, Carrefour e Gazin responderam 403 (proteção contra robôs); coletar delas exigiria burlar a proteção. A Magalu entra pela Americanas, onde vende como lojista. O Submarino saiu do ar e o Shoptime redireciona para a Americanas. A Fast Shop tem a mesma API da Americanas, mas não vendia PS5. A Terabyte publica os dados do produto em JSON-LD (o formato padrão de dados estruturados das páginas), mas estava sem PS5 em estoque, o JSON-LD só traz o preço no Pix (sem o parcelamento, que é o que o alerta compara) e o site tem a mesma proteção do Cloudflare que bloqueou a Pichau no GitHub Actions. Buscapé e Zoom bloqueiam assistentes de IA no `robots.txt`. A Amazon ficou de fora: a API de produtos só libera acesso a afiliados com vendas recentes, e os termos de uso proíbem robôs. No Mercado Livre, a API oficial entrega o catálogo de produtos, mas não libera mais o preço de anúncios de outros vendedores: em dezembro de 2026, ela respondeu 403 tanto com token de aplicativo quanto com login de usuário.
- **Sites mudam.** Se o KaBuM! ou a Pichau mudarem o JSON da página, ou a VTEX mudar a API, o coletor quebra. O formato da Pichau é interno do Next.js, o mais sujeito a mudar. A coleta fica com status `error` em `runs`, e o Actions marca falha se nenhuma loja funcionar. Os testes usam respostas salvas, então só pegam a mudança quando elas forem atualizadas.
- **Pichau desligada.** O `robots.txt` da Pichau libera a página de consoles, e de uma conexão residencial ela abre normalmente. Mas, na primeira coleta no GitHub Actions, o Cloudflare da loja respondeu 403 aos servidores do GitHub. As outras lojas não foram afetadas (a coleta da Pichau ficou `blocked`), e a loja foi desligada no `config.toml` para não insistir depois do bloqueio. O coletor e os testes continuam no projeto, prontos para religar.
- **A coleta de hora em hora depende de um serviço externo.** O agendamento do GitHub atrasa e pula execuções (de 4 a 7 de dezembro de 2026 foram 10 coletas em 3 dias, com intervalos de 5 a 11 horas), por isso quem dispara é o cron-job.org. Se ele parar, a coleta volta ao ritmo irregular do GitHub até alguém perceber. O GitHub também desliga workflows agendados de repositórios públicos sem atividade há 60 dias; aí é preciso religar o workflow na aba Actions.
- **Estoque deduzido pela ausência.** Sem um campo "esgotado" nas lojas, um modelo que some pode ter esgotado ou só saído do ar. O mínimo de 2 coletas foi escolhido quando elas aconteciam a cada ~8 horas; com a coleta de hora em hora, ele precisa ser conferido de novo no histórico, porque faltas curtas do KaBuM! podem virar avisos. Ao ligar o aviso num banco que já tem histórico, uma volta recente ainda não avisada sai na primeira execução.
- **O `/limite` responde com atraso.** Sem servidor ligado, o comando só é lido na execução seguinte (até cerca de 1 hora depois).
- **Comandos num lugar só.** O PC e o Actions têm bancos separados. Se os dois rodarem sem `--dry-run`, quem rodar primeiro consome o `/limite` e o outro nunca o vê. Com o agendamento no ar, rodar localmente só com `--dry-run`.
- **Classificação pelo título.** A regra se baseia em palavras e pode errar com títulos fora do padrão. O "825 GB" existe tanto no PS5 original quanto no Slim Digital de 2025, então o original só é reconhecido pelo código CFI-1xxx. O preço mínimo de R$ 1.500 é a segunda linha de defesa contra acessórios.
- **O total não inclui frete**, nem preço de assinatura (KaBuM! Prime) ou cupons. Na Americanas, o parcelamento considerado é o de Visa ou Mastercard; o cartão da loja fica de fora.
- **Camada bruta com prazo.** No Actions, as respostas brutas ficam 30 dias nos artefatos. Depois disso, só o histórico já processado continua, e não dá mais para reprocessar aquela coleta.
- **Reprocessar o banco do Actions é manual.** O `--apply` grava no arquivo de banco indicado. Levar a correção para a branch `dados` exigiria subir o banco de volta entre duas coletas de hora em hora, o que o projeto não faz.
- **Sem migrações de banco.** As tabelas são criadas com `create_all`, que cria tabelas novas (é assim que `raw_responses` entra num banco antigo) mas não altera as existentes: mudar uma coluna exige ajustar o banco à mão (ou adotar o Alembic).
- **Testado só com SQLite.** Com SQLAlchemy Core, trocar para Postgres deve exigir só a `DATABASE_URL` e o driver (`psycopg`), mas isso não foi testado.

## O que aprendi

- **Dinheiro não é `float`.** Em Python, `0.1 + 0.2` dá `0.30000000000000004`. Guardando centavos em números inteiros, esse tipo de erro some do histórico e da comparação com o limite.
- **Datas sempre em UTC.** O SQLite não guarda fuso horário, então o banco grava tudo em UTC e devolve as datas com o fuso. A conversão para o horário de Brasília só acontece na hora de mostrar.
- **Idempotência.** Tratar o mesmo `/limite 3.200` duas vezes deixa o sistema igual a tratar uma vez. Foi isso que me deixou avançar a leitura das mensagens do Telegram só depois de responder: na dúvida, o comando é tratado de novo, sem efeito colateral.
- **pandas.** Escrevi a função que transforma o histórico (uma linha por oferta) numa tabela com o menor preço de cada modelo por hora, usando `dropna`, `dt.floor` e `pivot_table`, que é um `GROUP BY` com `MIN` em que os modelos viram colunas.
- **Git além do `add` e do `commit`.** Para guardar o banco sem o repositório crescer a cada hora, o Actions monta o commit com `hash-object`, `mktree` e `commit-tree`.
- **Separar o dado bruto do processado.** Guardar a resposta original de cada loja, antes de qualquer leitura, permite refazer o processamento depois. Medir antes de decidir onde guardar (uns 150 KB por execução) mostrou que o banco não era o lugar: arquivos num armazenamento barato e um catálogo no banco, como num data lake.
- **Testar a regra nos dados antes de escrever o código.** A regra óbvia para "voltou ao estoque" teria mandado 8 avisos em 4 dias, quase todos da mesma oferta indo e voltando. Simular as alternativas no histórico real mostrou o problema e o parâmetro certo antes de existir uma linha de código.
- **Trocar a peça sem mexer em quem a usa.** Os coletores só dependem de algo com `get_text(url)` (um `Protocol`: uma interface que ninguém precisa declarar, basta ter o método). Foi isso que deixou reprocessar o histórico entregando a eles um cliente que devolve as respostas guardadas, sem mudar a lógica de nenhum coletor.
- **Medir antes de confiar no agendador.** O cron do GitHub parecia funcionar, mas contar as execuções pela API mostrou 10 coletas em 3 dias, em vez de 72. Um relógio externo resolveu, e manter o antigo como reserva exigiu uma verificação para as duas agendas não coletarem em dobro.
- **Coletar dados com responsabilidade.** Ler o `robots.txt`, preferir APIs e dados estruturados a seletores CSS e aceitar que uma loja fica de fora quando bloqueia robôs.

## Próximos passos

- Rever o mínimo de coletas do aviso de volta ao estoque depois de alguns dias de coleta de hora em hora.
- Coletar a Fast Shop (mesma API da Americanas) se ela voltar a vender PS5; sondar de novo Casas Bahia e Carrefour, e a Terabyte quando voltar a ter PS5 em estoque.
- Religar a Pichau se o Cloudflare deixar de bloquear o GitHub Actions.
- Mostrar aqui o gráfico, quando o histórico tiver algumas semanas.

## Licença

[MIT](LICENSE): pode usar, copiar e modificar o código, desde que mantenha o aviso de copyright.
