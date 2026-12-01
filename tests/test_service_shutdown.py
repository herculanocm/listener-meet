"""Testes do encerramento gracioso via `POST /api/app/shutdown` (F6.3, 0A.4/1D.1, CP3)."""
from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from listener.model import AppState, MeetingStatus
from listener.service import ServiceRuntime, ServiceServer
from listener.store import Store
from tests.fake_platform import FakePlatform

TEST_AUTH = "unit-shutdown-key"


@pytest.fixture
def svc(store: Store, tmp_path: Path) -> Iterator[tuple[ServiceServer, ServiceRuntime, FakePlatform, Store, threading.Thread]]:
    plat = FakePlatform(tmp_path / "plat")
    rt = ServiceRuntime(store, plat)
    server = ServiceServer(rt, port=0, token=TEST_AUTH)
    t = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    t.start()
    try:
        yield server, rt, plat, store, t
    finally:
        server.shutdown()
        server.server_close()
        rt.shutdown()
        t.join(timeout=2.0)


def _req(server: ServiceServer, method: str, path: str, body: dict[str, Any] | None = None, *,
         auth: str | None = TEST_AUTH) -> tuple[int, dict[str, Any]]:
    headers: dict[str, str] = {}
    if auth is not None:
        headers["Authorization"] = f"Bearer {auth}"
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{server.base_url}{path}", data=data, headers=headers, method=method)  # noqa: S310
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:  # noqa: S310
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8"))


def test_shutdown_route_saves_open_chunk_and_enqueues_meeting(
    svc: tuple[ServiceServer, ServiceRuntime, FakePlatform, Store, threading.Thread],
) -> None:
    """F6.3 (0A.4, CP3): desligar gravando salva o pedaço aberto, tira de RECORDING e enfileira a reunião."""
    server, rt, plat, store, t = svc
    code, started = _req(server, "POST", "/api/recording/start", {"source_kind": "system", "live_enabled": False})
    assert code == 200 and started["active"] is True
    mid = int(started["meeting_id"])

    plat.pump(3.0)
    assert store.list_chunks(mid) == []

    code, body = _req(server, "POST", "/api/app/shutdown")
    assert code == 202 and body["stopping"] is True

    t.join(timeout=10.0)
    assert not t.is_alive()
    assert rt.state == AppState.IDLE
    assert len(store.list_chunks(mid)) > 0
    meeting = store.get_meeting(mid)
    assert meeting is not None and meeting["status"] != MeetingStatus.RECORDING
    assert any(j["meeting_id"] == mid for j in store.jobs.list_jobs())


def test_shutdown_route_requires_token(
    svc: tuple[ServiceServer, ServiceRuntime, FakePlatform, Store, threading.Thread],
) -> None:
    """F6.3 (0A.4): `POST /api/app/shutdown` exige token Bearer válido e não derruba o serviço sem ele."""
    server, _rt, _plat, _store, _t = svc
    code, _ = _req(server, "POST", "/api/app/shutdown", auth=None)
    assert code == 401
    code, _ = _req(server, "POST", "/api/app/shutdown", auth="token-invalido")
    assert code == 401
    code, status_body = _req(server, "GET", "/api/status")
    assert code == 200 and status_body["ok"] is True
