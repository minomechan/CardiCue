from ws import *
import sys
def login(role_user="admin", pw="admin123"):
    c = Client()
    c.send(AUTH + ".set_login_user", {"v": role_user}, "/login", 0.8)
    c.send(AUTH + ".set_login_pass", {"v": pw}, "/login", 0.8)
    ev = c.send(AUTH + ".login", {}, "/login", 2.5)
    return c

def ask(c, text, path="/dashboard"):
    c.send(CHAT + ".set_input", {"v": text}, path, 0.5)
    ev = c.send(CHAT + ".send", {}, path, 3.0)
    msgs = c.get(CHAT, "messages") or []
    bot = msgs[-1] if msgs else {}
    redirects = [(e.get("payload") or {}).get("path") for e in ev if e.get("name") == "_redirect"]
    return redirects, bot, ev

if __name__ == "__main__":
    c = login()
    print("role:", c.get(AUTH, "role"), "authed:", c.get(AUTH, "is_authed"))
    for t in ["open payments", "how many patients", "revenue today", "schedule appointment for P001", "mi", "switch to dark mode", "open audit log"]:
        r, bot, ev = ask(c, t)
        print(f"{t!r} -> redirect={r} typing={c.get(CHAT,'typing')} text={bot.get('text','')[:55]!r} btn={[a['label'] for a in bot.get('actions',[])][:3]}")
    print("last_patient/route/topic:", c.get(CHAT,"last_patient"), c.get(CHAT,"last_route"), c.get(CHAT,"last_topic"))
    print("pinned:", [p['code'] for p in (c.get(PC,'pinned') or [])])
    c.close()
