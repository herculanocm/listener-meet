"""Consulta cancelável da F6.28 na thread HTTP da solicitação."""
from __future__ import annotations

import sqlite3
from collections.abc import Callable
from time import monotonic
from typing import TYPE_CHECKING, Any

from ..store.action_radar import valid_date
from ..store.productivity import Selection, report
from .meetings_list import _USER_CLUSTER

if TYPE_CHECKING:
    from ..store import Store


def _selection(query: dict[str, str]) -> Selection:
    start, end = query.get("from"), query.get("to")
    if (start and not valid_date(start)) or (end and not valid_date(end)) or (start and end and start > end):
        raise ValueError("Período inválido.")
    raw = query.get("series_id")
    if raw and (not raw.isdecimal() or not 0 < int(raw) < 2**63):
        raise ValueError("Série inválida.")
    provider, model = query.get("provider"), query.get("model")
    if bool(provider) != bool(model):
        raise ValueError("Informe provedor e modelo juntos.")
    return Selection(int(raw) if raw else None, start, end, (provider, model) if provider and model else None)


def get_productivity(store: Store, query: dict[str, str], is_alive: Callable[[], bool]) -> dict[str, Any] | None:
    selection = _selection(query)
    next_check = 0.0
    cancelled = False

    def stopped() -> bool:
        nonlocal next_check, cancelled
        if monotonic() >= next_check:
            next_check = monotonic() + 0.025
            cancelled = not is_alive()
        return cancelled

    def check() -> None:
        if stopped():
            raise InterruptedError

    with store.core.snapshot() as conn:
        conn.set_progress_handler(stopped, 1000)
        try:
            check()
            return report(store, selection, _USER_CLUSTER, check)
        except (InterruptedError, sqlite3.OperationalError) as exc:
            if not cancelled or (isinstance(exc, sqlite3.Error) and exc.sqlite_errorcode != sqlite3.SQLITE_INTERRUPT):
                raise
            return None
        finally:
            conn.set_progress_handler(None, 0)
