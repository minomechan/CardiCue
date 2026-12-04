"""Names and addresses are stored in Title Case (utils.smart_title), on save, inline edit, quick-add and via the clean-up script."""
import types
from datetime import date

import pytest
from sqlmodel import Session, SQLModel, create_engine, select

from clinic_app.models import Patient
from clinic_app.spec import F
from clinic_app.states.crud import CrudMixin
from clinic_app.states.people import PatientState, PharmacyState, PhysicianState
from clinic_app.states.pharmacy import SupplierState
from clinic_app.tenancy import use_clinic
from clinic_app.utils import smart_title


@pytest.mark.parametrize("raw,mode,want", [
    ("juan dela cruz", "name", "Juan Dela Cruz"), ("MARIA SANTOS-REYES", "name", "Maria Santos-Reyes"), ("o'brien", "name", "O'Brien"),
    ("mary's", "name", "Mary's"), ("john smith jr.", "name", "John Smith Jr."), ("henry viii", "name", "Henry VIII"),
    ("McDonald", "name", "McDonald"), ("DeLeon", "name", "DeLeon"), ("  ana    lyn ", "name", "Ana Lyn"), ("", "name", ""),
    ("blk 5 lot 12a, brgy. san jose,liloan, cebu", "address", "Blk 5 Lot 12A, Brgy. San Jose, Liloan, Cebu"),
    ("123 MAIN ST. ncr manila", "address", "123 Main St. NCR Manila"), ("3rd floor, bldg of the sun", "address", "3rd Floor, Bldg of the Sun"),
    ("las piñas", "address", "Las Piñas"), ("LAS PIÑAS CITY", "address", "Las Piñas City"), ("josé muñoz", "name", "José Muñoz"),
    ("Ground Fl., Medical Arcade, QC", "address", "Ground Fl., Medical Arcade, QC"), ("12 shaw blvd., mandaluyong BF homes", "address", "12 Shaw Blvd., Mandaluyong BF Homes"),
    ("MEDICAL ARCADE QC", "address", "Medical Arcade QC"), ("d’angelo", "name", "D’Angelo"),
    ("Daga-as", "name", "Daga-as"), ("daga-as", "name", "Daga-As"), ("Las Piñas", "address", "Las Piñas"),
    ("purok 4 near the church", "address", "Purok 4 near the Church"), ("unit 3b,\ntower one", "address", "Unit 3B,\nTower One"),
])
def test_smart_title(raw, mode, want):
    assert smart_title(raw, mode) == want
    assert smart_title(want, mode) == want  # idempotent: saving an already formatted value changes nothing


def test_only_person_names_and_addresses_are_tagged():
    tagged = {(st.CFG.singular, f.key): f.title for st in (PatientState, PhysicianState, PharmacyState, SupplierState) for f in st.CFG.fields if f.title}
    assert tagged == {("Patient", "first_name"): "name", ("Patient", "middle_name"): "name", ("Patient", "last_name"): "name", ("Patient", "address"): "address",
                      ("Physician", "first_name"): "name", ("Physician", "middle_name"): "name", ("Physician", "last_name"): "name",
                      ("Pharmacy", "contact_person"): "name", ("Pharmacy", "address"): "address",
                      ("Supplier", "contact_person"): "name", ("Supplier", "address"): "address"}  # service / drug / plan names are NOT touched


def test_blur_handler_formats_the_form_value():
    st = types.SimpleNamespace(CFG=PatientState.CFG, form={"first_name": "maria clara", "address": "blk 1, brgy uno", "phone": "x"})
    PatientState.normalize_field.fn(st, "first_name")
    PatientState.normalize_field.fn(st, "address")
    PatientState.normalize_field.fn(st, "phone")  # not a title field: untouched
    assert st.form == {"first_name": "Maria Clara", "address": "Blk 1, Brgy Uno", "phone": "x"}


def test_quick_add_blur_handler():
    st = types.SimpleNamespace(qp={"first_name": "ana", "address": "purok 2", "phone": "0917"})
    for k in ("first_name", "address", "phone"):
        PatientState.qp_norm.fn(st, k)
    assert st.qp == {"first_name": "Ana", "address": "Purok 2", "phone": "0917"}


def test_inline_edit_path_formats_before_saving():
    eng = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(eng)
    with use_clinic("default"), Session(eng) as s:
        s.add(Patient(code="P001", first_name="Ana", last_name="Cruz", dob=date(1990, 1, 1), gender="Female", phone="09171234567", address="Old Road"))
        s.commit()
        st = types.SimpleNamespace(CFG=PatientState.CFG, _after_save=lambda *a: None, _audit=lambda *a: None)
        st._validate_extra = lambda s_, d, e: {}
        err = CrudMixin._apply_record(st, s, "nina", "P001", {"address": "BLK 4 LOT 2, brgy poblacion", "last_name": "dela cruz"})
        s.commit()
        p = s.exec(select(Patient)).first()
        assert err == "" and p.address == "Blk 4 Lot 2, Brgy Poblacion" and p.last_name == "Dela Cruz"


def test_cleanup_script_dry_run_then_apply():
    from sqlalchemy import text
    from scripts.normalize_case import run
    eng = create_engine("sqlite:///:memory:")
    SQLModel.metadata.create_all(eng)
    with use_clinic("default"), Session(eng) as s:
        for code, f, l, a in (("P001", "x", "x", "x"), ("P002", "Ana", "McDonald", "Purok 1")):
            s.add(Patient(code=code, first_name=f, last_name=l, dob=date(1990, 1, 1), gender="Male", phone="09171234567", address=a))
        s.commit()
    with eng.begin() as c:  # as saved by the old app (no automatic Title Case)
        c.execute(text("UPDATE patient SET first_name='juan', last_name='DELA CRUZ', address='blk 5 lot 12a, brgy uno' WHERE code='P001'"))
    dry = run(eng, apply=False)
    assert {(t, col) for t, _, col, _, _ in dry} == {("patient", "first_name"), ("patient", "last_name"), ("patient", "address")}
    with eng.connect() as c:
        assert c.execute(text("SELECT first_name FROM patient WHERE code='P001'")).scalar() == "juan"  # dry run wrote nothing
    assert len(run(eng, apply=True)) == 3
    with eng.connect() as c:
        row = c.execute(text("SELECT first_name, last_name, address FROM patient WHERE code='P001'")).one()
        assert tuple(row) == ("Juan", "Dela Cruz", "Blk 5 Lot 12A, Brgy Uno")
    assert run(eng, apply=True) == []  # idempotent


# ---- live (as-you-type) Title Case ----
from clinic_app.utils import live_title  # noqa: E402


def test_live_title_first_letter_and_finished_words():
    assert live_title("juan", "name") == "Juan"
    assert live_title("juan dela c", "name") == "Juan Dela C"
    assert live_title("blk 5 lot 12a, brgy san jose near the p", "address") == "Blk 5 Lot 12A, Brgy San Jose near the P"


def test_live_title_keeps_length_spacing_and_hyphen():
    assert live_title("maria ", "name") == "Maria "
    assert live_title("daga-as", "name") == "Daga-as"
    assert live_title("JUAN", "name") == "JUAN"  # caps lock: nothing lowercased mid-typing, blur/save fix it
    assert live_title("", "name") == ""


def test_live_title_every_prefix_is_length_preserving_and_stable():
    for t in ["juan dela cruz", "blk 5 lot 12a, brgy san jose", "mcdonald de leon"]:
        for i in range(1, len(t) + 1):
            o = live_title(t[:i], "address")
            assert len(o) == i and live_title(o, "address") == o
