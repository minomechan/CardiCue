#!/bin/bash
# Starts a backend-only Reflex server on a scratch SQLite DB, provisions a 2nd clinic, runs tests/live_smoke.py, stops the server.
cd "$(dirname "$0")/.."
export REFLEX_DB_URL=sqlite:////tmp/live.db
export SESSION_IDLE_MINUTES=${SESSION_IDLE_MINUTES:-0.3}
rm -f /tmp/live.db
printf 'import reflex as rx\nconfig = rx.Config(app_name="clinic_app", db_url="sqlite:////tmp/live.db", telemetry_enabled=False)\n' > rxconfig.py
(setsid nohup reflex run --backend-only --backend-port 8001 > /tmp/reflex.log 2>&1 < /dev/null &)
for i in $(seq 1 50); do curl -s -m 2 localhost:8001/ping >/dev/null && break; sleep 2; done
echo "ping: $(curl -s -m 3 localhost:8001/ping)"
for u in /health /ready /api/v1/patients; do printf "%s -> " $u; curl -s -m 5 -o /dev/null -w "%{http_code}\n" localhost:8001$u; done
python3 - <<'PY' 2>&1 | grep -v -i "plugin\|not init"
import sys; sys.path.insert(0,".")
import reflex as rx
from clinic_app.seed import provision_clinic
with rx.session() as s: provision_clinic(s, "northside", "Northside", "ns_admin", "Passw0rd!x")
print("provisioned northside")
PY
DEBUG=${DEBUG:-} python3 tests/live_smoke.py 2>&1 | tail -${TAILN:-12}
pkill -f "[r]eflex run"; rm -f rxconfig.py
