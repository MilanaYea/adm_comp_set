#!/bin/sh
# Usage: sh scripts/psql.sh pg1 [haproxy|pg1|pg2|127.0.0.1]
# Interactive psql, password remains inside container environment.
set -eu
cd "$(dirname "$0")/.."
node=${1:-pg1}
host=${2:-haproxy}
exec docker compose exec "$node" sh -c 'export PGPASSWORD="$PATRONI_SUPERUSER_PASSWORD" PGCONNECT_TIMEOUT=3; exec psql -X -U postgres -d postgres -h "$1"' _ "$host"
