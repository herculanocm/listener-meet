"""Parser RFC 5545 (.ics) e leitor HTTPS/local para eventos de agenda do dia (F6.18)."""
from __future__ import annotations

import re
import urllib.request
from datetime import date, datetime, time, timedelta, tzinfo
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .models import MAX_IMPORT_BYTES, CalendarAttendee, CalendarEvent

_WIN_TZ_MAP: dict[str, str] = {
    "E. South America Standard Time": "America/Sao_Paulo",
    "SA Eastern Standard Time": "America/Fortaleza",
    "Argentina Standard Time": "America/Argentina/Buenos_Aires",
    "UTC": "UTC",
    "Coordinated Universal Time": "UTC",
    "GMT Standard Time": "Europe/London",
    "W. Europe Standard Time": "Europe/Berlin",
    "Romance Standard Time": "Europe/Paris",
    "Eastern Standard Time": "America/New_York",
    "Central Standard Time": "America/Chicago",
    "Mountain Standard Time": "America/Denver",
    "Pacific Standard Time": "America/Los_Angeles",
}
_ICS_WEEKDAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
_DUR_RE = re.compile(r"^P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?$", re.IGNORECASE)


def validate_ics_url(url: str, *, allow_local_http: bool = False) -> str:
    clean = url.strip()
    parts = urlsplit(clean)
    host = (parts.hostname or "").lower()
    if parts.scheme == "https" and parts.netloc:
        return clean
    if allow_local_http and parts.scheme == "http" and host in {"127.0.0.1", "localhost", "::1"}:
        return clean
    raise ValueError("URL do calendário (.ics) deve usar https://")


def _unescape_ics(text: str) -> str:
    return (
        text.replace("\\n", " ")
        .replace("\\N", " ")
        .replace("\\,", ",")
        .replace("\\;", ";")
        .replace("\\\\", "\\")
        .strip()
    )


def _resolve_tz(tzid: str, fallback: tzinfo) -> tzinfo:
    if not tzid:
        return fallback
    mapped = _WIN_TZ_MAP.get(tzid.strip().strip('"'), tzid.strip().strip('"'))
    try:
        return ZoneInfo(mapped)
    except ZoneInfoNotFoundError:
        return fallback


def _parse_ics_dt(raw: str, params: dict[str, str], local_tz: tzinfo) -> tuple[datetime, bool]:
    val = raw.strip()
    if len(val) == 8 and val.isdigit():
        d = date(int(val[0:4]), int(val[4:6]), int(val[6:8]))
        return datetime.combine(d, time.min, tzinfo=local_tz), True
    is_utc = val.endswith("Z")
    core = val[:-1] if is_utc else val
    tz = ZoneInfo("UTC") if is_utc else _resolve_tz(params.get("TZID", ""), local_tz)
    return datetime.strptime(core, "%Y%m%dT%H%M%S").replace(tzinfo=tz).astimezone(local_tz), False


def _parse_duration(raw: str) -> timedelta | None:
    m = _DUR_RE.match(raw.strip())
    if not m:
        return None
    days, hours, mins, secs = (int(g or 0) for g in m.groups())
    return timedelta(days=days, hours=hours, minutes=mins, seconds=secs)


def _parse_prop_line(line: str) -> tuple[str, dict[str, str], str] | None:
    if ":" not in line:
        return None
    head, value = line.split(":", 1)
    parts = head.split(";")
    name = parts[0].strip().upper()
    params: dict[str, str] = {}
    for raw_p in parts[1:]:
        if "=" in raw_p:
            k, v = raw_p.split("=", 1)
            params[k.strip().upper()] = v.strip().strip('"')
    return name, params, value


def _split_vevents(raw_text: str) -> list[list[str]]:
    unfolded = re.sub(r"\r?\n[ \t]", "", raw_text)
    events: list[list[str]] = []
    cur: list[str] | None = None
    in_alarm = False
    for line in unfolded.splitlines():
        up = line.strip().upper()
        if up == "BEGIN:VEVENT":
            cur, in_alarm = [], False
        elif up == "END:VEVENT" and cur is not None:
            events.append(cur)
            cur = None
        elif cur is not None:
            if up == "BEGIN:VALARM":
                in_alarm = True
            elif up == "END:VALARM":
                in_alarm = False
            elif not in_alarm and line.strip():
                cur.append(line)
    return events


