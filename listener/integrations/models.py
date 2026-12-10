"""Modelos de dados puros para contatos externos, eventos de agenda e prévia de sincronização (F6.18)."""
from __future__ import annotations

from dataclasses import dataclass

MAX_IMPORT_BYTES = 5 * 1024 * 1024
SYNC_MODES = frozenset({"existing_and_meetings", "all"})


@dataclass(frozen=True, slots=True)
class ExternalContact:
    name: str
    email: str = ""
    role: str = ""
    company: str = ""
    source: str = ""


@dataclass(frozen=True, slots=True)
class CalendarAttendee:
    name: str = ""
    email: str = ""


@dataclass(frozen=True, slots=True)
class CalendarEvent:
    title: str
    start_at: str
    end_at: str
    attendees: tuple[CalendarAttendee, ...] = ()
    source: str = ""
    is_online: bool = False


@dataclass(frozen=True, slots=True)
class ContactDiff:
    action: str  # "create" | "update" | "unchanged" | "skipped_ambiguous" | "skipped_mode"
    person_id: int | None
    name: str
    email: str
    role: str
    company: str
    changes: dict[str, tuple[str, str]]
    reason: str = ""


@dataclass(frozen=True, slots=True)
class ContactsSyncPreview:
    source: str
    mode: str
    total_input: int
    to_create: list[ContactDiff]
    to_update: list[ContactDiff]
    unchanged: int
    skipped_ambiguous: list[ContactDiff]
    skipped_mode: int
