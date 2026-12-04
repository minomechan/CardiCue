"""Patient search: name, date of birth in any common notation, and contact number (clinic_app.lookups.sx_match)."""
from datetime import date

import pytest

from clinic_app.lookups import patient_sx, sx_match

SX = patient_sx("Angela Grace Bautista", date(1999, 8, 21), "09171234567")


@pytest.mark.parametrize("q", [
    "angela", "bautista", "grace bau",                                   # name
    "08/21/1999", "8/21/1999", "8/21/99", "21/08/1999", "08-21-1999",    # numeric birth dates
    "1999-08-21", "august 21, 1999", "aug 21 1999", "21 august 1999",    # other notations
    "08/21", "8-21",                                                     # month/day only
    "09171234567", "0917", "917 123", "+63 917 123 4567", "1234567",     # contact number, any prefix style
])
def test_matches(q):
    assert sx_match(q, "c001 flu", SX)


@pytest.mark.parametrize("q", ["05/05/1999", "08/22/1999", "zzz", "09990000000", "1999-08-22"])
def test_no_false_hits(q):
    assert not sx_match(q, "c001 flu", SX)


def test_row_text_still_matches_without_patient_data():
    assert sx_match("flu", "c001 flu", None)
    assert not sx_match("08/21/1999", "c001 flu", None)


@pytest.mark.parametrize("q", ["08/21/1999", "8/21/1999", "21/08/1999", "1999-08-21", "august 21, 1999", "Aug 21 1999", "21 August 1999", "21st aug 1999"])
def test_dob_candidates_cover_every_notation(q):
    from clinic_app.lookups import dob_candidates
    assert date(1999, 8, 21) in dob_candidates(q)


@pytest.mark.parametrize("q", ["angela", "0917", "08/21", "", "13/45/1999", "foo 21 1999"])
def test_dob_candidates_ignores_non_dates(q):
    from clinic_app.lookups import dob_candidates
    assert dob_candidates(q) == []
