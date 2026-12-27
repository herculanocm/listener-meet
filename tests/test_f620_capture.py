"""F6.20. Uma falha do consumidor não pode parecer uma gravação normal."""
from __future__ import annotations

import time
from typing import Any

import pytest

from listener.capture.audio import rms
from listener.capture.recorder import Recorder, SourceSpec
from listener.capture.sinks import MemorySink
from listener.model import EventType, Health, MeetingStatus
from listener.service import ServiceRuntime
from listener.store import Store
from listener.store.playback import decode_range
from tests.conftest import make_config
from tests.fake_platform import FakePlatform


@pytest.mark.parametrize("after_chunk", [False, True])
def test_failed_worker_stops_queue_and_keeps_saved_audio(
    platform: FakePlatform, store: Store, monkeypatch: pytest.MonkeyPatch, after_chunk: bool, caplog: pytest.LogCaptureFixture,
) -> None:
    mid = store.create_meeting(None, None, None, None)
    rec = Recorder(platform, store, mid, make_config(), clock=platform.clock)
    original = rec._on_block

    def break_consumer(block: Any) -> None:
        if not after_chunk or rec.snapshot.persisted_ms[0] > 0:
            raise RuntimeError("texto privado de teste")
        original(block)

    monkeypatch.setattr(rec, "_on_block", break_consumer)
    rec.start()
    try:
        platform.pump(1.0)
        assert rec._worker
        rec._worker.join(3)
        assert rec.snapshot.worker_failed and rec.health()["L"] == Health.ALERT
        depth = rec._queue.qsize()
        platform.pump(0.5)
        assert rec._queue.qsize() == depth
    finally:
        stats = rec.stop()
    assert stats["capture_failed"] and "texto privado de teste" not in caplog.text
    meeting = store.get_meeting(mid)
    assert meeting and meeting["status"] == MeetingStatus.INTERRUPTED
    errors = [e["data"] for e in store.list_events(mid) if e["type"] == EventType.ERROR]
    assert len(errors) == 1 and errors[0]["code"] == "capture_worker_failed"
    assert stats["persisted_ms"]["L"] == (500 if after_chunk else 0)
    if after_chunk:
        data, _ = decode_range(store, mid, "L", 0, 500)
        assert rms(data) > 0.1


def test_pause_advances_processing_even_with_storage_waiting(platform: FakePlatform, recorder_factory: Any) -> None:
    sink = MemorySink(fail_times=100)
    rec = recorder_factory(sink=sink)
    rec.start()
    rec.pause()
    platform.pump(0.8)
    assert rec.snapshot.pending and rec.snapshot.processed_ms[0] > 500
    assert rec.snapshot.persisted_ms == (0, 0) and not rec.snapshot.worker_failed
    sink.fail_times = 0
    assert rec.stop()["persisted_ms"] == {"L": 800, "R": 800}


def test_service_reports_fallback_and_worker_failure_once(
    platform: FakePlatform, store: Store, monkeypatch: pytest.MonkeyPatch,
) -> None:
    platform.app_fail = True
    rt = ServiceRuntime(store, platform)
    events = rt.bus.subscribe()
    try:
        start = rt.start_recording({"source_kind": "app", "source_pid": 42})
        assert start["source_kind"] == "system" and "sistema inteiro" in start["capture_warning"]
        rec = rt.active_session().recorder
        platform.app_fail = False
        assert rec.switch_source(SourceSpec("app", pid=43, exe="meeting.exe"))
        assert not rt.recording_snapshot()["capture_warning"]

        def fail(msg: Any) -> bool:
            raise RuntimeError("falha simulada")

        monkeypatch.setattr(rec, "_dispatch", fail)
        rec.pause()
        deadline = time.monotonic() + 4
        ticks = alerts = 0
        while ticks < 3 and time.monotonic() < deadline:
            ev = events.get(timeout=2)
            assert ev is not None
            if ev.event == "recording.tick" and ev.data["capture_failed"]:
                ticks += 1
            if ev.event == "toast" and "captura de áudio" in ev.data.get("text", ""):
                alerts += 1
        assert ticks == 3 and alerts == 1 and rt.recording_snapshot()["capture_failed"]
        rt.cancel_recording()
        assert store.get_meeting(start["meeting_id"]) is None
    finally:
        rt.bus.unsubscribe(events)
        rt.shutdown()


def test_stop_retries_encoded_chunks_after_consumer_crash(platform: FakePlatform, monkeypatch: pytest.MonkeyPatch) -> None:
    sink = MemorySink(fail_times=1000)
    rec = Recorder(platform, sink, 1, make_config(), clock=platform.clock)
    original = rec._on_block

    def fail_when_pending(block: Any) -> None:
        if rec.snapshot.pending:
            raise RuntimeError("falha simulada")
        original(block)

    monkeypatch.setattr(rec, "_on_block", fail_when_pending)
    rec.start()
    try:
        platform.pump(1.0)
        assert rec._worker
        rec._worker.join(3)
        assert rec.snapshot.worker_failed and rec.snapshot.pending
        sink.fail_times = 0
    finally:
        stats = rec.stop()
    assert sink.chunks and not stats["unsaved"] and not stats["pending"]
    assert sink.finished[0][2] == MeetingStatus.INTERRUPTED


def test_failure_during_close_alerts_once_and_marks_summary(platform: FakePlatform, store: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    rt = ServiceRuntime(store, platform)
    events = rt.bus.subscribe()

    def fail(msg: Any) -> None:
        raise RuntimeError("falha simulada")

    try:
        rt.start_recording({"source_kind": "system"})
        monkeypatch.setattr(rt.active_session().recorder, "_on_stop", fail)
        summary = rt.stop_recording()
        assert summary["capture_failed"] and summary["warnings"]
        alerts = []
        while not events.empty():
            ev = events.get_nowait()
            if ev and ev.event == "toast":
                alerts.append(ev.data)
        assert len(alerts) == 1 and "interrompida" in alerts[0]["text"]
    finally:
        rt.bus.unsubscribe(events)
        rt.shutdown()
