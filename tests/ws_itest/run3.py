from run1 import *
def names(ev): return [(e.get("name"), ((e.get("payload") or {}).get("path") or str((e.get("payload") or {}).get("function", ""))[:50])) for e in ev]
c = login()
print("1 patient button:", names(c.send(CHAT + ".run_action", {"do": "patient", "href": "/patients?q=P001", "arg": "P001"}, "/dashboard", 3)), "| pinned", [p["code"] for p in (c.get(PC, "pinned") or [])], "open", c.get(PC, "open"))
print("2 theme button  :", names(c.send(CHAT + ".run_action", {"do": "theme", "href": "", "arg": "dark"}, "/dashboard", 2)))
print("3 restock button:", names(c.send(CHAT + ".run_action", {"do": "restock", "href": "/inventory", "arg": ""}, "/dashboard", 2.5)))
print("4 pdf statement :", names(c.send(CHAT + ".run_action", {"do": "pdf_statement", "href": "/patients?q=P001", "arg": "P001"}, "/dashboard", 3.5)))
print("5 pdf receipt   :", names(c.send(CHAT + ".run_action", {"do": "pdf_receipt", "href": "/payments?q=P001", "arg": "P001"}, "/dashboard", 3.5)))
print("6 pdf rx        :", names(c.send(CHAT + ".run_action", {"do": "pdf_rx", "href": "/consultations?q=P001", "arg": "P001"}, "/dashboard", 3.5)))
print("7 password      :", names(c.send(CHAT + ".run_action", {"do": "password", "href": "", "arg": ""}, "/dashboard", 2)), "profile_open=", c.get(AUTH, "profile_open"))
# follow-up memory
r, bot, ev = ask(c, "balance of P002"); print("8 memory:", c.get(CHAT, "last_patient"), "|", bot["text"][:40].replace("\n", " "))
r, bot, ev = ask(c, "and the allergies?"); print("9 follow-up allergies (no code):", bot["text"][:80].replace("\n", " "))
r, bot, ev = ask(c, "open it"); print("10 'open it' ->", r)
# clear resets memory
c.send(CHAT + ".clear", {}, "/dashboard", 2); print("11 after Clear: last_patient=%r last_route=%r msgs=%d" % (c.get(CHAT, "last_patient"), c.get(CHAT, "last_route"), len(c.get(CHAT, "messages") or [])))
r, bot, ev = ask(c, "open it"); print("12 'open it' after clear ->", r, "|", bot["text"][:50])
# logout confirmation
r, bot, ev = ask(c, "log out"); print("13 logout asks first:", r, [a["label"] for a in bot["actions"]], "authed:", c.get(AUTH, "is_authed"))
print("14 confirm logout:", names(c.send(CHAT + ".run_action", {"do": "logout", "href": "", "arg": ""}, "/dashboard", 3)), "authed:", c.get(AUTH, "is_authed"))
r, bot, ev = ask(c, "how many patients"); print("15 after logout:", r, bot.get("text", "")[:50])
c.close()
