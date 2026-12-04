"""Drive the running Reflex backend through its websocket like the browser does."""
import json, sys, time, uuid
import socketio

ROOT = "reflex___state____state"
CHAT = ROOT + ".clinic_app___components___chatbot____chatbot_state"
AUTH = ROOT + ".clinic_app___states___auth____auth_state"
PC = ROOT + ".clinic_app___states___context____patient_context_state"


class Client:
    def __init__(self, url="http://localhost:8000"):
        self.token = str(uuid.uuid4())
        self.sio = socketio.Client()
        self.deltas, self.events = [], []
        self.state = {}
        self.sio.on("event", self._on, namespace="/_event")
        hydrate = {"token": self.token, "name": ROOT + ".hydrate", "router_data": self._router("/login"), "payload": {}}
        self.sio.connect(url + "?token=" + self.token, socketio_path="/_event", transports=["websocket"], namespaces=["/_event"], auth={"event": hydrate})
        time.sleep(1.5)

    @staticmethod
    def _router(path):
        return {"pathname": path, "query": {}, "asPath": path, "host": "localhost:3000", "origin": "http://localhost:3000"}

    def _on(self, data):
        if isinstance(data, str):
            data = json.loads(data)
        d = data.get("delta") or {}
        for st, vals in d.items():
            self.state.setdefault(st, {}).update(vals)
        self.events.extend(data.get("events") or [])
        self.deltas.append(data)

    def send(self, name, payload=None, path="/dashboard", wait=2.5, query=None):
        r = self._router(path)
        if query:
            r["query"] = query
        self.events = []
        self.sio.emit("event", {"token": self.token, "name": name, "router_data": r, "payload": payload or {}}, namespace="/_event")
        time.sleep(wait)
        return self.events

    def get(self, state, var):
        return self.state.get(state, {}).get(var + "_rx_state_")

    def close(self):
        self.sio.disconnect()
