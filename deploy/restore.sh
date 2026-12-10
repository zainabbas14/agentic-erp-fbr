#!/usr/bin/env bash
# Restore a nightly backup into the running database (replaces all data).
#   deploy/restore.sh backups/erp-20261210-0300.sql.gz
set -euo pipefail
cd "$(dirname "$0")/.."
file="${1:?usage: deploy/restore.sh backups/erp-YYYYMMDD-HHMM.sql.gz}"
COMPOSE=(docker compose -f docker-compose.prod.yml)
read -r -p "This replaces ALL data in the database with $file. Type 'restore' to go on: " ok
[[ "$ok" == "restore" ]] || exit 1
"${COMPOSE[@]}" stop api worker
"${COMPOSE[@]}" exec -T postgres psql -U postgres -v ON_ERROR_STOP=1 -c \
  "DROP DATABASE erp WITH (FORCE)" -c "CREATE DATABASE erp OWNER erp_owner" -c "GRANT CONNECT ON DATABASE erp TO erp_app"
"${COMPOSE[@]}" exec -T postgres psql -U postgres -d erp -c "ALTER SCHEMA public OWNER TO erp_owner; GRANT USAGE ON SCHEMA public TO erp_app;"
gunzip -c "$file" | "${COMPOSE[@]}" exec -T postgres psql -U erp_owner -d erp -v ON_ERROR_STOP=1 -q
"${COMPOSE[@]}" up -d api worker
echo "Restored $file"
