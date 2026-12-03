"""Testes do filho da tela (--screen), prévia de monitores, troca de dispositivos e teste de eco (Lote W1.2, F6 / D-126)."""
from __future__ import annotations

import json
import queue
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest

from listener.model import EventType
from listener.platform.screen_types import Monitor, ScreenRect
from listener.screen_rec import client as sc
from listener.service import ServiceRuntime, ServiceServer
from listener.store import Store
from tests.fake_platform import FakePlatform

TEST_AUTH = "unit-w12-key"


class _ScreenStdout:
    def __init__(self, q: queue.Queue[bytes | None]) -> None:
        self._q = q

    def readline(self, size: int = -1, /) -> bytes:
        del size
        item = self._q.get()
        return b"" if item is None else item

    def close(self) -> None:
        pass


class _ScreenStdin:
    def __init__(self, child: _ScreenFakeChild) -> None:
        self._child = child

    def write(self, data: bytes, /) -> int:
        if self._child.closed.is_set():
            raise BrokenPipeError("filho encerrado")
        self._child.received.extend(data)
        for line in data.decode("utf-8", errors="replace").splitlines():
            if line.strip():
                self._child.commands.append(json.loads(line))
        return len(data)

    def flush(self) -> None:
        pass

    def close(self) -> None:
        self._child.eof_seen.set()
        if not self._child.ignore_eof:
            self._child.push({"type": sc.BYE, "written": 1, "unwritten": 0, "stats": {"segments": 1, "frames": 3}, "t_ms": 1200})
            self._child.finish(0)


class _ScreenFakeChild:
    def __init__(self, argv: list[str], env: Mapping[str, str] | None, pid: int, *, ignore_eof: bool = False) -> None:
        self.argv, self.env, self.pid, self.ignore_eof = list(argv), dict(env or {}), pid, ignore_eof
        self.received = bytearray()
        self.commands: list[dict[str, Any]] = []
        self.eof_seen = threading.Event()
        self.closed = threading.Event()
        self.killed = False
        self.returncode: int | None = None
        self._q: queue.Queue[bytes | None] = queue.Queue()
        self.stdin = _ScreenStdin(self)
        self.stdout = _ScreenStdout(self._q)

    def push(self, msg: dict[str, Any]) -> None:
        self._q.put(sc.encode_line(msg))

    def finish(self, code: int) -> None:
        if not self.closed.is_set():
            self.returncode = code
            self.closed.set()
            self._q.put(None)

    def poll(self) -> int | None:
        return self.returncode if self.closed.is_set() else None

    def wait(self, timeout: float | None = None) -> int:
        if not self.closed.wait(timeout):
            raise subprocess.TimeoutExpired(self.argv, timeout or 0.0)
        return int(self.returncode or 0)

    def kill(self) -> None:
        self.killed = True
        self.finish(-9)

    def terminate(self) -> None:
        self.kill()


def _wait_cmd(child: _ScreenFakeChild, pred: Callable[[dict[str, Any]], bool], timeout: float = 1.5) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if any(pred(cmd) for cmd in list(child.commands)):
            return True
        time.sleep(0.01)
    return any(pred(cmd) for cmd in list(child.commands))


@pytest.fixture
def svc_screen(
    store: Store, tmp_path: Path,
) -> Iterator[tuple[ServiceServer, ServiceRuntime, FakePlatform, Store]]:
    plat = FakePlatform(tmp_path / "plat", r_format=(16000, 1), system_format=(16000, 1))
    rt = ServiceRuntime(store, plat)
    ui_dir = tmp_path / "ui"
    ui_dir.mkdir()
    (ui_dir / "index.html").write_text("<html></html>", encoding="utf-8")
    server = ServiceServer(rt, port=0, token=TEST_AUTH, ui_dir=ui_dir)
    t = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    t.start()
    try:
        yield server, rt, plat, store
    finally:
        server.shutdown()
        server.server_close()
        rt.shutdown()
        t.join(timeout=2.0)


