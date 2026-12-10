"""Rotas `/api/integrations/*`: Microsoft 365 (OAuth PKCE/Graph), .ics e importação local (F6.18)."""
from __future__ import annotations

import base64
import threading
import time
from dataclasses import dataclass, field
from datetime import date, datetime, tzinfo
from http import HTTPStatus
from typing import TYPE_CHECKING, Any
from weakref import WeakKeyDictionary
from zoneinfo import ZoneInfo

from ..config.defaults import SPECS
from ..integrations import (
    MAX_IMPORT_BYTES,
    CalendarEvent,
    ContactDiff,
    ContactsSyncPreview,
    ExternalContact,
    calendar_resolver,
    contacts_sync,
    ics,
    import_local,
    m365_graph,
    m365_oauth,
)
from ..log import get_logger
from ..platform.win32 import dpapi
from . import lifecycle

if TYPE_CHECKING:
    from .runtime import ServiceRuntime

log = get_logger("service.integrations")

CALENDAR_CACHE_TTL_S = 300.0
_MAX_PREVIEW_ROWS = 200
_STATE_LOCK = threading.Lock()


@dataclass
class _IntegrationState:
    lock: threading.RLock = field(default_factory=threading.RLock)
    access_token: str = ""
    access_expires_at: float = 0.0
    session_refresh_token: str = ""
    calendar_cache: tuple[float, date, list[CalendarEvent], list[str], dict[str, str]] | None = None
    last_error: str = ""
    admin_consent_blocked: bool = False


_STATES: WeakKeyDictionary[ServiceRuntime, _IntegrationState] = WeakKeyDictionary()


def _state_for(rt: ServiceRuntime) -> _IntegrationState:
    with _STATE_LOCK:
        st = _STATES.get(rt)
        if st is None:
            st = _IntegrationState()
            _STATES[rt] = st
        return st


def invalidate_calendar_cache(rt: ServiceRuntime) -> None:
    st = _state_for(rt)
    with st.lock:
        st.calendar_cache = None


def _local_now() -> tuple[datetime, tzinfo]:
    now = datetime.now().astimezone()
    return now, (now.tzinfo or ZoneInfo("UTC"))


def _m365_scopes(rt: ServiceRuntime) -> list[str]:
    scopes = list(m365_graph.DEFAULT_SCOPES)
    if rt.store.get(SPECS["m365.include_org_users"]):
        scopes.append(m365_graph.ORG_USERS_SCOPE)
    return scopes


def _has_refresh_token(rt: ServiceRuntime, st: _IntegrationState) -> bool:
    return bool(st.session_refresh_token or m365_oauth.load_refresh_token(rt.store))


def _status_payload(rt: ServiceRuntime) -> dict[str, Any]:
    st = _state_for(rt)
    with st.lock:
        client_id = rt.store.get(SPECS["m365.client_id"]).strip()
        ics_url = rt.store.get(SPECS["m365.ics_url"]).strip()
        local_json = rt.store.get(SPECS["m365.local_json_path"]).strip()
        return {
            "enabled": bool(rt.store.get(SPECS["m365.enabled"])),
            "m365_configured": bool(client_id),
            "m365_connected": _has_refresh_token(rt, st) or bool(st.access_token),
            "dpapi_available": dpapi.dpapi_available(),
            "ics_configured": bool(ics_url),
            "local_json_configured": bool(local_json),
            "sync_mode": rt.store.get(SPECS["m365.sync_mode"]),
            "include_org_users": bool(rt.store.get(SPECS["m365.include_org_users"])),
            "admin_consent_blocked": st.admin_consent_blocked,
            "last_error": st.last_error,
            "power_automate_template": import_local.POWER_AUTOMATE_TEMPLATE,
        }


def _store_tokens(rt: ServiceRuntime, st: _IntegrationState, tok: dict[str, Any]) -> None:
    st.access_token = str(tok.get("access_token") or "")
    st.access_expires_at = time.monotonic() + max(60, int(tok.get("expires_in") or 3600))
    refresh_tok = str(tok.get("refresh_token") or "")
    if refresh_tok:
        st.session_refresh_token = refresh_tok
        m365_oauth.save_refresh_token(rt.store, refresh_tok)


def _get_access_token(rt: ServiceRuntime) -> str:
    st = _state_for(rt)
    with st.lock:
        if st.access_token and time.monotonic() < st.access_expires_at - 60.0:
            return st.access_token
        refresh_tok = st.session_refresh_token or m365_oauth.load_refresh_token(rt.store)
        if not refresh_tok:
            raise m365_oauth.M365OAuthError("Conta Microsoft 365 não conectada.")
        client_id = rt.store.get(SPECS["m365.client_id"]).strip()
        tenant_id = rt.store.get(SPECS["m365.tenant_id"]).strip() or "organizations"
        tok = m365_oauth.refresh_access_token(client_id, tenant_id, refresh_tok, _m365_scopes(rt))
        _store_tokens(rt, st, tok)
        return st.access_token


