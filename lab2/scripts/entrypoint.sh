#!/bin/sh
set -eu
# Only the dedicated volume; Patroni alone initializes and starts PostgreSQL.
install -d -m 700 -o postgres -g postgres "$PGDATA"
exec gosu postgres patroni "$@"
