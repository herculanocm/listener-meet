"""Importação local de contatos (CSV, vCard) e leitura de JSON gerado pelo Power Automate (F6.18)."""
from __future__ import annotations

import csv
import io
import json
import re
from collections.abc import Mapping
from datetime import date, datetime, timedelta, tzinfo
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from .models import MAX_IMPORT_BYTES, CalendarAttendee, CalendarEvent, ExternalContact

POWER_AUTOMATE_TEMPLATE = json.dumps(
    {
        "contacts": [
            {
                "displayName": "Ana Souza",
                "mail": "ana.souza@empresa.com",
                "jobTitle": "Gerente de Produto",
                "companyName": "Empresa SA",
            }
        ],
        "events": [
            {
                "subject": "Alinhamento semanal",
                "start": "2026-12-10T10:00:00-03:00",
                "end": "2026-12-10T10:45:00-03:00",
                "attendees": [{"name": "Ana Souza", "email": "ana.souza@empresa.com"}],
            }
        ],
    },
    ensure_ascii=False,
    indent=2,
)

_NAME_COLS = ("name", "nome", "nome completo", "displayname", "display name", "givenname", "fn")
_EMAIL_COLS = ("email", "e-mail", "mail", "userprincipalname", "emailaddress", "email address", "e-mail address", "address")
_ROLE_COLS = ("role", "cargo", "jobtitle", "job title", "title", "titulo", "título", "department", "departamento")
_COMPANY_COLS = ("company", "empresa", "companyname", "company name", "organization", "org", "departamento", "department")


def _decode_text(raw_bytes: bytes) -> str:
    for enc in ("utf-8-sig", "latin-1"):
        try:
            return raw_bytes.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw_bytes.decode("utf-8", errors="replace")


def _pick_col(row: Mapping[str, str], aliases: tuple[str, ...]) -> str:
    lowered = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}
    for key in aliases:
        if val := lowered.get(key):
            return val
    return ""


def parse_contacts_csv(raw_bytes: bytes) -> list[ExternalContact]:
    text = _decode_text(raw_bytes)
    first_line = text.splitlines()[0] if text.splitlines() else ""
    delimiter = ";" if first_line.count(";") > first_line.count(",") else ","
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    out: list[ExternalContact] = []
    for row in reader:
        name = _pick_col(row, _NAME_COLS)
        email = _pick_col(row, _EMAIL_COLS)
        if not name and not email:
            continue
        out.append(
            ExternalContact(
                name=name or email.split("@", 1)[0],
                email=email,
                role=_pick_col(row, _ROLE_COLS),
                company=_pick_col(row, _COMPANY_COLS),
                source="csv",
            )
        )
    return out


def parse_contacts_vcard(raw_bytes: bytes) -> list[ExternalContact]:
    unfolded = re.sub(r"\r?\n[ \t]", "", _decode_text(raw_bytes))
    out: list[ExternalContact] = []
    cur: dict[str, str] | None = None
    for raw_line in unfolded.splitlines():
        line = raw_line.strip()
        up = line.upper()
        if up == "BEGIN:VCARD":
            cur = {"name": "", "email": "", "role": "", "company": ""}
        elif up == "END:VCARD" and cur is not None:
            if cur["name"] or cur["email"]:
                out.append(ExternalContact(cur["name"] or cur["email"], cur["email"], cur["role"], cur["company"], "vcf"))
            cur = None
        elif cur is not None and ":" in line:
            key, val = line.split(":", 1)
            prop = key.split(";", 1)[0].strip().upper()
            clean = val.strip()
            if prop == "FN" and clean:
                cur["name"] = clean
            elif prop == "EMAIL" and clean and not cur["email"]:
                cur["email"] = clean
            elif prop == "TITLE" and clean:
                cur["role"] = clean
            elif prop == "ORG" and clean:
                cur["company"] = clean.split(";", 1)[0].strip()
    return out


def _contact_from_dict(obj: Mapping[str, Any], source: str) -> ExternalContact | None:
    norm = {str(k).strip().lower(): v for k, v in obj.items()}
    name = str(norm.get("displayname") or norm.get("name") or norm.get("nome") or "").strip()
    email = str(norm.get("mail") or norm.get("email") or norm.get("userprincipalname") or "").strip()
    if not email and isinstance(norm.get("scoredemailaddresses"), list) and norm["scoredemailaddresses"]:
        first = norm["scoredemailaddresses"][0]
        if isinstance(first, Mapping):
            email = str(first.get("address") or "").strip()
    if not name and not email:
        return None
    role = str(norm.get("jobtitle") or norm.get("role") or norm.get("cargo") or norm.get("department") or "").strip()
    company = str(norm.get("companyname") or norm.get("company") or norm.get("empresa") or "").strip()
    return ExternalContact(name=name or email.split("@", 1)[0], email=email, role=role, company=company, source=source)


