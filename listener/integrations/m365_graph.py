"""Cliente somente leitura da Microsoft Graph API para contatos e agenda do dia (F6.18)."""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, time, timedelta, tzinfo
from typing import Any
from zoneinfo import ZoneInfo

from .models import CalendarAttendee, CalendarEvent, ExternalContact

GRAPH_BASE = "https://graph.microsoft.com/v1.0"
DEFAULT_SCOPES: tuple[str, ...] = ("offline_access", "User.Read", "People.Read", "Calendars.Read")
ORG_USERS_SCOPE = "User.Read.All"


class GraphApiError(RuntimeError):
    def __init__(self, message: str, *, status: int = 0, admin_consent_required: bool = False) -> None:
        super().__init__(message)
        self.status = status
        self.admin_consent_required = admin_consent_required


def _graph_get(url: str, access_token: str, *, headers: dict[str, str] | None = None, timeout_s: float = 10.0) -> dict[str, Any]:
    req_headers = {"Authorization": f"Bearer {access_token}", "Accept": "application/json", **(headers or {})}
    req = urllib.request.Request(url, headers=req_headers, method="GET")  # noqa: S310
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:  # noqa: S310
            return dict(json.loads(resp.read().decode("utf-8")))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        low = body.lower()
        consent = exc.code == 403 or "authorization_requestdenied" in low or "consent" in low
        raise GraphApiError(f"Microsoft Graph recusou a leitura (HTTP {exc.code})", status=exc.code,
                            admin_consent_required=consent) from exc


def fetch_me(access_token: str, *, graph_base: str = GRAPH_BASE) -> dict[str, str]:
    url = f"{graph_base.rstrip('/')}/me?$select=displayName,mail,userPrincipalName,jobTitle"
    data = _graph_get(url, access_token)
    return {
        "name": str(data.get("displayName") or ""),
        "email": str(data.get("mail") or data.get("userPrincipalName") or ""),
        "role": str(data.get("jobTitle") or ""),
    }


def _map_person_item(item: dict[str, Any], source: str) -> ExternalContact | None:
    name = str(item.get("displayName") or "").strip()
    email = str(item.get("mail") or item.get("userPrincipalName") or "").strip()
    scored = item.get("scoredEmailAddresses")
    if not email and isinstance(scored, list) and scored and isinstance(scored[0], dict):
        email = str(scored[0].get("address") or "").strip()
    if not name and not email:
        return None
    role = str(item.get("jobTitle") or item.get("department") or "").strip()
    company = str(item.get("companyName") or "").strip()
    return ExternalContact(name=name or email.split("@", 1)[0], email=email, role=role, company=company, source=source)


def _fetch_paginated(first_url: str, access_token: str, source: str, max_pages: int) -> list[ExternalContact]:
    out: list[ExternalContact] = []
    next_url: str | None = first_url
    pages = 0
    while next_url and pages < max_pages:
        data = _graph_get(next_url, access_token)
        out.extend(c for item in (data.get("value") or []) if isinstance(item, dict) and (c := _map_person_item(item, source)))
        raw_next = data.get("@odata.nextLink")
        next_url = str(raw_next) if isinstance(raw_next, str) and raw_next else None
        pages += 1
    return out


def fetch_people(access_token: str, *, max_pages: int = 10, graph_base: str = GRAPH_BASE) -> list[ExternalContact]:
    url = (
        f"{graph_base.rstrip('/')}/me/people?$top=100"
        "&$select=displayName,scoredEmailAddresses,userPrincipalName,jobTitle,department,companyName"
    )
    return _fetch_paginated(url, access_token, "m365_people", max_pages)


def fetch_org_users(access_token: str, *, max_pages: int = 20, graph_base: str = GRAPH_BASE) -> list[ExternalContact]:
    url = f"{graph_base.rstrip('/')}/users?$top=100&$select=displayName,mail,userPrincipalName,jobTitle,department,companyName"
    return _fetch_paginated(url, access_token, "m365_users", max_pages)


def _parse_graph_dt(raw: Any, local_tz: tzinfo) -> datetime | None:
    if not isinstance(raw, dict):
        return None
    text = str(raw.get("dateTime") or "").strip()
    if not text:
        return None
    parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        tz = ZoneInfo("UTC") if str(raw.get("timeZone") or "").upper() == "UTC" else local_tz
        parsed = parsed.replace(tzinfo=tz)
    return parsed.astimezone(local_tz)


def _map_calendar_item(item: dict[str, Any], local_tz: tzinfo) -> CalendarEvent | None:
    if item.get("isCancelled"):
        return None
    title = str(item.get("subject") or "").strip()
    start_dt = _parse_graph_dt(item.get("start"), local_tz)
    end_dt = _parse_graph_dt(item.get("end"), local_tz)
    if not title or start_dt is None:
        return None
    if end_dt is None:
        end_dt = start_dt + timedelta(minutes=30)
    attendees: list[CalendarAttendee] = []
    for raw_att in item.get("attendees") or []:
        if isinstance(raw_att, dict) and isinstance(raw_att.get("emailAddress"), dict):
            ea = raw_att["emailAddress"]
            name = str(ea.get("name") or "").strip()
            email = str(ea.get("address") or "").strip()
            if name or email:
                attendees.append(CalendarAttendee(name=name, email=email))
    return CalendarEvent(
        title=title,
        start_at=start_dt.isoformat(),
        end_at=end_dt.isoformat(),
        attendees=tuple(attendees),
        source="m365",
        is_online=bool(item.get("isOnlineMeeting")),
    )


def fetch_calendar_day(
    access_token: str,
    day_local: date,
    local_tz: tzinfo,
    *,
    graph_base: str = GRAPH_BASE,
) -> list[CalendarEvent]:
    start_utc = datetime.combine(day_local, time.min, tzinfo=local_tz).astimezone(ZoneInfo("UTC"))
    end_utc = (datetime.combine(day_local, time.min, tzinfo=local_tz) + timedelta(days=1)).astimezone(ZoneInfo("UTC"))
    qs = urllib.parse.urlencode({
        "startDateTime": start_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "endDateTime": end_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "$select": "subject,start,end,attendees,isOnlineMeeting,isCancelled",
        "$top": "50",
        "$orderby": "start/dateTime",
    })
    url = f"{graph_base.rstrip('/')}/me/calendarView?{qs}"
    data = _graph_get(url, access_token, headers={"Prefer": 'outlook.timezone="UTC"'})
    return [ev for item in (data.get("value") or []) if isinstance(item, dict) and (ev := _map_calendar_item(item, local_tz))]