def _req(server: ServiceServer, method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, Any]:
    headers = {"Authorization": f"Bearer {TEST_AUTH}", "Origin": "http://127.0.0.1:5173"}
    data = json.dumps(body).encode("utf-8") if body is not None else None
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{server.base_url}{path}", data=data, headers=headers, method=method)  # noqa: S310
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:  # noqa: S310
            raw = resp.read()
            ctype = resp.headers.get("Content-Type", "")
            return resp.status, json.loads(raw.decode("utf-8")) if "json" in ctype else raw
    except urllib.error.HTTPError as err:
        raw = err.read()
        return err.code, json.loads(raw.decode("utf-8"))


def _wait_event(q: Any, want: str, pred: Any = None, timeout: float = 3.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            msg = q.get(timeout=0.05)
        except queue.Empty:
            continue
        if msg is not None and msg.event == want and (pred is None or pred(msg.data)):
            return msg.data
    raise AssertionError(f"evento {want!r} não chegou")


def test_screen_starts_tracks_events_switches_pauses_and_stops(svc_screen: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    server, rt, plat, store = svc_screen
    store.upsert_me("Ana")
    children: list[_ScreenFakeChild] = []

    def spawn(argv: list[str], env: Mapping[str, str] | None = None) -> Any:
        c = _ScreenFakeChild(argv, env, 8100 + len(children))
        children.append(c)
        return c

    monkeypatch.setattr(plat, "spawn_child", spawn)
    sub = rt.bus.subscribe()
    code, started = _req(server, "POST", "/api/recording/start",
                         {"source_kind": "system", "screen_monitor": "DISPLAY1"})
    assert code == 200 and len(children) == 1 and "--screen" in children[0].argv
    mid = started["meeting_id"]
    c0 = children[0]
    c0.push({"type": sc.STARTED, "monitor": 1, "width": 1920, "height": 1080, "t_ms": 50})
    assert _wait_event(sub, "screen.state", lambda d: d.get("screen_state") == "recording")["screen_label"] == "Monitor 1"

    assert _req(server, "POST", "/api/recording/pause")[0] == 200
    assert _wait_cmd(c0, lambda cmd: cmd.get("type") == sc.PAUSE)
    assert _req(server, "POST", "/api/recording/pause")[0] == 200
    assert _wait_cmd(c0, lambda cmd: cmd.get("type") == sc.RESUME)

    c0.push({"type": sc.LOST, "monitor": 1, "t_ms": 300})
    assert _wait_event(sub, "screen.state", lambda d: d.get("screen_state") == "lost")["screen_alert"]
    c0.push({"type": sc.BACK, "monitor": 1, "width": 1920, "height": 1080, "t_ms": 400})
    assert _wait_event(sub, "screen.state", lambda d: d.get("screen_state") == "recording")["screen_alert"] is None

    assert _req(server, "POST", "/api/recording/screen", {"monitor_key": "DISPLAY2"})[0] == 200
    c0.push({"type": sc.SWITCHED, "monitor": 2, "width": 2560, "height": 1440, "t_ms": 600})
    assert _wait_event(sub, "screen.state", lambda d: d.get("screen_label") == "Monitor 2")["screen_monitor"] == "DISPLAY2"

    assert _req(server, "PATCH", "/api/settings", {"settings": {"screen_rec.fps": "2"}})[0] == 200
    assert _wait_cmd(c0, lambda cmd: cmd.get("type") == sc.PARAMS and cmd.get("fps") == 2)

    assert _req(server, "POST", "/api/recording/stop")[0] == 200
    types = [e["type"] for e in store.list_events(mid)]
    assert {EventType.SCREEN_START, EventType.SCREEN_LOST, EventType.SCREEN_SWITCH, EventType.SCREEN_STOP} <= set(types)
    rt.bus.unsubscribe(sub)


def test_screen_crash_retries_once_then_notifies_and_cancel_terminates(svc_screen: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    server, rt, plat, store = svc_screen
    store.upsert_me("Ana")
    children: list[_ScreenFakeChild] = []

    def spawn(argv: list[str], env: Mapping[str, str] | None = None) -> Any:
        c = _ScreenFakeChild(argv, env, 8200 + len(children), ignore_eof=True)
        children.append(c)
        return c

    monkeypatch.setattr(plat, "spawn_child", spawn)
    assert _req(server, "POST", "/api/recording/start",
                {"source_kind": "system", "screen_monitor": "DISPLAY1"})[0] == 200
    sub = rt.bus.subscribe()
    try:
        children[0].finish(-1)
        # F6.4 (E): espera o evento `screen.state=starting` da retentativa (só publicado após registrar a sessão nova)
        restarted = _wait_event(sub, "screen.state", lambda d: d.get("screen_state") == "starting", timeout=10.0)
        assert restarted["screen_monitor"] == "DISPLAY1"
        assert len(children) == 2

        children[1].finish(-1)
        assert _wait_event(sub, "toast", timeout=10.0)["kind"] == "error"
        assert _req(server, "GET", "/api/recording/state")[1]["screen_state"] == "stopped"

        assert _req(server, "POST", "/api/recording/screen", {"monitor_key": "DISPLAY1"})[0] == 200
        assert len(children) == 3
        assert _req(server, "POST", "/api/recording/cancel")[0] == 200
        assert children[2].killed is True
    finally:
        rt.bus.unsubscribe(sub)


def test_monitor_preview_endpoint_returns_jpeg_and_rejects_unknown(svc_screen: Any) -> None:
    server, _rt, plat, _store = svc_screen
    plat.screen_monitors = (
        Monitor(r"\\.\DISPLAY1", "Monitor 1 · 1920 x 1080 · principal", ScreenRect(0, 0, 640, 360), True),
    )
    encoded = urllib.parse.quote(r"\\.\DISPLAY1", safe="")
    code, jpg = _req(server, "GET", f"/api/devices/monitor-preview?key={encoded}")
    assert code == 200 and isinstance(jpg, bytes) and jpg[:2] == b"\xff\xd8"
    code2, jpg2 = _req(server, "GET", f"/api/devices/monitor-preview/{encoded}")
    assert code2 == 200 and isinstance(jpg2, bytes) and jpg2[:2] == b"\xff\xd8"
    code3, _ = _req(server, "GET", "/api/devices/monitor-preview?key=INEXISTENTE")
    assert code3 == 404


def test_mic_test_detects_echo_and_clean_audio(svc_screen: Any) -> None:
    server, _rt, plat, _store = svc_screen
    plat.mic_echo_of_r_ms = 30.0

    def pump_loop(stop: threading.Event, target: int) -> None:
        while not stop.is_set() and sum(1 for s in plat.streams if s.started and not s.stopped) < target:
            time.sleep(0.01)
        if not stop.is_set():
            plat.pump(1.2, step=0.1)

    stop1 = threading.Event()
    t1 = threading.Thread(target=pump_loop, args=(stop1, 2), daemon=True)
    t1.start()
    body_req = {"seconds": 0.4, "check_echo": True, "source_kind": "app", "source_pid": 4242}
    code, res_echo = _req(server, "POST", "/api/recording/test-mic", body_req)
    stop1.set()
    t1.join(timeout=1.0)
    assert code == 200 and res_echo["has_signal"] is True and res_echo["echo"]["detected"] is True

    plat.mic_echo_of_r_ms = None
    plat.streams.clear()
    plat.mic_streams.clear()
    stop2 = threading.Event()
    t2 = threading.Thread(target=pump_loop, args=(stop2, 2), daemon=True)
    t2.start()
    code2, res_clean = _req(server, "POST", "/api/recording/test-mic", body_req)
    stop2.set()
    t2.join(timeout=1.0)
    assert code2 == 200 and res_clean["has_signal"] is True and res_clean["echo"]["detected"] is False


def test_in_recording_device_switch_updates_mic_source_and_room(svc_screen: Any) -> None:
    server, _rt, _plat, store = svc_screen
    store.upsert_me("Ana")
    _, started = _req(server, "POST", "/api/recording/start", {"source_kind": "system"})
    mid = started["meeting_id"]
    code, sw = _req(server, "POST", "/api/recording/devices", {
        "mic_device_id": "follow",
        "source_kind": "app",
        "source_pid": 4242,
        "source_exe": "meeting.exe",
        "source_label": "Teams",
        "is_in_room": True,
    })
    assert code == 200 and sw["ok"] is True and sw["mic"]["ok"] is True and sw["source_switched"] is True
    assert sw["recording"]["source_label"] == "Teams" and store.get_meeting(mid)["is_in_room"] == 1
    assert _req(server, "POST", "/api/recording/stop")[0] == 200
