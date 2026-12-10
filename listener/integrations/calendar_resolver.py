"""Deduplicação de agenda do dia, seleção do evento atual e resolução contra `people` (F6.18)."""
from __future__ import annotations

import unicodedata
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any

from ..store import Store
from .models import CalendarEvent

_SOURCE_PRIORITY = {"m365": 3, "ics": 2, "local_json": 1}


def _norm_title(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    ascii_like = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    return " ".join(ascii_like.split()).strip().lower()


def _event_key(event: CalendarEvent) -> tuple[str, str]:
    dt = datetime.fromisoformat(event.start_at)
    return (dt.strftime("%Y-%m-%dT%H:%M"), _norm_title(event.title))


def merge_and_dedupe_events(events: Sequence[CalendarEvent]) -> list[CalendarEvent]:
    best: dict[tuple[str, str], CalendarEvent] = {}
    for ev in events:
        key = _event_key(ev)
        prev = best.get(key)
        if prev is None:
            best[key] = ev
            continue
        cur_score = (len(ev.attendees), _SOURCE_PRIORITY.get(ev.source, 0))
        prev_score = (len(prev.attendees), _SOURCE_PRIORITY.get(prev.source, 0))
        if cur_score > prev_score:
            best[key] = ev
    return sorted(best.values(), key=lambda e: e.start_at)


def resolve_event_participants(store: Store, event: CalendarEvent) -> tuple[str, list[int]]:
    """Cruza convidados do evento contra `people` excluindo `is_me` (D-041 / F6.1)."""
    me = store.people.get_me()
    me_email = str((me or {}).get("email") or "").strip().lower()
    me_name = _norm_title(str((me or {}).get("name") or ""))
    names: list[str] = []
    seen_names: set[str] = set()
    ids: set[int] = set()

    for att in event.attendees:
        email = att.email.strip()
        low_email = email.lower()
        norm_att = _norm_title(att.name)
        if (me_email and low_email == me_email) or (not low_email and me_name and norm_att == me_name):
            continue
        matched = store.people.find_by_email(email) if email else None
        if matched is None and att.name.strip():
            by_name = store.people.find_all_by_name(att.name)
            matched = by_name[0] if len(by_name) == 1 else None
        if matched is not None:
            if matched.get("is_me"):
                continue
            ids.add(int(matched["id"]))
            label = str(matched.get("name") or "").strip()
        else:
            label = att.name.strip() or (email.split("@", 1)[0] if email else "")
        key = _norm_title(label)
        if label and key not in seen_names:
            seen_names.add(key)
            names.append(label)
    return ", ".join(names), sorted(ids)


def pick_active_event(events: Sequence[CalendarEvent], now: datetime) -> CalendarEvent | None:
    """Devolve o evento em curso ou nos próximos 15 min (`-15 min..+15 min` em relação ao início/fim)."""
    candidates: list[tuple[float, CalendarEvent]] = []
    window = timedelta(minutes=15)
    for ev in events:
        start = datetime.fromisoformat(ev.start_at)
        end = datetime.fromisoformat(ev.end_at)
        if start - window <= now <= max(end, start + window):
            candidates.append((abs((start - now).total_seconds()), ev))
    if not candidates:
        return None
    candidates.sort(key=lambda pair: pair[0])
    return candidates[0][1]


def serialize_event(store: Store, event: CalendarEvent) -> dict[str, Any]:
    participants_text, expected_ids = resolve_event_participants(store, event)
    return {
        "title": event.title,
        "start_at": event.start_at,
        "end_at": event.end_at,
        "source": event.source,
        "is_online": event.is_online,
        "attendees_count": len(event.attendees),
        "participants_text": participants_text,
        "expected_people_ids": expected_ids,
    }
