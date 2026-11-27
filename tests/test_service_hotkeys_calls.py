"""Testes de atalhos globais, polling de mudo do sistema e detecção de chamadas no serviço (Lote W1.3, D-126)."""
from __future__ import annotations

import json
import queue
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from listener.detect.call_rules import MODE_STOPPED, Prompt
from listener.model import AppState
from listener.platform.base import AppAudio, AudioDevice
from listener.service import ServiceRuntime, ServiceServer
from listener.service.call_controller import OFF_NOTICE, CallController, SensorIntervals
from listener.store import Store
from tests.fake_calls import act, chrome, teams, zoom
from tests.fake_platform import FakePlatform
from tests.log_privacy import leaks

TEST_AUTH = "unit-w13-key"
FAST_SENSOR = SensorIntervals(stopped=0.05, idle=0.5, arming=0.02, poll=0.05, slice=0.01, backoff=0.02, backoff_max=0.08)


@pytest.fixture
def svc_calls(store: Store, tmp_path: Path) -> Iterator[tuple[ServiceServer, ServiceRuntime, FakePlatform, Store]]:
    plat = FakePlatform(tmp_path / "plat")
    rt = ServiceRuntime(store, plat)
    rt.calls = CallController(rt, intervals=FAST_SENSOR)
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
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8"))