def _parse_iso_dt(raw: Any, local_tz: tzinfo) -> datetime | None:
    if isinstance(raw, Mapping):
        dt_str = str(raw.get("dateTime") or raw.get("datetime") or "").strip()
        tz_str = str(raw.get("timeZone") or "").strip()
        if not dt_str:
            return None
        parsed = datetime.fromisoformat(dt_str.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            tz = ZoneInfo("UTC") if tz_str.upper() == "UTC" else local_tz
            parsed = parsed.replace(tzinfo=tz)
        return parsed.astimezone(local_tz)
    text = str(raw or "").strip()
    if not text:
        return None
    parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return (parsed.replace(tzinfo=local_tz) if parsed.tzinfo is None else parsed).astimezone(local_tz)


def _event_from_dict(obj: Mapping[str, Any], day_local: date, local_tz: tzinfo) -> CalendarEvent | None:
    title = str(obj.get("subject") or obj.get("title") or "").strip()
    start_dt = _parse_iso_dt(obj.get("start") or obj.get("start_at"), local_tz)
    if not title or start_dt is None or start_dt.date() != day_local:
        return None
    end_dt = _parse_iso_dt(obj.get("end") or obj.get("end_at"), local_tz) or (start_dt + timedelta(minutes=30))
    raw_att = obj.get("attendees") or obj.get("requiredAttendees") or []
    attendees: list[CalendarAttendee] = []
    if isinstance(raw_att, list):
        for item in raw_att:
            if isinstance(item, str) and item.strip():
                attendees.append(CalendarAttendee(email=item.strip()) if "@" in item else CalendarAttendee(name=item.strip()))
            elif isinstance(item, Mapping):
                raw_ea = item.get("emailAddress")
                ea: Mapping[str, Any] = raw_ea if isinstance(raw_ea, Mapping) else item
                name = str(ea.get("name") or item.get("name") or "").strip()
                email = str(ea.get("address") or ea.get("email") or "").strip()
                if name or email:
                    attendees.append(CalendarAttendee(name=name, email=email))
    return CalendarEvent(title=title, start_at=start_dt.isoformat(), end_at=end_dt.isoformat(),
                         attendees=tuple(attendees), source="local_json", is_online=bool(obj.get("isOnlineMeeting")))


def parse_contacts_and_events_json(
    raw_bytes: bytes, day_local: date, local_tz: tzinfo, *, source: str = "local_json"
) -> tuple[list[ExternalContact], list[CalendarEvent]]:
    data = json.loads(_decode_text(raw_bytes))
    raw_contacts = data if isinstance(data, list) else data.get("contacts", []) if isinstance(data, Mapping) else []
    raw_events = data.get("events", []) if isinstance(data, Mapping) else []
    contacts = [c for item in raw_contacts if isinstance(item, Mapping) and (c := _contact_from_dict(item, source))]
    events = [ev for item in raw_events if isinstance(item, Mapping) and (ev := _event_from_dict(item, day_local, local_tz))]
    events.sort(key=lambda e: e.start_at)
    return contacts, events


def parse_contacts_file(filename: str, raw_bytes: bytes) -> list[ExternalContact]:
    if len(raw_bytes) > MAX_IMPORT_BYTES:
        raise ValueError("arquivo excede o limite de 5 MB")
    ext = Path(filename).suffix.lower()
    if ext == ".csv":
        return parse_contacts_csv(raw_bytes)
    if ext in {".vcf", ".vcard"}:
        return parse_contacts_vcard(raw_bytes)
    if ext == ".json":
        contacts, _events = parse_contacts_and_events_json(raw_bytes, datetime.now(ZoneInfo("UTC")).date(), ZoneInfo("UTC"), source="json")
        return contacts
    raise ValueError("formato não suportado: use .csv, .vcf ou .json")


def load_local_json(path_str: str, day_local: date, local_tz: tzinfo) -> tuple[list[ExternalContact], list[CalendarEvent]]:
    clean = path_str.strip()
    if not clean:
        return [], []
    p = Path(clean)
    if not p.is_file():
        raise FileNotFoundError("arquivo JSON local não encontrado")
    if p.stat().st_size > MAX_IMPORT_BYTES:
        raise ValueError("arquivo JSON local excede o limite de 5 MB")
    return parse_contacts_and_events_json(p.read_bytes(), day_local, local_tz, source="local_json")
