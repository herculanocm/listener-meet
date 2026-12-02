"""Testes da Etapa 1 da F6.6 (critério 1): vida dos canais no serviço local e publicação SSE `recording.device`."""
from __future__ import annotations

import logging
import queue
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from listener.platform.base import AudioDevice, Endpoint, Endpoints
from listener.service import ServiceRuntime
from listener.service.device_liveness import CHECK_INTERVAL_S, DeviceLivenessLoop, DeviceLivenessTracker
from listener.service.events import RECORDING_DEVICE_EVENT
from listener.store import Store
from tests.fake_platform import MIC, SPEAKERS, FakePlatform


def _drain_device_events(q: queue.Queue[Any], *, wait_s: float = 0.0) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    deadline = time.monotonic() + wait_s
    while True:
        rem = max(0.0, deadline - time.monotonic())
        try:
            msg = q.get(timeout=min(rem, 0.05)) if rem > 0 else q.get_nowait()
        except queue.Empty:
            if time.monotonic() >= deadline:
                return out
            continue
        if msg is not None and msg.event == RECORDING_DEVICE_EVENT:
            out.append(dict(msg.data))


def _wait_until(pred: Callable[[], bool], timeout_s: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(0.02)
    return pred()


def test_lost_mic_emits_device_lost_sse_and_reopens_within_six_seconds(tmp_path: Path) -> None:
    """Critério 1 (L): canal perdido gera `device_lost`, SSE `recording.device`, `lost_channels`, reabre <= 6 s e encerra laço."""
    store = Store(tmp_path / "db")
    plat = FakePlatform(tmp_path / "plat")
    rt = ServiceRuntime(store, plat)
    rt.device_liveness = DeviceLivenessLoop(interval_s=0.02)
    q = rt.bus.subscribe()
    try:
        started = rt.start_recording({"source_kind": "system", "live_enabled": False})
        mid = int(started["meeting_id"])
        assert started["lost_channels"] == []
        loop_thread = rt.device_liveness.last_thread
        assert loop_thread is not None and loop_thread.is_alive()

        plat.pump(0.5)
        mic = next(s for s in reversed(plat.mic_streams) if s.started and not s.stopped)
        plat.pump(0.4)
        mic.die()
        plat.fail_ids = {MIC.id}
        t_lost_start = plat.clock.rel()
        plat.pump(0.6)

        assert _wait_until(lambda: "L" in rt.recording_snapshot()["lost_channels"])
        evs = _drain_device_events(q, wait_s=0.2)
        assert any(e["channel"] == "L" and e["kind"] == "device_lost" and e["endpoint_id"] for e in evs)
        assert rt.recording_snapshot()["lost_channels"] == ["L"]
        assert any(e["type"] == "device_lost" for e in store.list_events(mid))

        plat.fail_ids = set()
        plat.pump(5.01)
        assert _wait_until(lambda: rt.recording_snapshot()["lost_channels"] == [])
        t_recovered = plat.clock.rel()
        assert t_recovered - t_lost_start <= 6.0
        evs_back = _drain_device_events(q, wait_s=0.2)
        assert any(e["channel"] == "L" and e["kind"] == "device_back" and e["endpoint_id"] for e in evs_back)
        assert any(e["type"] == "device_back" for e in store.list_events(mid))

        rt.stop_recording()
        loop_thread.join(timeout=1.0)
        assert not loop_thread.is_alive(), "laço de vida dos canais sobrou ativo após stop_recording"
        assert rt.recording_snapshot()["lost_channels"] == []
    finally:
        rt.bus.unsubscribe(q)
        rt.shutdown()


def test_lost_output_emits_device_lost_and_device_back_via_sse(tmp_path: Path) -> None:
    """Critério 1 (R): saída perdida gera `device_lost` + SSE, `lost_channels=['R']` e reabre com `device_back`."""
    store = Store(tmp_path / "db")
    plat = FakePlatform(tmp_path / "plat")
    rt = ServiceRuntime(store, plat)
    rt.device_liveness = DeviceLivenessLoop(interval_s=0.02)
    q = rt.bus.subscribe()
    try:
        rt.start_recording({"source_kind": "system", "live_enabled": False})
        plat.pump(0.5)
        plat.kill_r()
        plat.system_fail = True
        plat.pump(1.1)

        assert _wait_until(lambda: "R" in rt.recording_snapshot()["lost_channels"])
        evs = _drain_device_events(q, wait_s=0.2)
        assert any(e["channel"] == "R" and e["kind"] == "device_lost" for e in evs)

        plat.system_fail = False
        plat.pump(5.05)
        assert _wait_until(lambda: rt.recording_snapshot()["lost_channels"] == [])
        evs_back = _drain_device_events(q, wait_s=0.2)
        assert any(e["channel"] == "R" and e["kind"] == "device_back" for e in evs_back)
        rt.stop_recording()
    finally:
        rt.bus.unsubscribe(q)
        rt.shutdown()


def test_reopen_on_fallback_mic_publishes_device_change_without_device_name(tmp_path: Path) -> None:
    """Ao reabrir no padrão quando o escolhido sumiu, publica `device_back` e `device_change` com `endpoint_id` sanitizado."""
    store = Store(tmp_path / "db")
    plat = FakePlatform(tmp_path / "plat")
    headset = AudioDevice("{0.0.1.00000000}.{aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee}", "Headset Secreto X", "fake", 1, 16000, index=1)
    plat.devices = [MIC, headset]
    plat.endpoints = Endpoints(
        capture=(Endpoint(MIC.id, MIC.name), Endpoint(headset.id, headset.name)),
        render=(SPEAKERS,), capture_default=MIC.id, capture_comm=MIC.id, render_default=SPEAKERS.id, render_comm=SPEAKERS.id,
    )
    plat.settle()
    rt = ServiceRuntime(store, plat)
    rt.device_liveness = DeviceLivenessLoop(interval_s=0.02)
    q = rt.bus.subscribe()
    try:
        started = rt.start_recording({"source_kind": "system", "mic_device_id": headset.id, "live_enabled": False})
        plat.pump(0.5)
        mic = next(s for s in reversed(plat.mic_streams) if s.started and not s.stopped)
        mic.die()
        plat.fail_ids = {headset.id}
        plat.pump(1.1)
        assert _wait_until(lambda: any(e["type"] == "device_change" for e in store.list_events(int(started["meeting_id"]))))
        evs = _drain_device_events(q, wait_s=0.2)
        kinds = [e["kind"] for e in evs if e["channel"] == "L"]
        assert "device_lost" in kinds and "device_back" in kinds and "device_change" in kinds
        assert all("Headset Secreto X" not in str(e) for e in evs)
        rt.stop_recording()
    finally:
        rt.bus.unsubscribe(q)
        rt.shutdown()


def test_loop_runs_on_single_thread_and_stop_never_waits_for_blocked_step(tmp_path: Path) -> None:
    """Contrato F6.6 Etapa 1: padrão 1 s, mesma thread em todos os passos e `stop()` retorna sem esperar passo em curso."""
    assert CHECK_INTERVAL_S == 1.0
    entered = threading.Event()
    release = threading.Event()
    seen_threads: list[int] = []

    class _FakeTracker:
        def __init__(self) -> None:
            self.recorder = type("_R", (), {"stopped": False})()
            self.store = Store(tmp_path / "db")

        def step(self) -> list[dict[str, Any]]:
            seen_threads.append(threading.get_ident())
            if len(seen_threads) == 2:
                entered.set()
                release.wait(timeout=3.0)
            return []

    loop = DeviceLivenessLoop(interval_s=0.02)
    tracker = _FakeTracker()
    try:
        loop.start(tracker)  # type: ignore[arg-type]
        assert entered.wait(timeout=2.0)
        t0 = time.monotonic()
        loop.stop()
        stop_elapsed = time.monotonic() - t0
        assert stop_elapsed < 0.1, f"stop() bloqueou esperando o passo ({stop_elapsed:.3f} s)"
        release.set()
        t = loop.last_thread
        assert t is not None
        t.join(timeout=1.0)
        assert not t.is_alive()
        assert len(seen_threads) >= 2 and len(set(seen_threads)) == 1
    finally:
        release.set()
        tracker.store.close()


def test_off_main_thread_refusal_causes_no_false_lost_log_spam_or_channel_drop(
    tmp_path: Path, caplog: pytest.LogCaptureFixture,
) -> None:
    """Premissa Etapa 1: `refresh_audio_devices` recusando fora da thread principal deixa canais saudáveis intactos."""
    store = Store(tmp_path / "db")
    plat = FakePlatform(tmp_path / "plat")
    release_called = False

    def _refuse_refresh(own_streams: int = 0, release: Callable[[], None] | None = None) -> bool:
        nonlocal release_called
        return False

    plat.refresh_audio_devices = _refuse_refresh  # type: ignore[method-assign]
    rt = ServiceRuntime(store, plat)
    try:
        started = rt.start_recording({"source_kind": "system", "live_enabled": False})
        mid = int(started["meeting_id"])
        sess = rt.active_session()
        tracker = DeviceLivenessTracker(sess.recorder, store, rt.bus, mid)
        with caplog.at_level(logging.INFO, logger="listener"):
            for _ in range(5):
                plat.pump(1.0)
                assert tracker.step() == []
        assert not release_called
        assert rt.recording_snapshot()["lost_channels"] == []
        assert [e for e in store.list_events(mid) if e["type"] == "device_lost"] == []
        assert caplog.records == []
        rt.stop_recording()
    finally:
        rt.shutdown()
