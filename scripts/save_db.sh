#!/usr/bin/env bash
# Guarda o banco na branch "dados", sempre com um único commit, depois da coleta.
#
# Por que não um commit novo a cada hora? O git guarda cada versão do arquivo
# inteira: com 24 versões do banco por dia, o repositório cresceria sem parar.
# O histórico de preços já fica dentro do banco; o git só precisa da versão atual.
#
# Os comandos abaixo são o "encanamento" do git: montam o commit direto, sem
# trocar de branch nem mexer na pasta de trabalho.
set -euo pipefail

DB="${1:-data/monitor.db}"
BRANCH="dados"

# 1. Guarda o arquivo dentro do git e devolve o id dele.
blob=$(git hash-object -w "$DB")
# 2. Monta uma pasta (tree) que contém só esse arquivo, com o nome monitor.db.
tree=$(printf '100644 blob %s\tmonitor.db\n' "$blob" | git mktree)
# 3. Cria um commit com essa pasta e SEM commit pai: a branch não tem histórico.
commit=$(
    git -c user.name="github-actions[bot]" \
        -c user.email="41898282+github-actions[bot]@users.noreply.github.com" \
        commit-tree "$tree" -m "dados: banco de $(date -u +%Y-%m-%dT%H:%MZ)"
)
# 4. Substitui a branch remota por esse commit (--force, porque não há histórico em comum).
git push --force --quiet origin "$commit:refs/heads/$BRANCH"
echo "banco guardado na branch $BRANCH (commit ${commit:0:7})"
