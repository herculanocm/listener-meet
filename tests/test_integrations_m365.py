"""F6.18: testes de OAuth PKCE/Graph com HTTP fake, rotas /api/integrations/* e privacidade no log."""
from __future__ import annotations

import base64
import json
import logging
import threading
import urllib.parse
import urllib.request
from collections.abc import Iterator
from datetime import datetime, timedelta
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from listener.integrations import m365_graph, m365_oauth
from listener.service import ServiceRuntime, router, settings_api
from listener.store import Store
from tests import log_privacy
from tests.fake_platform import FakePlatform

F618_FORBIDDEN = log_privacy.FORBIDDEN | frozenset({
    "email", "emails", "mail", "refresh_token", "access_token", "ics_url", "local_json_path", "attendees", "subject",
})
F618_MODULES = tuple(
    log_privacy.ROOT / p
    for p in (
        "listener/integrations/models.py",
        "listener/integrations/contacts_sync.py",
        "listener/integrations/ics.py",
        "listener/integrations/import_local.py",
        "listener/integrations/m365_oauth.py",
        "listener/integrations/m365_graph.py",
        "listener/integrations/calendar_resolver.py",
        "listener/platform/win32/dpapi.py",
        "listener/service/integrations_api.py",
    )
)


@pytest.fixture
def fake_ms_server() -> Iterator[tuple[str, dict[str, Any]]]:
    state: dict[str, Any] = {"fail_consent": False, "token_calls": 0}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            del format, args

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or "0")
            body = urllib.parse.parse_qs(self.rfile.read(length).decode("utf-8"))
            state["token_calls"] += 1
            if state["fail_consent"]:
                self._json(HTTPStatus.BAD_REQUEST, {
                    "error": "consent_required",
                    "error_codes": [65001],
                    "error_description": "AADSTS65001: The user or administrator has not consented.",
                })
                return
            self._json(HTTPStatus.OK, {
                "access_token": "tok-access-segredo",
                "refresh_token": f"tok-refresh-{body.get('grant_type', [''])[0]}",
                "expires_in": 3600,
            })

        def do_GET(self) -> None:
            base = f"http://127.0.0.1:{srv.server_address[1]}"
            if self.path.startswith("/me/people") and "page=2" not in self.path:
                self._json(HTTPStatus.OK, {
                    "value": [{"displayName": "Ana Souza", "jobTitle": "PM", "companyName": "ACME",
                               "scoredEmailAddresses": [{"address": "ana@acme.com"}]}],
                    "@odata.nextLink": f"{base}/me/people?page=2",
                })
                return
            if self.path.startswith("/me/people?page=2"):
                self._json(HTTPStatus.OK, {
                    "value": [{"displayName": "Bruno Lima", "department": "Engenharia", "userPrincipalName": "bruno@acme.com"}],
                })
                return
            if self.path.startswith("/users"):
                if state["fail_consent"]:
                    self._json(HTTPStatus.FORBIDDEN, {"error": {"code": "Authorization_RequestDenied"}})
                    return
                self._json(HTTPStatus.OK, {
                    "value": [{"displayName": "Carla Dias", "mail": "carla@acme.com", "jobTitle": "CTO", "companyName": "ACME"}],
                })
                return
            if self.path.startswith("/me/calendarView"):
                now_utc = datetime.now(ZoneInfo("UTC"))
                s = now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
                e = (now_utc + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
                self._json(HTTPStatus.OK, {
                    "value": [
                        {"subject": "Comitê Produto", "start": {"dateTime": s, "timeZone": "UTC"},
                         "end": {"dateTime": e, "timeZone": "UTC"}, "isOnlineMeeting": True, "isCancelled": False,
                         "attendees": [{"emailAddress": {"name": "Você", "address": "eu@acme.com"}},
                                       {"emailAddress": {"name": "Ana", "address": "ana@acme.com"}}]},
                        {"subject": "Cancelada", "start": {"dateTime": s, "timeZone": "UTC"},
                         "end": {"dateTime": e, "timeZone": "UTC"}, "isCancelled": True},
                    ],
                })
                return
            if self.path.startswith("/me"):
                self._json(HTTPStatus.OK, {"displayName": "Você", "mail": "eu@acme.com", "jobTitle": "Arquiteto"})
                return
            self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})

        def _json(self, code: HTTPStatus, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    t.start()
    try:
        yield f"http://127.0.0.1:{srv.server_address[1]}", state
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=2.0)


def test_oauth_pkce_browser_flow_validates_state_and_detects_admin_consent(
    fake_ms_server: tuple[str, dict[str, Any]],
) -> None:
    base, state = fake_ms_server
    verifier, challenge = m365_oauth.make_pkce_pair()
    assert len(verifier) >= 43 and "=" not in challenge

    def fake_browser(auth_url: str) -> None:
        qs = urllib.parse.parse_qs(urllib.parse.urlsplit(auth_url).query)
        redirect_uri = qs["redirect_uri"][0]
        # Primeiro envia state inválido -> deve ser rejeitado (HTTP 400)
        bad_url = f"{redirect_uri}?code=bad&state=errado"
        with pytest.raises(urllib.error.HTTPError) as err:
            urllib.request.urlopen(bad_url, timeout=5)  # noqa: S310
        assert err.value.code == 400
        # Depois envia o callback válido
        ok_url = f"{redirect_uri}?code=codigo-ok&state={urllib.parse.quote(qs['state'][0])}"
        with urllib.request.urlopen(ok_url, timeout=5) as resp:  # noqa: S310
            assert resp.status == 200

    tok = m365_oauth.run_browser_oauth_flow(
        "client-123", "tenant-abc", m365_graph.DEFAULT_SCOPES,
        timeout_s=5.0, open_browser=fake_browser, authority_base=base,
    )
    assert tok["access_token"] == "tok-access-segredo"  # noqa: S105
    assert tok["refresh_token"] == "tok-refresh-authorization_code"  # noqa: S105

    state["fail_consent"] = True
    with pytest.raises(m365_oauth.M365OAuthError) as exc_info:
        m365_oauth.refresh_access_token("client-123", "tenant-abc", "rtok", m365_graph.DEFAULT_SCOPES, authority_base=base)
    assert exc_info.value.admin_consent_required is True


