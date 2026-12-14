#!/bin/bash
# Запускать от root. Назначение — защищённое хранилище вне /opt/nexus.
set -euo pipefail
cd "$(dirname "$0")"
umask 077
dest=${1:?Укажите абсолютный путь к существующему хранилищу резервных копий}
[[ "$dest" == /* && -d "$dest" && $EUID -eq 0 ]] || exit 1
dir="$dest/$(hostname -s)-$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -m 700 "$dir"
docker compose ps --status running --services | grep -qx nexus
docker compose stop nexus
trap 'docker compose start nexus' EXIT
docker compose exec -T db pg_dump -U postgres -d nexus -Fc > "$dir/nexus.dump"
docker compose exec -T db pg_restore -l < "$dir/nexus.dump" >/dev/null
tar --numeric-owner -cpf "$dir/files.tar" data .env nexus-secrets.json compose.yaml init-db.sql
(cd "$dir" && sha256sum files.tar nexus.dump > SHA256SUMS)
echo "$dir"
