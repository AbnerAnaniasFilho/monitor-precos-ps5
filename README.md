# Monitor de preços do PS5

Pipeline de dados que acompanha, de hora em hora, o preço do PlayStation 5 nas principais lojas online do Brasil, guarda o histórico num banco de dados e avisa no Telegram quando o **total parcelado no cartão** fica igual ou abaixo de um limite definido por mim.

> Em construção. A documentação completa (arquitetura, diagrama e limitações conhecidas) entra ao longo das próximas etapas.

## Como rodar localmente

Pré-requisito: [Anaconda](https://www.anaconda.com/) ou Miniconda. No Anaconda Prompt, dentro da pasta do projeto:

```
conda create -n monitor-ps5 python=3.12
conda activate monitor-ps5
pip install -e ".[dev]"
copy .env.example .env
```

Verificações:

```
ruff check .
ruff format --check .
pytest
```
