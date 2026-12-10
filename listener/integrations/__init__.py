"""F6.18: integrações opcionais somente leitura (Microsoft 365, feed .ics e importação local)."""
from __future__ import annotations

from .models import (
    MAX_IMPORT_BYTES,
    CalendarAttendee,
    CalendarEvent,
    ContactDiff,
    ContactsSyncPreview,
    ExternalContact,
)

__all__ = [
    "MAX_IMPORT_BYTES",
    "CalendarAttendee",
    "CalendarEvent",
    "ContactDiff",
    "ContactsSyncPreview",
    "ExternalContact",
]