def _wait_event(q: Any, want: str, pred: Any = None, timeout: float = 3.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            msg = q.get(timeout=0.05)
        except queue.Empty:
            continue
        if msg is not None and msg.event == want and (pred is None or pred(msg.data)):
            return msg.data
    raise AssertionError(f"evento {want!r} não chegou em {timeout}s")


def _drain(q: Any) -> None:
    while True:
        try:
            q.get_nowait()
        except queue.Empty:
            return


def _fire(cb: object) -> None:
    assert callable(cb)
    cb()


def test_hotkeys_register_reload_and_dispatch_actions(svc_calls: Any) -> None:
    server, rt, plat, store = svc_calls
    sub = rt.bus.subscribe()
    errors = rt.hotkeys.start()
    assert errors == {}
    start_combo = store.get_setting("hotkeys.start")
    history_combo = store.get_setting("hotkeys.history")
    mute_combo = store.get_setting("hotkeys.mute")
    pause_combo = store.get_setting("hotkeys.pause")
    mark_combo = store.get_setting("hotkeys.mark")
    stop_combo = store.get_setting("hotkeys.stop")
    assert {start_combo, history_combo, mute_combo, pause_combo, mark_combo, stop_combo} <= set(plat._hk.registered)

    _fire(plat._hk.registered[start_combo])
    ev_start = _wait_event(sub, "hotkey.action", lambda d: d.get("action") == "start")
    assert ev_start["section"] == "preflight" and rt.state == AppState.IDLE     # CP6: nunca grava sozinho

    _fire(plat._hk.registered[history_combo])
    ev_hist = _wait_event(sub, "hotkey.action", lambda d: d.get("action") == "history")
    assert ev_hist["section"] == "meetings" and ev_hist["focus_search"] is True

    code, started = _req(server, "POST", "/api/recording/start", {"source_kind": "system", "live_enabled": False})
    assert code == 200 and started["active"] is True

    _fire(plat._hk.registered[mute_combo])
    assert _wait_event(sub, "recording.state", lambda d: d.get("muted") is True)["muted"] is True

    _fire(plat._hk.registered[pause_combo])
    assert _wait_event(sub, "recording.state", lambda d: d.get("paused") is True)["state"] == "paused"

    _fire(plat._hk.registered[mark_combo])
    assert _wait_event(sub, "recording.marker")["meeting_id"] == started["meeting_id"]

    _fire(plat._hk.registered[stop_combo])
    assert _wait_event(sub, "recording.stopped")["meeting_id"] == started["meeting_id"]

    code, _ = _req(server, "PATCH", "/api/settings", {"settings": {"hotkeys.mark": "ctrl+alt+shift+x"}})
    assert code == 200 and "ctrl+alt+shift+x" in plat._hk.registered and mark_combo not in plat._hk.registered

    _drain(sub)
    code, _ = _req(server, "PATCH", "/api/settings", {"settings": {"hotkeys.mark": "invalid-combo"}})
    assert code == 200
    assert _wait_event(sub, "toast", lambda d: d.get("kind") == "error")
    assert "invalid-combo" in _req(server, "GET", "/api/status")[1]["hotkey_errors"]
    rt.bus.unsubscribe(sub)


def test_system_mic_mute_poller_syncs_and_skips_after_mic_switch(svc_calls: Any) -> None:
    server, rt, plat, _store = svc_calls
    rt.hotkeys.mute_poll_s = 0.02
    plat.devices = [plat.devices[0], AudioDevice("fake-mic-1", "Mic USB", "fake", 1, 16000, index=1)]
    sub = rt.bus.subscribe()

    assert _req(server, "POST", "/api/recording/start", {"source_kind": "system", "live_enabled": False})[0] == 200
    _drain(sub)

    plat._mute.muted = True
    assert _wait_event(sub, "recording.state", lambda d: d.get("muted") is True)["muted"] is True
    assert rt.active_session().recorder.muted is True

    plat._mute.muted = False
    assert _wait_event(sub, "recording.state", lambda d: d.get("muted") is False)["muted"] is False
    assert rt.active_session().recorder.muted is False

    # A-18: depois de trocar o microfone, a primeira leitura espúria (`True` do endpoint antigo) é ignorada
    gate = threading.Event()
    second_read = threading.Event()
    reads = {"n": 0}
    orig_get = plat._mute.get

    def scripted_get() -> bool | None:
        gate.wait(2.0)
        reads["n"] += 1
        if reads["n"] >= 2:
            second_read.set()
        return True if reads["n"] == 1 else orig_get()

    plat._mute.get = scripted_get  # type: ignore[method-assign]
    try:
        assert _req(server, "POST", "/api/recording/devices", {"mic_device_id": "fake-mic-1"})[0] == 200
        assert rt.hotkeys._mute_skip == 1
        gate.set()
        assert second_read.wait(2.0)
        assert rt.active_session().recorder.muted is False
    finally:
        gate.set()
        plat._mute.get = orig_get  # type: ignore[method-assign]

    _drain(sub)
    plat._mute.muted = True
    assert _wait_event(sub, "recording.state", lambda d: d.get("muted") is True)["muted"] is True
    assert _req(server, "POST", "/api/recording/stop")[0] == 200
    rt.bus.unsubscribe(sub)


def test_call_detection_r1_r2_dismiss_ignore_record_and_cover(svc_calls: Any) -> None:
    server, rt, plat, store = svc_calls
    sub = rt.bus.subscribe()
    rt.hotkeys.start()
    start_combo = store.get_setting("hotkeys.start")

    for t in range(8):
        assert rt.calls.feed_reading(act(teams()), now=float(t)) == []
    events = rt.calls.feed_reading(act(teams()), now=8.0)
    assert len(events) == 1
    det = _wait_event(sub, "call.detected")
    assert det == {"exe": "ms-teams.exe", "label": "Teams", "off_label": "Teams", "rule": "R1", "seconds": 8, "reminder": False}
    assert _req(server, "GET", "/api/status")[1]["pending_call"]["exe"] == "ms-teams.exe"

    assert _req(server, "POST", "/api/calls/dismiss", {"exe": "ms-teams.exe"})[0] == 200
    assert _wait_event(sub, "call.dismissed") == {"exe": "ms-teams.exe", "reason": "dismissed"}
    assert _req(server, "GET", "/api/status")[1]["pending_call"] is None

    for t in range(20, 29):
        rt.calls.feed_reading(act(chrome(mic=True, service="Google Meet")), now=float(t))
    det2 = _wait_event(sub, "call.detected")
    assert det2["exe"] == "chrome.exe" and det2["rule"] == "R2"
    assert det2["label"] == "Google Meet no Chrome" and det2["off_label"] == "Chrome"

    code, ign = _req(server, "POST", "/api/calls/ignore-app", {"exe": "chrome.exe"})
    assert code == 200 and "chrome.exe" in store.get_setting("detect.off") and ign["off_label"] == "Chrome"
    assert _wait_event(sub, "call.dismissed") == {"exe": "chrome.exe", "reason": "ignored"}
    assert OFF_NOTICE.format(label="Chrome") == _wait_event(sub, "toast")["text"]

    _drain(sub)
    for t in range(30, 46):
        evs = rt.calls.feed_reading(act(chrome(mic=True, service="Google Meet")), now=float(t))
        assert not any(isinstance(ev, Prompt) for ev in evs)

    for t in range(50, 59):
        rt.calls.feed_reading(act(zoom()), now=float(t))
    det3 = _wait_event(sub, "call.detected")
    assert det3["exe"] == "zoom.exe" and det3["label"] == "Zoom"

    _drain(sub)
    _fire(plat._hk.registered[start_combo])
    assert _wait_event(sub, "call.dismissed") == {"exe": "zoom.exe", "reason": "recording"}
    hk = _wait_event(sub, "hotkey.action", lambda d: d.get("action") == "start")
    assert hk["source_exe"] == "Zoom.exe" and hk["source_label"] == "Zoom" and hk["via"] == "atalho"
    assert rt.state == AppState.IDLE

    # Outro aviso visível (Slack) fecha com `reason="gravação"` ao iniciar a captura real e põe o sensor em parado
    slack = AppAudio(120, "slack.exe", True, 0.2)
    for t in range(70, 79):
        rt.calls.feed_reading(act(slack), now=float(t))
    assert _wait_event(sub, "call.detected")["exe"] == "slack.exe"
    _drain(sub)
    assert _req(server, "POST", "/api/recording/start", {"source_kind": "system", "live_enabled": False})[0] == 200
    assert _wait_event(sub, "call.dismissed") == {"exe": "slack.exe", "reason": "gravação"}
    assert rt.calls._mode == MODE_STOPPED
    assert _req(server, "POST", "/api/recording/stop")[0] == 200
    rt.bus.unsubscribe(sub)


def test_call_sensor_thread_wakes_on_mic_watch_and_closes_cleanly(svc_calls: Any) -> None:
    _server, rt, plat, _store = svc_calls
    plat.activity = act()
    rt.calls.start()
    deadline = time.monotonic() + 2.0
    while plat.watch is not None and plat.watch.waits == 0 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert plat.watch is not None and plat.watch.waits >= 1
    before = rt.calls.reads
    plat.activity = act(teams())
    plat.watch.change()
    deadline = time.monotonic() + 2.0
    while rt.calls.reads <= before and time.monotonic() < deadline:
        time.sleep(0.01)
    assert rt.calls.reads > before
    rt.calls.shutdown()
    assert rt.calls._thread is None and plat.activity_closed >= 1


def test_call_and_hotkey_modules_respect_log_privacy() -> None:
    root = Path(__file__).resolve().parent.parent
    targets = (
        root / "listener" / "detect" / "call_rules.py",
        root / "listener" / "detect" / "call_config.py",
        root / "listener" / "service" / "call_controller.py",
        root / "listener" / "service" / "hotkeys_controller.py",
    )
    assert {str(p.name): leaks(p) for p in targets} == {str(p.name): [] for p in targets}
