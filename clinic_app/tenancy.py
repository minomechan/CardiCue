# Copyright (c) 2026 Frances Angelica V. Tomales. All rights reserved.
# This source code is for educational/portfolio use only.
# Commercial use is strictly prohibited without written permission.
"""Multi-tenancy: every clinic's rows are isolated by `clinic_id`, enforced centrally in the ORM (safe by default).

* `TenantBase` is a mixin that adds `clinic_id` to a table; `code` is unique per clinic (see `tenant_args`).
* The active clinic lives in a ContextVar (`use_clinic` / `set_clinic`). A SQLAlchemy `do_orm_execute` hook adds
  `clinic_id = <active>` to EVERY select / update / delete on tenant tables, so no query can read or change another clinic's data.
  With no active clinic the filter matches nothing (fail closed) and inserts are refused.
* New rows get the active clinic stamped in `before_flush`; writing a row that carries a different clinic_id raises.
* Global (non-tenant) tables: Clinic, Role, User, AuthSession. User.clinic_id says which clinic a login belongs to.
"""
import contextvars
from contextlib import contextmanager

from sqlalchemy import UniqueConstraint, event
from sqlalchemy.orm import Session as _Session, with_loader_criteria
from sqlmodel import Field, SQLModel

DEFAULT_CLINIC = "default"
_clinic: contextvars.ContextVar = contextvars.ContextVar("clinic_id", default=None)
_NOBODY = "__no_tenant__"


class TenantBase(SQLModel):
    clinic_id: str = Field(default="", index=True, max_length=40)


def tenant_args(*extra):
    """`__table_args__` for tenant tables: unique (clinic_id, code) instead of globally unique codes."""
    return (UniqueConstraint("clinic_id", "code", name=None), *extra)


def current_clinic() -> str | None:
    return _clinic.get()


def set_clinic(cid: str | None):
    return _clinic.set(cid or None)


@contextmanager
def use_clinic(cid: str):
    tok = _clinic.set(cid)
    try:
        yield
    finally:
        _clinic.reset(tok)


_MODELS: list = []


def _tenant_models() -> list:
    """Every mapped class that carries clinic_id (resolved lazily: models import this module first)."""
    if not _MODELS:
        _MODELS.extend(mp.class_ for mp in SQLModel._sa_registry.mappers if issubclass(mp.class_, TenantBase))
    return _MODELS


@event.listens_for(_Session, "do_orm_execute")
def _scope_to_clinic(state):
    if state.is_column_load or state.is_relationship_load:
        return
    cid = _clinic.get() or _NOBODY
    state.statement = state.statement.options(*[
        with_loader_criteria(model, lambda cls: cls.clinic_id == cid, include_aliases=True) for model in _tenant_models()])


@event.listens_for(_Session, "before_flush")
def _stamp_clinic(session, flush_context, instances):
    cid = _clinic.get()
    for obj in list(session.new) + list(session.dirty):
        if not isinstance(obj, TenantBase):
            continue
        if not cid:
            raise PermissionError("No active clinic: refusing to write tenant data")
        if not obj.clinic_id:
            obj.clinic_id = cid
        elif obj.clinic_id != cid:
            raise PermissionError(f"Cross-clinic write blocked ({obj.clinic_id!r} vs active {cid!r})")
