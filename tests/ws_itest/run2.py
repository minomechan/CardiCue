from run1 import *
PROMPTS = ["revenue today","pending balances","balance of P001","how many patients","low stock","open audit log","open inventory","order medication for P001",
           "add payment for P001","open claims","physicians on duty today","open physicians","critical vitals","statement for P001"]
for user in ["admin","doctor","nurse"]:
    c = login(user, "admin123" if user=="admin" else "pass12345")
    print(f"=== {user}: role={c.get(AUTH,'role')} authed={c.get(AUTH,'is_authed')}")
    for t in PROMPTS:
        r, bot, ev = ask(c, t)
        txt = bot.get("text","")
        tag = "DENIED" if "permission" in txt else ("redirect" if r else "answer")
        print(f"  {t:28} {tag:8} {r[0] if r else ''}  {txt[:48]!r}")
    # forged button click to a page this role cannot open
    if user != "admin":
        ev = c.send(CHAT + ".run_action", {"do": "", "href": "/audit-log", "arg": ""}, "/dashboard", 2.5)
        print("  forged /audit-log click ->", [(e.get('name'), (e.get('payload') or {}).get('path') or (e.get('payload') or {}).get('message')) for e in ev][:2])
    c.close()
