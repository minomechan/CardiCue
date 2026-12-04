# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""Declarative module configuration: form fields (F), table columns (C) and module settings."""
from dataclasses import dataclass, field
from typing import Any


@dataclass
class F:
    """A form field."""
    key: str
    label: str
    kind: str = "text"  # text|email|tel|date|time|number|select|ref|textarea|days
    required: bool = False
    options: list = field(default_factory=list)
    placeholder: str = ""
    full: bool = False  # span both columns
    dtype: str = "str"  # str|int|float  (type stored in DB)
    default: str = ""
    ref: str = ""  # patient|physician|appointment|consultation|pharmacy|medication
    depends: str = ""  # form key (patient ref) used to narrow this ref's options
    maxlen: int = 120
    min: float | None = None
    max: float | None = None
    hide_in_view: bool = False
    nullable: bool = False  # blank numeric input is stored as NULL instead of 0
    bulk: bool | None = None  # allow in "Edit selected"; None = auto (select / date / time / number fields)
    title: str = ""  # "name" | "address": stored in Title Case (utils.smart_title), re-formatted when the field loses focus and again on save
    note_var: str = ""  # state var holding an inline note shown under this field (e.g. VitalsState.height_note)


@dataclass
class C:
    """A table column."""
    key: str
    label: str
    kind: str = "text"  # text|badge|bold|appt (clickable visit type -> opens the linked appointment)
    sortable: bool = True
    sort_key: str = ""  # raw key used for sorting (defaults to key)
    align: str = ""  # "right" for money / numeric columns
    fmt: str = ""  # "money" | "stamp" | "phone" -> display / export formatting


@dataclass
class QA:
    """Quick action: jump to another module's *add* form with fields pre-filled from the current row.

    `params` maps target-form field key -> key of the current row (e.g. {"patient_code": "code"}).
    """
    label: str
    icon: str
    route: str
    params: dict = field(default_factory=dict)
    page: bool = False  # True: navigate to the page (params become the query string); False: open the add form as a popup


@dataclass
class ModuleCfg:
    model: Any
    prefix: str
    singular: str
    plural: str
    route: str
    icon: str
    subtitle: str
    fields: list
    cols: list
    width: int = 3
    search_placeholder: str = "Search..."
    filter_key: str = ""
    filter_all: str = "All"
    filter_options: list = field(default_factory=list)
    filter2_key: str = ""  # optional second dropdown filter; options are the distinct values of that row key (e.g. supplier)
    filter2_all: str = "All"
    page_title: str = ""  # overrides the default "<Singular> Records" page heading
    noun: str = ""  # plural noun for the footer count ("items"); defaults to plural.lower()
    noun_one: str = ""  # singular noun for the footer count
    default_sort: str = "code"
    default_desc: bool = False
    readonly: bool = False
    schedule_view: bool = False  # offers a weekly availability grid (List | Schedule toggle)
    add_label: str = ""
    helper_text: str = ""
    id_hint: str = ""
    search_keys: list = field(default_factory=list)
    quick_actions: list = field(default_factory=list)  # list[QA] shown in each row's "more" menu
    history_title: str = "Visit & activity history"  # heading of the feed in the detail popup
    form_switch: list = field(default_factory=list)  # [(label, icon, route, [field keys to carry])]: sibling forms recorded together (Vitals <-> Allergies)
    view_actions: list = field(default_factory=list)  # list[QA] shown as buttons in the record's detail popup
    status_severity: dict = field(default_factory=dict)  # per-module badge colour overrides, e.g. {"Pending": "red"}
    status_key: str = ""  # select field offered as "Set status" in the row menu (and in the calendar)
    cal_date: str = ""  # enables Calendar mode: row key holding the ISO date ...
    cal_time: str = ""  # ... raw HH:MM sort key
    cal_time_disp: str = ""  # ... display time
    cal_label: str = ""  # ... main text of a calendar entry
    cal_sub: str = ""  # ... secondary text of an agenda entry
    cal_staff_key: str = ""  # row key of the person columns/filters are grouped by (e.g. physician_code)
    cal_staff_label: str = ""  # row key with that person's display name
    cal_type_key: str = ""  # row key of the event type (e.g. visit_type)
    cal_book_route: str = ""  # where an empty slot / "Add" button leads (default: this module's /new form)
    cal_date_param: str = ""  # query-param names used when pre-filling that form (default: cal_date / cal_time)
    cal_time_param: str = ""
    cal_staff_param: str = ""  # query param for the single visible staff member (default: cal_staff_key)
    cal_add_label: str = ""  # label of the calendar's primary button (default: "Add <singular>")
    phys_derived: str = ""  # row key holding a physician code computed in _decorate (enables the Physician filter without a physician field)
    cal_desc_key: str = ""  # row key shown as plain text on each calendar block (e.g. visit type); "" = use cal_sub
    cal_type_label: str = "Types"  # heading of the type filter list in the calendar side panel
    cal_color_fixed: bool = False  # True: entries are always coloured by staff member (type/specialty is shown as text, not colour)
    cal_wave: int = 1  # patients one staff member can take in the same hour (wave scheduling); 1 = classic one-at-a-time
    cal_clash: bool = True  # flag overlapping entries of the same staff member as double-booked
    cal_meta_key: str = ""  # row key shown as a second line on each calendar block (e.g. patient date of birth)
    cal_hour_px: int = 64  # height of one hour on the day/week grid (taller = room for 3-line blocks)
    cal_duration: int = 30  # minutes an entry occupies on the time grid (the data has no end time)
    cal_start_hour: int = 7  # first hour row of the day/week grid
    cal_end_hour: int = 20  # last hour row (exclusive)
