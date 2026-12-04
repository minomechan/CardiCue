"""Live check of record-level scope against a RUNNING backend (reflex run --backend-only --backend-port 8001) over real websocket events.
Proves the ContextVar scope survives inside the Reflex event loop and that caches never leak between users.
Needs a DB where doctors have known passwords: env DOC_USER/DOC_PASS (DR001's login), DOC2_USER (DR002's login, same password).
Usage: python tests/live_scope.py [http://localhost:8001]"""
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
    def __init__(self):
        from clinic_app.states.auth import AuthState
        from clinic_app.states.clinical import AppointmentState, ConsultationState, VitalsState
        from clinic_app.states.context import PatientContextState
        from clinic_app.states.people import PatientState
        self.n = {"auth": AuthState.get_full_name(), "patients": PatientState.get_full_name(), "appts": AppointmentState.get_full_name(),
                  "consults": ConsultationState.get_full_name(), "vitals": VitalsState.get_full_name(), "ctx": PatientContextState.get_full_name()}
        self.token, self.state, self.events = str(uuid.uuid4()), {}, []
        self.sio = socketio.Client()
        self.sio.on("event", self._on, namespace=NS)
        self.sio.connect(f"{URL}?token={self.token}", socketio_path="/_event", namespaces=[NS], transports=["websocket"])

    def _on(self, data):
        d = json.loads(data) if isinstance(data, str) else data
        self.events.extend(d.get("events") or [])
        for st, vars_ in (d.get("delta") or {}).items():
            self.state.setdefault(st, {}).update({k.removesuffix("_rx_state_"): v for k, v in vars_.items()})

    def send(self, full, payload=None, wait=1.2, path="/patients"):
        ev = {"token": self.token, "name": full, "router_data": {"pathname": path, "query": {}, "asPath": path, "headers": {}, "session_id": "s"},
              "payload": payload or {}}
        self.events = []
        self.sio.emit("event", json.dumps(ev), namespace=NS)
        time.sleep(wait)

    def login(self, user, pw):
        a = self.n["auth"]
        self.send(f"{a}.set_login_user", {"v": user}, 0.4, "/login")
        self.send(f"{a}.set_login_pass", {"v": pw}, 0.4, "/login")
        self.send(f"{a}.login", {}, 2.5, "/login")
        return self.state.get(a, {})

    def total(self, key, path):
        self.send(f"{self.n[key]}.load_list", {}, 2.5, path)
        return self.state.get(self.n[key], {}).get("total")

    def rows(self, key):
        return self.state.get(self.n[key], {}).get("rows") or []


def main():
    want = {k: int(v) for k, v in (kv.split("=") for kv in os.environ.get("WANT", "").split(",") if kv)}
    DOC, PW, DOC2 = os.environ["DOC_USER"], os.environ["DOC_PASS"], os.environ["DOC2_USER"]
    results = []

    def check(name, got, exp):
        ok = got == exp
        results.append(ok)
        print(("PASS " if ok else "FAIL ") + f"{name}: got {got!r} expected {exp!r}")

    # 1) admin first: warms every cache with the FULL clinic
    adm = Client()
    adm.login("admin", "admin123")
    check("admin patients", adm.total("patients", "/patients"), want["ADM_P"])
    check("admin appointments", adm.total("appts", "/appointments"), want["ADM_A"])
    check("admin consultations", adm.total("consults", "/consultations"), want["ADM_C"])
    # 2) doctor 1 right after: must NOT get the cached admin rows
    d1 = Client()
    s = d1.login(DOC, PW)
    check("doctor1 role", s.get("role"), "doctor")
    check("doctor1 patients", d1.total("patients", "/patients"), want["D1_P"])
    check("doctor1 appointments", d1.total("appts", "/appointments"), want["D1_A"])
    check("doctor1 consultations", d1.total("consults", "/consultations"), want["D1_C"])
    own_phys = {r.get("physician_code") for r in d1.rows("appts")}
    check("doctor1 appointment rows are all his own", len(own_phys) <= 1, True)
    # 3) doctor 2: different panel, not doctor 1's cache
    d2 = Client()
    d2.login(DOC2, PW)
    check("doctor2 patients", d2.total("patients", "/patients"), want["D2_P"])
    check("doctor2 consultations", d2.total("consults", "/consultations"), want["D2_C"])
    # 4) a stranger's chart cannot be opened, an own patient's can
    stranger = os.environ["STRANGER"]
    own = os.environ["OWN"]
    d1.send(f"{d1.n['ctx']}.open_patient", {"code": stranger}, 1.5, "/patients")
    check("doctor1 opens stranger chart -> not opened", (d1.state.get(d1.n["ctx"], {}).get("code") or ""), "")
    d1.send(f"{d1.n['ctx']}.open_patient", {"code": own}, 1.5, "/patients")
    check("doctor1 opens own patient chart", (d1.state.get(d1.n["ctx"], {}).get("code") or ""), own)
    adm.send(f"{adm.n['ctx']}.open_patient", {"code": stranger}, 1.5, "/patients")
    check("admin opens the same chart", (adm.state.get(adm.n["ctx"], {}).get("code") or ""), stranger)
    # 5) admin again after the doctors: still everything (the doctors' scoped caches did not shrink the admin's)
    check("admin patients (again)", adm.total("patients", "/patients"), want["ADM_P"])
    for c in (adm, d1, d2):
        c.sio.disconnect()
    print("ALL PASS" if all(results) else "SOME FAILED")
    sys.exit(0 if all(results) else 1)


main()
