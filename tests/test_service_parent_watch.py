"""Testes da Parte C da F6.5 (critério 14): serviço salva a gravação e sai quando o processo pai encerra."""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from listener.model import AppState, MeetingStatus
from listener.service import ServiceRuntime, ServiceServer, lifecycle
from listener.store import Store
from tests.fake_platform import FakePlatform

TEST_AUTH = "unit-parent-watch-key"


def _req(server: ServiceServer, method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
    headers = {"Authorization": f"Bearer {TEST_AUTH}"}
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{server.base_url}{path}", data=data, headers=headers, method=method)  # noqa: S310
    with urllib.request.urlopen(req, timeout=5) as resp:  # noqa: S310
        return resp.status, json.loads(resp.read().decode("utf-8"))


def _spawn_test_parent() -> subprocess.Popen[str]:
    return subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, text=True,
    )


def _kill_proc(proc: subprocess.Popen[str]) -> None:
    if proc.poll() is None:
        proc.kill()
        proc.wait(timeout=5)


def test_parent_killed_during_recording_saves_meeting_and_exits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    """Critério 14 (F6.5, E): pai real derrubado com gravação na FakePlatform deixa a reunião `gravada` e encerra."""
    parent = _spawn_test_parent()
    monkeypatch.setenv(lifecycle.PARENT_PID_ENV, str(parent.pid))
    store = Store(tmp_path / "db")
    plat = FakePlatform(tmp_path / "plat")
    rt = ServiceRuntime(store, plat)
    server = ServiceServer(rt, port=0, token=TEST_AUTH)
    t = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    t.start()
    try:
        code, started = _req(server, "POST", "/api/recording/start", {"source_kind": "system", "live_enabled": False})
        assert code == 200 and started["active"] is True
        mid = int(started["meeting_id"])
        plat.pump(3.0)
        assert store.list_chunks(mid) == []

        with caplog.at_level(logging.WARNING, logger="listener.service.lifecycle"):
            t0 = time.monotonic()
            _kill_proc(parent)
            t.join(timeout=10.0)
            elapsed_s = time.monotonic() - t0

        assert not t.is_alive(), "serviço não encerrou após morte do pai"
        assert elapsed_s < 10.0
        assert rt.state == AppState.IDLE
        assert len(store.list_chunks(mid)) > 0
        meeting = store.get_meeting(mid)
        assert meeting is not None and meeting["status"] == MeetingStatus.RECORDED
        assert any(j["meeting_id"] == mid for j in store.jobs.list_jobs())
        parent_logs = [r for r in caplog.records if "processo pai" in r.message]
        assert len(parent_logs) == 1
    finally:
        _kill_proc(parent)
        server.shutdown()
        server.server_close()
        rt.shutdown()
        t.join(timeout=2.0)


def test_dead_parent_at_startup_exits_without_hanging(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Premissa Parte C: pai já morto na partida (`attach` antes de `super().__init__` e `serve_forever`) sai sem travar."""
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait(timeout=10)
    monkeypatch.setenv(lifecycle.PARENT_PID_ENV, str(dead.pid))

    store = Store(tmp_path / "db")
    plat = FakePlatform(tmp_path / "plat")
    rt = ServiceRuntime(store, plat)
    server = ServiceServer(rt, port=0, token=TEST_AUTH)
    t = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    t.start()
    try:
        t.join(timeout=5.0)
        assert not t.is_alive(), "serviço travou quando o pai já estava morto na partida"
    finally:
        server.shutdown()
        server.server_close()
        rt.shutdown()
        t.join(timeout=2.0)


def test_real_service_subprocess_exits_immediately_when_parent_already_dead(tmp_path: Path) -> None:
    """Processo real `--service --db <tmp>` com `LISTENER_PARENT_PID` de processo já encerrado sai com código 0 sem travar."""
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait(timeout=10)
    db_dir = tmp_path / "db-real"
    env = {**os.environ, lifecycle.PARENT_PID_ENV: str(dead.pid)}
    proc = subprocess.Popen(  # noqa: S603
        [sys.executable, "-m", "listener", "--service", "--db", str(db_dir), "--port", "0"],
        env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
    )
    try:
        rc = proc.wait(timeout=15.0)
        assert rc == 0, f"esperava saída limpa 0, obtido {rc}"
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)


def test_without_parent_pid_or_invalid_value_service_stays_alive(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Critério 14: sem `LISTENER_PARENT_PID` (ou com valor inválido), o serviço segue no ar normalmente."""
    for env_val in (None, "", "nao-e-pid", "0", "-5"):
        if env_val is None:
            monkeypatch.delenv(lifecycle.PARENT_PID_ENV, raising=False)
        else:
            monkeypatch.setenv(lifecycle.PARENT_PID_ENV, env_val)
        store = Store(tmp_path / f"db-{env_val or 'none'}")
        plat = FakePlatform(tmp_path / f"plat-{env_val or 'none'}")
        rt = ServiceRuntime(store, plat)
        server = ServiceServer(rt, port=0, token=TEST_AUTH)
        t = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        t.start()
        try:
            time.sleep(0.15)
            assert t.is_alive()
            code, body = _req(server, "GET", "/api/status")
            assert code == 200 and body["ok"] is True
        finally:
            server.shutdown()
            server.server_close()
            rt.shutdown()
            t.join(timeout=2.0)


def test_normal_shutdown_does_not_log_parent_death(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    """Parada normal (`POST /api/app/shutdown`) cancela a vigia do pai sem registrar queda do pai."""
    parent = _spawn_test_parent()
    monkeypatch.setenv(lifecycle.PARENT_PID_ENV, str(parent.pid))
    store = Store(tmp_path / "db")
    plat = FakePlatform(tmp_path / "plat")
    rt = ServiceRuntime(store, plat)
    server = ServiceServer(rt, port=0, token=TEST_AUTH)
    t = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    t.start()
    try:
        with caplog.at_level(logging.WARNING, logger="listener.service.lifecycle"):
            code, body = _req(server, "POST", "/api/app/shutdown")
            assert code == 202 and body["stopping"] is True
            t.join(timeout=5.0)
        assert not t.is_alive()
        assert [r for r in caplog.records if "processo pai" in r.message] == []
    finally:
        _kill_proc(parent)
        server.shutdown()
        server.server_close()
        rt.shutdown()
        t.join(timeout=2.0)
