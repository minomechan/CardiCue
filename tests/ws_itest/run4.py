from run1 import *
import sys; sys.path.insert(0, "/home/claude/work/clinic")
from clinic_app import assistant as A
import clinic_app.clinic_app as M
from clinic_app.states.people import PatientState, PhysicianState
from clinic_app.states.clinical import AppointmentState, VitalsState, AllergyState
from clinic_app.states.pharmacy import InventoryState, OrderState, RestockLogState
from clinic_app.states.audit import AuditState
from clinic_app.states.billing import PaymentState
from clinic_app.states.dashboard import DashboardState
pages = set(M.app._unevaluated_pages) if hasattr(M.app, "_unevaluated_pages") else set()
print("pages introspectable:", bool(pages))
routes = {getattr(p, "route", p) for p in pages}
missing = [i.route for i in A.INTENT_REGISTRY if i.route and i.route.strip("/") not in {r.strip("/") for r in routes}] if routes else "n/a"
print("registry routes without a page:", sorted(set(missing)) if routes else missing)
c = login()
def load(S, q, path):
    c.state.clear() if False else None
    c.send(S.get_full_name() + ".load_list", {}, path, 2.5, query=q)
    n = S.get_full_name(); g = lambda v: c.get(n, v)
    return {"facets": g("facets"), "search": g("search"), "view": g("view_mode"), "cal": g("cal_view"), "from": g("date_from")}
tests = [(AppointmentState, {"filter": "No Show"}, "/appointments"), (AppointmentState, {"today": "1"}, "/appointments"),
         (AppointmentState, {"view": "calendar", "mode": "Month"}, "/appointments"), (PhysicianState, {"view": "calendar", "mode": "Week"}, "/physicians"),
         (InventoryState, {"filter": "Low Stock,Out of Stock"}, "/inventory"), (VitalsState, {"filter": "Critical BP,Critical SpO2,High Fever"}, "/vitals"),
         (AllergyState, {"filter": "Severe,Life-threatening"}, "/allergies"), (AuditState, {"filter": "DELETE"}, "/audit-log"),
         (OrderState, {"filter": "Pending"}, "/medication-orders"), (RestockLogState, {"filter": "Pending Delivery"}, "/restock-log"),
         (PatientState, {"q": "P001"}, "/patients"), (PaymentState, {"start": "2026-11-01", "end": "2026-11-30"}, "/payments")]
for S, q, path in tests:
    print(f"{path}?{q} ->", load(S, q, path))
dn = DashboardState.get_full_name()
ev = c.send(dn + ".deep_link", {}, "/dashboard", 2, query={"today_filter": "Pending", "docs": "1", "edit": "1", "focus": "followups"})
print("dashboard:", c.get(dn, "today_filter"), c.get(dn, "docs_open"), "| events", [e["name"] for e in ev])
c.close()
