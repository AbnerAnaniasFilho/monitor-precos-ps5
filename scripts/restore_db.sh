#!/usr/bin/env bash
# Traz o banco da branch "dados" para data/monitor.db, antes da coleta.
#
# Roda no GitHub Actions: cada execução começa numa máquina nova, sem nada do
# disco da execução anterior. O banco vive na branch "dados" (veja save_db.sh).
set -euo pipefail

DB="${1:-data/monitor.db}"
BRANCH="dados"

if git ls-remote --exit-code --heads origin "$BRANCH" > /dev/null; then
    git fetch --quiet --depth=1 origin "$BRANCH"
    git show FETCH_HEAD:monitor.db > "$DB"
    echo "banco baixado da branch $BRANCH ($(wc -c < "$DB") bytes)"
else
    status=$?
    # Código 2 = a branch não existe (primeira execução). Qualquer outro é erro
    # de rede ou de acesso: aí é preciso parar, porque seguir com um banco vazio
    # e depois salvá-lo apagaria o histórico.
    if [ "$status" -ne 2 ]; then
        echo "não deu para consultar a branch $BRANCH (código $status)" >&2
        exit "$status"
    fi
    echo "a branch $BRANCH ainda não existe: começando com um banco novo"
fi
