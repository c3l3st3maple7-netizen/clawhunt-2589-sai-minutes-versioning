#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
PARENT=$(cd "$(dirname "$0")/../.." && pwd)
BASE=${PG_BASE:-$PWD/.pgdata}
PG_BIN=${PG_BIN:-$PARENT/.pg16/root/bin}
PG_LIB=${PG_LIB:-$PARENT/.pg16/root/lib}
export LD_LIBRARY_PATH="$PG_LIB${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
"$PG_BIN/pg_ctl" -D "$BASE/data" -m immediate -w -t 20 stop >/dev/null 2>&1 || true
rm -f "$BASE/data/postmaster.pid"