def test_graph_paginates_people_users_and_calendar_and_handles_403(
    fake_ms_server: tuple[str, dict[str, Any]],
) -> None:
    base, state = fake_ms_server
    people = m365_graph.fetch_people("tok", graph_base=base)
    assert [(p.name, p.email, p.role) for p in people] == [
        ("Ana Souza", "ana@acme.com", "PM"),
        ("Bruno Lima", "bruno@acme.com", "Engenharia"),
    ]
    users = m365_graph.fetch_org_users("tok", graph_base=base)
    assert len(users) == 1 and users[0].role == "CTO"
    tz = ZoneInfo("America/Sao_Paulo")
    events = m365_graph.fetch_calendar_day("tok", datetime.now(tz).date(), tz, graph_base=base)
    assert [e.title for e in events] == ["Comitê Produto"]
    assert events[0].is_online is True

    state["fail_consent"] = True
    with pytest.raises(m365_graph.GraphApiError) as exc:
        m365_graph.fetch_org_users("tok", graph_base=base)
    assert exc.value.admin_consent_required is True


def test_integrations_routes_calendar_dedupe_settings_guard_and_privacy(
    store: Store, tmp_path: Path, fake_ms_server: tuple[str, dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    base, _state = fake_ms_server
    store.people.upsert_me("Você", email="eu@acme.com", role="Arquiteto")
    ana_id = store.people.create_person("Ana", email="ana@acme.com", role="Analista")
    json_path = tmp_path / "pa.json"
    now_local = datetime.now().astimezone()
    json_path.write_text(json.dumps({
        "events": [{"subject": "Comitê Produto", "start": now_local.isoformat(),
                    "end": (now_local + timedelta(minutes=30)).isoformat(),
                    "attendees": [{"name": "Ana", "email": "ana@acme.com"}]}]
    }), encoding="utf-8")

    monkeypatch.setattr(m365_oauth, "AUTHORITY_BASE", base)
    monkeypatch.setattr(m365_graph, "GRAPH_BASE", base)
    rt = ServiceRuntime(store, FakePlatform(tmp_path / "plat"))
    try:
        # Refresh token nunca aparece em GET /api/settings e PATCH direto é recusado
        bundle = settings_api.get_settings_bundle(rt)
        assert all(s["key"] != "m365.refresh_token" for s in bundle["settings"])
        with pytest.raises(ValueError):
            settings_api.update_settings(rt, {"settings": {"m365.refresh_token": "hack"}})

        def fake_connect_flow(client_id: str, tenant_id: str, scopes: Any, **kw: Any) -> dict[str, Any]:
            del client_id, tenant_id, scopes, kw
            return {"access_token": "tok-access-segredo", "refresh_token": "tok-refresh-segredo", "expires_in": 3600}

        monkeypatch.setattr(m365_oauth, "run_browser_oauth_flow", fake_connect_flow)
        with caplog.at_level(logging.DEBUG, logger="listener"):
            st = router.dispatch_api(rt, "POST", "/api/integrations/m365/connect", {}, {"client_id": "cid-1"})
            assert st["m365_connected"] is True

            settings_api.update_settings(rt, {"settings": {"m365.local_json_path": str(json_path)}})
            cal = router.dispatch_api(rt, "GET", "/api/integrations/calendar/today", {}, {})
            assert len(cal["events"]) == 1  # deduplicado entre M365 e JSON local
            assert cal["active_event"] is not None
            assert cal["active_event"]["title"] == "Comitê Produto"
            assert cal["active_event"]["expected_people_ids"] == [ana_id]
            assert "Você" not in cal["active_event"]["participants_text"]

            csv_b64 = base64.b64encode("Nome;E-mail;Cargo\nAna Souza;ana@acme.com;PM Sênior\n".encode()).decode("ascii")
            pv = router.dispatch_api(rt, "POST", "/api/integrations/contacts/preview", {},
                                     {"source": "upload", "filename": "contatos.csv", "content_b64": csv_b64})
            assert pv["counts"]["update"] == 1
            applied = router.dispatch_api(rt, "POST", "/api/integrations/contacts/apply", {},
                                          {"source": "upload", "filename": "contatos.csv", "content_b64": csv_b64})
            assert applied["updated"] == 1
            assert store.people.get_person(ana_id)["role"] == "PM Sênior"  # type: ignore[index]

        # Privacidade em runtime e por AST
        for forbidden in ("Ana Souza", "ana@acme.com", "Comitê Produto", "tok-access-segredo", "tok-refresh-segredo"):
            assert forbidden not in caplog.text
        leaks = {p.name: log_privacy.leaks(p, forbidden=F618_FORBIDDEN) for p in F618_MODULES}
        assert all(not items for items in leaks.values()), leaks
    finally:
        rt.shutdown()