def connect_m365(rt: ServiceRuntime, body: dict[str, Any]) -> Any:
    st = _state_for(rt)
    client_id = str(body.get("client_id") or rt.store.get(SPECS["m365.client_id"])).strip()
    tenant_id = str(body.get("tenant_id") or rt.store.get(SPECS["m365.tenant_id"])).strip() or "organizations"
    if not client_id:
        raise ValueError("Informe o Client ID do aplicativo Microsoft 365.")
    try:
        tok = m365_oauth.run_browser_oauth_flow(client_id, tenant_id, _m365_scopes(rt))
    except m365_oauth.M365OAuthError as exc:
        with st.lock:
            st.admin_consent_blocked = exc.admin_consent_required
            st.last_error = str(exc)
        status = HTTPStatus.FORBIDDEN if exc.admin_consent_required else HTTPStatus.BAD_REQUEST
        return lifecycle.JsonReply(status, {"error": str(exc), "admin_consent_required": exc.admin_consent_required})
    with st.lock:
        _store_tokens(rt, st, tok)
        st.admin_consent_blocked = False
        st.last_error = ""
        st.calendar_cache = None
    rt.store.set_setting("m365.enabled", "1")
    rt.store.set_setting("m365.client_id", client_id)
    rt.store.set_setting("m365.tenant_id", tenant_id)
    log.info("integração M365 conectada")
    return _status_payload(rt)


def disconnect_m365(rt: ServiceRuntime) -> dict[str, Any]:
    st = _state_for(rt)
    with st.lock:
        st.access_token = ""
        st.access_expires_at = 0.0
        st.session_refresh_token = ""
        st.calendar_cache = None
        st.last_error = ""
        st.admin_consent_blocked = False
    m365_oauth.clear_refresh_token(rt.store)
    log.info("integração M365 desconectada")
    return {"ok": True, **_status_payload(rt)}


def test_m365_connection(rt: ServiceRuntime) -> dict[str, Any]:
    st = _state_for(rt)
    try:
        tok = _get_access_token(rt)
        m365_graph.fetch_me(tok)
    except (m365_oauth.M365OAuthError, m365_graph.GraphApiError) as exc:
        with st.lock:
            st.last_error = str(exc)
            st.admin_consent_blocked = bool(getattr(exc, "admin_consent_required", False))
        return {"ok": False, "error": str(exc), "admin_consent_required": st.admin_consent_blocked}

    caps = {"me": True, "people": False, "calendar": False, "org_users": False}
    blocked: list[str] = []
    for key, fn in (("people", lambda: m365_graph.fetch_people(tok, max_pages=1)),
                    ("calendar", lambda: m365_graph.fetch_calendar_day(tok, _local_now()[0].date(), _local_now()[1]))):
        try:
            fn()
            caps[key] = True
        except m365_graph.GraphApiError as exc:
            if exc.admin_consent_required:
                blocked.append(key)
    with st.lock:
        st.admin_consent_blocked = bool(blocked)
        st.last_error = ""
    return {"ok": True, "capabilities": caps, "admin_consent_blocked_for": blocked}


def _load_day_events(rt: ServiceRuntime, *, force: bool = False) -> tuple[list[CalendarEvent], list[str], dict[str, str]]:
    st = _state_for(rt)
    now, tz = _local_now()
    today = now.date()
    with st.lock:
        if not force and st.calendar_cache is not None:
            ts, cached_day, evs, srcs, errs = st.calendar_cache
            if cached_day == today and (time.monotonic() - ts) < CALENDAR_CACHE_TTL_S:
                return evs, srcs, errs

    raw_events: list[CalendarEvent] = []
    sources: list[str] = []
    errors: dict[str, str] = {}
    if rt.store.get(SPECS["m365.enabled"]) and _has_refresh_token(rt, st):
        try:
            raw_events.extend(m365_graph.fetch_calendar_day(_get_access_token(rt), today, tz))
            sources.append("m365")
        except Exception as exc:
            errors["m365"] = str(exc)
    if ics_url := rt.store.get(SPECS["m365.ics_url"]).strip():
        try:
            raw_events.extend(ics.fetch_ics_events(ics_url, today, tz))
            sources.append("ics")
        except Exception as exc:
            errors["ics"] = str(exc)
    if local_path := rt.store.get(SPECS["m365.local_json_path"]).strip():
        try:
            _contacts, evs = import_local.load_local_json(local_path, today, tz)
            raw_events.extend(evs)
            sources.append("local_json")
        except Exception as exc:
            errors["local_json"] = str(exc)

    merged = calendar_resolver.merge_and_dedupe_events(raw_events)
    with st.lock:
        st.calendar_cache = (time.monotonic(), today, merged, sources, errors)
    log.debug("agenda carregada: %d evento(s), %d fonte(s)", len(merged), len(sources))
    return merged, sources, errors


