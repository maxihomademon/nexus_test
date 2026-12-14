#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
[[ $EUID -eq 0 ]] || { echo "Для обычного Docker запустите от root"; exit 1; }
if [[ -e .env || -L .env || -e nexus-secrets.json || -e data || -L data || -L nexus-secrets.json ]]; then
  echo "Каталог данных или ключ уже существует. Проверьте конфигурацию вручную."
  exit 1
fi
umask 077
chmod 644 init-db.sql
install -d -m 750 -o 200 -g 200 data
python3 - <<'PY'
import json,secrets
with open('.env','x') as out:
    for name in ['POSTGRES_PASSWORD','NEXUS_DB_PASSWORD']:
        print(name+'='+secrets.token_hex(32),file=out)
with open('nexus-secrets.json','x') as out:
    json.dump({'active':'key1','keys':[{'id':'key1','key':secrets.token_hex(32)}]},out)
PY
chown 200:200 nexus-secrets.json
chmod 400 nexus-secrets.json