def _rrule_matches_day(rrule: str, start_dt: datetime, day_local: date, exdates: set[date]) -> bool:
    if day_local in exdates or day_local < start_dt.date():
        return False
    parts = dict(item.split("=", 1) for item in rrule.split(";") if "=" in item)
    freq = parts.get("FREQ", "").upper()
    interval = max(1, int(parts.get("INTERVAL", "1") or "1"))
    if "UNTIL" in parts:
        until_dt, _ = _parse_ics_dt(parts["UNTIL"], {}, start_dt.tzinfo or ZoneInfo("UTC"))
        if day_local > until_dt.date():
            return False
    count_limit = int(parts["COUNT"]) if parts.get("COUNT", "").isdigit() else None
    if freq == "DAILY":
        delta = (day_local - start_dt.date()).days
        if delta % interval != 0:
            return False
        return count_limit is None or (delta // interval) < count_limit
    if freq == "WEEKLY":
        days = {d.strip().upper() for d in parts.get("BYDAY", "").split(",") if d.strip()}
        if not days:
            days = {_ICS_WEEKDAYS[start_dt.weekday()]}
        if _ICS_WEEKDAYS[day_local.weekday()] not in days:
            return False
        start_mon = start_dt.date() - timedelta(days=start_dt.weekday())
        target_mon = day_local - timedelta(days=day_local.weekday())
        weeks = (target_mon - start_mon).days // 7
        if weeks % interval != 0:
            return False
        if count_limit is None:
            return True
        hits = 0
        cur = start_dt.date()
        while cur <= day_local and hits <= count_limit:
            w = ((cur - timedelta(days=cur.weekday())) - start_mon).days // 7
            if w % interval == 0 and _ICS_WEEKDAYS[cur.weekday()] in days:
                hits += 1
            cur += timedelta(days=1)
        return hits <= count_limit
    if freq == "MONTHLY":
        months = (day_local.year - start_dt.year) * 12 + (day_local.month - start_dt.month)
        if day_local.day != start_dt.day or months < 0 or months % interval != 0:
            return False
        return count_limit is None or (months // interval) < count_limit
    return False


def _parse_vevent_fields(
    lines: list[str], local_tz: tzinfo
) -> tuple[dict[str, tuple[dict[str, str], str]], list[CalendarAttendee], set[date]]:
    props: dict[str, tuple[dict[str, str], str]] = {}
    attendees: list[CalendarAttendee] = []
    exdates: set[date] = set()
    for line in lines:
        parsed = _parse_prop_line(line)
        if parsed is None:
            continue
        name, params, value = parsed
        if name == "ATTENDEE":
            email = value.removeprefix("mailto:").removeprefix("MAILTO:").strip()
            att_name = _unescape_ics(params.get("CN", ""))
            if email or att_name:
                attendees.append(CalendarAttendee(name=att_name, email=email))
        elif name == "EXDATE":
            for item in value.split(","):
                if item.strip():
                    ex_dt, _ = _parse_ics_dt(item, params, local_tz)
                    exdates.add(ex_dt.date())
        else:
            props[name] = (params, value)
    return props, attendees, exdates


def _build_vevent(lines: list[str], day_local: date, local_tz: tzinfo, source: str) -> CalendarEvent | None:
    props, attendees, exdates = _parse_vevent_fields(lines, local_tz)
    if props.get("STATUS", ({}, ""))[1].strip().upper() == "CANCELLED" or "DTSTART" not in props:
        return None
    start_dt, all_day = _parse_ics_dt(props["DTSTART"][1], props["DTSTART"][0], local_tz)
    if "DTEND" in props:
        end_dt, _ = _parse_ics_dt(props["DTEND"][1], props["DTEND"][0], local_tz)
    elif "DURATION" in props and (dur := _parse_duration(props["DURATION"][1])) is not None:
        end_dt = start_dt + dur
    else:
        end_dt = start_dt + (timedelta(days=1) if all_day else timedelta(minutes=30))
    span = max(timedelta(minutes=1), end_dt - start_dt)

    if "RRULE" in props:
        if not _rrule_matches_day(props["RRULE"][1], start_dt, day_local, exdates):
            return None
        occ_start = datetime.combine(day_local, start_dt.timetz())
        occ_end = occ_start + span
    elif start_dt.date() != day_local:
        return None
    else:
        occ_start, occ_end = start_dt, end_dt

    summary = _unescape_ics(props.get("SUMMARY", ({}, ""))[1])
    if not summary:
        return None
    return CalendarEvent(
        title=summary,
        start_at=occ_start.isoformat(),
        end_at=occ_end.isoformat(),
        attendees=tuple(attendees),
        source=source,
        is_online="teams.microsoft.com" in props.get("LOCATION", ({}, ""))[1].lower()
        or "teams.microsoft.com" in props.get("DESCRIPTION", ({}, ""))[1].lower(),
    )


def parse_ics_events(raw_text: str, day_local: date, local_tz: tzinfo, *, source: str = "ics") -> list[CalendarEvent]:
    """Extrai os eventos de `day_local` a partir de texto RFC 5545."""
    out: list[CalendarEvent] = []
    for block in _split_vevents(raw_text):
        ev = _build_vevent(block, day_local, local_tz, source)
        if ev is not None:
            out.append(ev)
    out.sort(key=lambda e: e.start_at)
    return out


def fetch_ics_events(
    url_or_path: str,
    day_local: date,
    local_tz: tzinfo,
    *,
    timeout_s: float = 8.0,
    allow_local_http: bool = False,
) -> list[CalendarEvent]:
    """Lê feed `.ics` via HTTPS (ou arquivo local) respeitando teto de 5 MB."""
    clean = url_or_path.strip()
    if not clean:
        return []
    if clean.startswith(("http://", "https://")):
        valid = validate_ics_url(clean, allow_local_http=allow_local_http)
        req = urllib.request.Request(valid, headers={"User-Agent": "listener-meet"})  # noqa: S310
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:  # noqa: S310
            raw = resp.read(MAX_IMPORT_BYTES + 1)
    else:
        p = Path(clean)
        if not p.is_file():
            raise FileNotFoundError("arquivo .ics não encontrado")
        if p.stat().st_size > MAX_IMPORT_BYTES:
            raise ValueError("arquivo .ics excede o limite de 5 MB")
        raw = p.read_bytes()
    if len(raw) > MAX_IMPORT_BYTES:
        raise ValueError("calendário .ics excede o limite de 5 MB")
    return parse_ics_events(raw.decode("utf-8-sig", errors="replace"), day_local, local_tz)
