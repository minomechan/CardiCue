"""Live smoke test against a RUNNING backend (reflex run --backend-only --backend-port 8001) using real websocket events.
Verifies the TenantMiddleware end to end: two clinics sign in over separate sockets and each sees only its own patients.
Usage: python tests/live_smoke.py [http://localhost:8001]   (needs: pip install "python-socketio[client]" websocket-client)"""
import json
import os
import sys
import time
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import socketio  # noqa: E402

NS = "/_event"
URL = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8001"


class Client:
    def __init__(self, auth_name, patient_name):
        self.token, self.state, self.auth, self.pat, self.events = str(uuid.uuid4()), {}, auth_name, patient_name, []
        self.sio = socketio.Client()
        self.sio.on("event", self._on, namespace=NS)
        self.sio.connect(f"{URL}?token={self.token}", socketio_path="/_event", namespaces=[NS], transports=["websocket"])

    def _on(self, data):
        d = json.loads(data) if isinstance(data, str) else data
        if os.environ.get("DEBUG"):
            print("<<", str(d)[:300])
        self.events.extend(d.get("events") or [])
        for st, vars_ in (d.get("delta") or {}).items():
            self.state.setdefault(st, {}).update({k.removesuffix("_rx_state_"): v for k, v in vars_.items()})

    def send(self, full, payload=None, wait=1.5, path="/patients"):
        ev = {"token": self.token, "name": full, "router_data": {"pathname": path, "query": {}, "asPath": path, "headers": {}, "session_id": "s"},
              "payload": payload or {}}
        self.sio.emit("event", json.dumps(ev), namespace=NS)
        time.sleep(wait)

    def login(self, user, pw):
        self.send(f"{self.auth}.set_login_user", {"v": user}, 0.5, "/login")
        self.send(f"{self.auth}.set_login_pass", {"v": pw}, 0.5, "/login")
        self.send(f"{self.auth}.login", {}, 2.5, "/login")
        return self.state.get(self.auth, {})

    def patients(self):
        self.send(f"{self.pat}.load_list", {}, 2.5)
        return self.state.get(self.pat, {}).get("rows", [])


def main():
    from clinic_app.states.auth import AuthState
    from clinic_app.states.people import PatientState
    A, P = AuthState.get_full_name(), PatientState.get_full_name()
    a, b = Client(A, P), Client(A, P)
    sa = a.login("admin", "admin123")
    sb = b.login("ns_admin", os.environ.get("NS_PASS", "Passw0rd!x"))
    print("admin authed:", sa.get("is_authed"), "clinic:", sa.get("clinic_id"))
    print("ns_admin authed:", sb.get("is_authed"), "clinic:", sb.get("clinic_id"))
    ra, rb = a.patients(), b.patients()
    print(f"default clinic sees {len(ra)} patients; northside sees {len(rb)} patients")
    ok = sa.get("clinic_id") == "default" and sb.get("clinic_id") == "northside" and len(ra) > 0 and len(rb) == 0
    ra2 = a.patients()  # interleave again: no clinic bleed between sockets
    ok = ok and len(ra2) == len(ra) and len(b.patients()) == 0
    # idle timeout (server started with SESSION_IDLE_MINUTES=0.3 by run_live.sh): a signed-in client that went quiet is logged out
    idle = Client(A, P)
    idle.login("admin", "admin123")
    time.sleep(float(os.environ.get("IDLE_WAIT", 20)))
    idle.events.clear()
    idle.send(f"{P}.load_list", {}, 2.5)
    redirected = any(e.get("name") == "_redirect" and e.get("payload", {}).get("path") == "/login" for e in idle.events)
    rows_after = idle.state.get(P, {}).get("rows", [])
    print("idle client redirected to /login:", redirected, "| rows served after idle:", len(rows_after))
    ok = ok and redirected and len(rows_after) == 0
    print("RESULT:", "PASS - tenant isolation holds over live websocket events" if ok else "FAIL")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
