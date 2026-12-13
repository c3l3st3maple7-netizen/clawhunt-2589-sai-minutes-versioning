#!/bin/sh
# Start a PostgreSQL 16.4 cluster on TCP 127.0.0.1 with SCRAM-SHA-256 auth.
#
# The sandbox has no /etc/passwd entry for uid 1000, so initdb cannot run here
# ("could not look up effective user ID"). We therefore copy a cluster that was
# initialised with --auth-host=scram-sha-256 (PG 16.4, role postgres/maplesecret,
# pg_hba all scram-sha-256) and start it on the PoC's own port and data dir.
set -eu
cd "$(dirname "$0")/.."
PARENT=$(cd "$(dirname "$0")/../.." && pwd)
BASE=${PG_BASE:-$PWD/.pgdata}
PG_BIN=${PG_BIN:-$PARENT/.pg16/root/bin}
PG_LIB=${PG_LIB:-$PARENT/.pg16/root/lib}
TPL=${PG_TEMPLATE:-$PARENT/.pg16/template_data}
PORT=${PG_PORT:-55889}
DB=${PG_DB:-qa_2589}
USER_=${PG_USER:-postgres}
PASS=${PG_PASSWORD:-maplesecret}
export LD_LIBRARY_PATH="$PG_LIB${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
mkdir -p "$BASE/sock"
if [ ! -s "$BASE/data/PG_VERSION" ]; then
  cp -a "$TPL" "$BASE/data"
fi
rm -f "$BASE/data/postmaster.pid"
SOCK=$(cd "$BASE/sock" && pwd)
"$PG_BIN/pg_ctl" -D "$BASE/data" -o "-p $PORT -k $SOCK -c listen_addresses=127.0.0.1 \
  -c fsync=off -c max_connections=100 -c password_encryption=scram-sha-256" \
  -l "$BASE/server.log" -w -t 60 start >/dev/null
export PGPASSWORD="$PASS"
"${PYTHON:-python3}" - "$PORT" "$USER_" "$PASS" "$DB" <<'PY'
import sys
import psycopg
port, user, password, db = sys.argv[1:5]
with psycopg.connect(host="127.0.0.1", port=port, user=user, password=password,
                     dbname="postgres", autocommit=True) as conn:
    # A fresh QA database per gate run: migrations start from an empty schema.
    if conn.execute("select 1 from pg_database where datname = %s", (db,)).fetchone():
        conn.execute(f'DROP DATABASE "{db}" WITH (FORCE)')
    conn.execute(f'CREATE DATABASE "{db}"')
with psycopg.connect(host="127.0.0.1", port=port, user=user, password=password, dbname=db) as conn:
    print("postgres:", conn.execute("select version()").fetchone()[0])
PY
