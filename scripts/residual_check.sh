#!/bin/sh
# Count postgres processes whose data directory belongs to this PoC (works without ps/pgrep).
cd "$(dirname "$0")/.."
PY=${PYTHON:-python3}
"$PY" - <<'PY'
import os
me = os.path.realpath(os.getcwd())
hits = 0
for entry in os.listdir("/proc"):
    if not entry.isdigit():
        continue
    try:
        cmd = open(f"/proc/{entry}/cmdline", "rb").read().decode(errors="replace")
    except OSError:
        continue
    if "postgres" in cmd and ".pgdata" in cmd and me in cmd.replace("\x00", " "):
        hits += 1
print(f"residual_postgres={hits}")
PY