def get_calendar_today(rt: ServiceRuntime, query: dict[str, str]) -> dict[str, Any]:
    if not rt.store.get(SPECS["m365.enabled"]):
        return {"enabled": False, "events": [], "active_event": None, "sources": [], "errors": {}}
    now, _tz = _local_now()
    events, sources, errors = _load_day_events(rt, force=(query.get("refresh") == "1"))
    serialized = [calendar_resolver.serialize_event(rt.store, ev) for ev in events]
    active = calendar_resolver.pick_active_event(events, now)
    active_serialized = calendar_resolver.serialize_event(rt.store, active) if active is not None else None
    return {"enabled": True, "events": serialized, "active_event": active_serialized, "sources": sources, "errors": errors}


def _load_contacts_from_source(rt: ServiceRuntime, source: str, body: dict[str, Any]) -> list[ExternalContact]:
    if source == "upload":
        filename = str(body.get("filename") or "").strip()
        b64 = str(body.get("content_b64") or "")
        if not filename or not b64:
            raise ValueError("informe o arquivo para importação")
        if len(b64) > (MAX_IMPORT_BYTES * 4) // 3 + 16:
            raise ValueError("arquivo excede o limite de 5 MB")
        raw = base64.b64decode(b64, validate=True)
        return import_local.parse_contacts_file(filename, raw)
    if source == "local_json":
        path = rt.store.get(SPECS["m365.local_json_path"]).strip()
        if not path:
            raise ValueError("configure o caminho do arquivo JSON local nas Integrações")
        now, tz = _local_now()
        contacts, _evs = import_local.load_local_json(path, now.date(), tz)
        return contacts
    if source == "m365":
        tok = _get_access_token(rt)
        contacts = m365_graph.fetch_people(tok)
        if rt.store.get(SPECS["m365.include_org_users"]):
            contacts.extend(m365_graph.fetch_org_users(tok))
        return contacts
    raise ValueError(f"origem de contatos desconhecida: {source}")


def _build_preview(rt: ServiceRuntime, body: dict[str, Any]) -> ContactsSyncPreview:
    source = str(body.get("source") or "upload").strip().lower()
    mode = str(body.get("mode") or rt.store.get(SPECS["m365.sync_mode"])).strip()
    contacts = _load_contacts_from_source(rt, source, body)
    m_emails: set[str] = set()
    m_names: set[str] = set()
    if mode == "existing_and_meetings":
        evs, _s, _e = _load_day_events(rt, force=False)
        for ev in evs:
            for att in ev.attendees:
                if att.email:
                    m_emails.add(att.email.lower())
                if att.name:
                    m_names.add(att.name)
    return contacts_sync.preview_contacts_sync(
        rt.store, contacts, mode=mode, meeting_emails=m_emails, meeting_names=m_names, source=source
    )


def _serialize_diff(item: ContactDiff) -> dict[str, Any]:
    return {
        "action": item.action,
        "person_id": item.person_id,
        "name": item.name,
        "email": item.email,
        "role": item.role,
        "company": item.company,
        "changes": {k: {"before": v[0], "after": v[1]} for k, v in item.changes.items()},
        "reason": item.reason,
    }


def preview_contacts(rt: ServiceRuntime, body: dict[str, Any]) -> dict[str, Any]:
    pv = _build_preview(rt, body)
    return {
        "source": pv.source,
        "mode": pv.mode,
        "total_input": pv.total_input,
        "counts": {
            "create": len(pv.to_create),
            "update": len(pv.to_update),
            "unchanged": pv.unchanged,
            "skipped_ambiguous": len(pv.skipped_ambiguous),
            "skipped_mode": pv.skipped_mode,
        },
        "to_create": [_serialize_diff(d) for d in pv.to_create[:_MAX_PREVIEW_ROWS]],
        "to_update": [_serialize_diff(d) for d in pv.to_update[:_MAX_PREVIEW_ROWS]],
        "skipped_ambiguous": [_serialize_diff(d) for d in pv.skipped_ambiguous[:_MAX_PREVIEW_ROWS]],
    }


def apply_contacts(rt: ServiceRuntime, body: dict[str, Any]) -> dict[str, Any]:
    pv = _build_preview(rt, body)
    summary = contacts_sync.apply_contacts_sync(rt.store, pv)
    log.info("contatos sincronizados (%s): criados=%d, atualizados=%d", pv.source, summary["created"], summary["updated"])
    if summary["created"] or summary["updated"]:
        rt.bus.publish("people.changed", {"source": pv.source})
    return summary


def dispatch_integrations(rt: ServiceRuntime, method: str, rest: list[str], query: dict[str, str], body: dict[str, Any]) -> Any:
    action = "/".join(rest)
    if method == "GET" and action == "status":
        return _status_payload(rt)
    if method == "GET" and action == "calendar/today":
        return get_calendar_today(rt, query)
    if method != "POST":
        raise KeyError("rota de integrações inválida")
    routes = {
        "m365/connect": lambda: connect_m365(rt, body),
        "m365/disconnect": lambda: disconnect_m365(rt),
        "m365/test": lambda: test_m365_connection(rt),
        "contacts/preview": lambda: preview_contacts(rt, body),
        "contacts/apply": lambda: apply_contacts(rt, body),
    }
    if handler := routes.get(action):
        return handler()
    raise KeyError(f"rota de integrações desconhecida: {action}")
