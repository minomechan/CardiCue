# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""Read-only audit trail."""
from typing import ClassVar

import reflex as rx

from ..models import AuditLog
from ..scope import audit_doctor_context, audit_row_visible
from ..spec import C, ModuleCfg
from .crud import CrudMixin


class AuditState(CrudMixin, rx.State):
    CFG: ClassVar[ModuleCfg] = ModuleCfg(
        model=AuditLog, prefix="", singular="Audit Entry", plural="Audit Entries", route="/audit-log", icon="scroll-text",
        subtitle="Every create, update, delete, sign-in and document download is recorded here for accountability.",
        search_placeholder="Search user, entity, details...", filter_key="action", filter_all="All Actions",
        filter_options=["CREATE", "UPDATE", "DELETE", "LOGIN", "LOGOUT", "DOWNLOAD"], default_sort="timestamp", default_desc=True,
        readonly=True, fields=[],
        cols=[C("timestamp", "When", fmt="stamp"), C("username", "User"), C("action", "Action", "badge"), C("entity", "Entity"),
              C("entity_code", "Record"), C("detail", "Details", "wrap", sortable=False)])

    # RBAC audit #6: doctors / nurses may read the trail, but only what concerns their own work (rule: scope.audit_row_visible, shared with
    # the REST API). The rows cache is shared per clinic, so the viewer filter is applied AFTER it.
    def _load_rows(self, s, ctx):
        role, me = self._actor_role, self._actor_name
        panel, own = audit_doctor_context(s) if role == "doctor" else (frozenset(), frozenset())
        return [r for r in super()._load_rows(s, ctx)
                if audit_row_visible(role, me, r.get("username", ""), r.get("entity", ""), r.get("action", ""),
                                     r.get("patient_code", ""), r.get("entity_code", ""), panel, own)]

    def _decorate(self, row, raw, ctx):
        row["code"] = str(raw["id"])
