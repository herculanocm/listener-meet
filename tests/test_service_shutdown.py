"""Testes do encerramento gracioso via `POST /api/app/shutdown` (F6.3, 0A.4/1D.1, CP3)."""
from __future__ import annotations

import json
import logging
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from listener.model import AppState, MeetingStatus
from listener.service import ServiceRuntime, ServiceServer, lifecycle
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


def _fake_shutdown_harness(
    initial_state: AppState,
    *,
    finish_saving_at: float | None = None,
    stop_duration_s: float = 0.0,
) -> tuple[lifecycle.ShutdownCoordinator, list[str], list[float], Any]:
    now = [0.0]
    events: list[str] = []

    class _FakeBus:
        def close(self) -> None:
            events.append("bus_closed")

    class _FakeStore:
        def close_thread(self) -> None:
            events.append("store_thread_closed")

        def close(self) -> None:
            events.append("store_closed")

    class _FakeRuntime:
        def __init__(self) -> None:
            self.state = initial_state
            self.bus = _FakeBus()
            self.store = _FakeStore()

        def stop_recording(self) -> dict[str, Any]:
            if self.state == AppState.SAVING:
                raise ValueError("nenhuma gravação ativa")
            now[0] += stop_duration_s
            self.state = AppState.IDLE
            events.append("saved")
            return {}

    rt = _FakeRuntime()

    class _FakeServer:
        def shutdown(self) -> None:
            events.append("server_shutdown")
            rt.store.close()

    def _sleep(dt: float) -> None:
        now[0] += dt
        if finish_saving_at is not None and rt.state == AppState.SAVING and now[0] >= finish_saving_at:
            rt.state = AppState.IDLE
            events.append("saved")

    coord = lifecycle.ShutdownCoordinator(rt, _FakeServer())  # type: ignore[arg-type]
    return coord, events, now, _sleep


def test_shutdown_waits_12s_saving_logs_one_warning_and_closes_store_after_save(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    """Critério 12 (F6.5, B2/B3): com SAVING levando 12 s no relógio falso, registra 1 aviso e só fecha o banco depois."""
    coord, events, now, fake_sleep = _fake_shutdown_harness(AppState.SAVING, finish_saving_at=12.0)
    monkeypatch.setattr(lifecycle.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(lifecycle.time, "sleep", fake_sleep)

    t_wall = time.perf_counter()
    with caplog.at_level(logging.WARNING, logger="listener.service.lifecycle"):
        coord._run()
    wall_s = time.perf_counter() - t_wall

    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    errors = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert len(warnings) == 1 and "10.0 s" in warnings[0].message
    assert errors == []
    assert now[0] >= 12.0 and wall_s < 1.0
    assert events[:4] == ["saved", "bus_closed", "server_shutdown", "store_closed"]
    assert events.index("saved") < events.index("store_closed")


def test_shutdown_logs_error_when_saving_exceeds_25s_timeout(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    """F6.5 (B2): estouro dos 25 s ainda em SAVING registra 1 aviso (10 s) e 1 erro (25 s), seguindo o encerramento."""
    coord, events, now, fake_sleep = _fake_shutdown_harness(AppState.SAVING, finish_saving_at=None)
    monkeypatch.setattr(lifecycle.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(lifecycle.time, "sleep", fake_sleep)

    with caplog.at_level(logging.WARNING, logger="listener.service.lifecycle"):
        coord._run()

    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    errors = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert len(warnings) == 1 and len(errors) == 1
    assert "25.0 s" in errors[0].message and now[0] >= 25.0
    assert events == ["bus_closed", "server_shutdown", "store_closed", "store_thread_closed"]


def test_shutdown_inline_stop_recording_logs_duration_only_above_10s(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    """F6.5 (B2): `stop_recording` dentro do `_run` registra a duração no log somente quando passa de 10 s."""
    coord_slow, events_slow, now_slow, sleep_slow = _fake_shutdown_harness(AppState.RECORDING, stop_duration_s=12.5)
    monkeypatch.setattr(lifecycle.time, "monotonic", lambda: now_slow[0])
    monkeypatch.setattr(lifecycle.time, "sleep", sleep_slow)
    with caplog.at_level(logging.WARNING, logger="listener.service.lifecycle"):
        coord_slow._run()
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1 and "12.5 s" in warnings[0].message
    assert events_slow[:4] == ["saved", "bus_closed", "server_shutdown", "store_closed"]

    caplog.clear()
    coord_fast, _ev, now_fast, sleep_fast = _fake_shutdown_harness(AppState.RECORDING, stop_duration_s=3.0)
    monkeypatch.setattr(lifecycle.time, "monotonic", lambda: now_fast[0])
    monkeypatch.setattr(lifecycle.time, "sleep", sleep_fast)
    with caplog.at_level(logging.WARNING, logger="listener.service.lifecycle"):
        coord_fast._run()
    assert caplog.records == []
