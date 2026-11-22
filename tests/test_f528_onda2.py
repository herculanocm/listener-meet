"""Testes da Onda 2 da F5.28: ligações entre lotes (U-186 no menu da bandeja, U-187 parcial na CaptionTray e release)."""
from __future__ import annotations

import numpy as np

from listener.model import AppState, SuggestMode
from listener.pipeline.base import PipelineDeps
from listener.pipeline.types import AudioWindow, DiarizationWindow, TranscriptWindow
from listener.store import Store
from listener.ui.caption_tray_host import CaptionTrayHost
from listener.ui.controller import Controller
from listener.ui.tray import TrayIcon
from listener.ui.widget import RecordingWidget
from tests.fake_platform import FakePlatform


def test_tray_menu_orient_action_follows_suggest_visibility_and_calls_controller(qtbot, qapp, tmp_path):
    store = Store(tmp_path / "db")
    platform = FakePlatform(tmp_path)
    ctrl = Controller(qapp, platform, store)
    tray = TrayIcon(ctrl)
    called: list[str] = []
    tray.act_orient.triggered.disconnect()
    tray.act_orient.triggered.connect(lambda: called.append("orient"))
    try:
        assert tray.act_orient.text() == "Me situar…"
        assert not tray.act_orient.isEnabled()
        tray.set_state(AppState.RECORDING)
        assert tray.act_orient.isEnabled()
        store.set_setting("suggest.enabled", "false")
        tray._suggest_item()
        assert not tray.act_suggest.isVisible()
        assert not tray.act_orient.isVisible()
        store.set_setting("suggest.enabled", "true")
        tray._suggest_item()
        assert tray.act_suggest.isVisible()
        assert tray.act_orient.isVisible()
        tray.act_orient.trigger()
        assert called == ["orient"]
    finally:
        tray.deleteLater()
        ctrl.emergency_stop()
        store.close()


def test_controller_request_orient_and_partial_forward_to_caption_tray_host(qtbot, qapp, tmp_path, monkeypatch):
    store = Store(tmp_path / "db")
    platform = FakePlatform(tmp_path)
    ctrl = Controller(qapp, platform, store)
    mid = store.create_meeting("onda2", "app", None, None)
    widget = RecordingWidget(captions_button=True, platform=platform)
    host = CaptionTrayHost(store, platform, widget, mid, on_mark=lambda _r: (True, "ok"), on_open_live=lambda: None,
                           on_notice=lambda _m: None, marked=set(), speakers={}, live_state="ready", suggest=True,
                           elapsed=lambda: 10.0, partial_enabled=True)
    ctrl.captions = host
    modes: list[object] = []
    assert host.suggest is not None
    monkeypatch.setattr(host.suggest, "request_from_outside", lambda *_a, screen=False, mode=None: modes.append((screen, mode)))
    try:
        ctrl.request_orient()
        assert modes == [(False, SuggestMode.ORIENT)]
        assert host.tray.partial_enabled is True
        ctrl._set_partial({"state": "running"}, meeting_id=mid)
        assert "atualizando" in host.tray.partial.status.text().lower()
    finally:
        host.teardown()
        widget.close()
        widget.deleteLater()
        ctrl.emergency_stop()
        store.close()


def test_pipeline_deps_release_closes_transcriber_deterministically():
    closed: list[bool] = []

    class _ClosableTranscriber:
        name = "llm:fake"

        def transcribe(self, window: AudioWindow, *, language: str | None, initial_prompt: str,
                       on_segment=None) -> TranscriptWindow:
            del language, initial_prompt, on_segment
            return TranscriptWindow(window.idx, window.t0_ms, window.t1_ms, ())

        def close(self) -> None:
            closed.append(True)

    class _DummyDiarizer:
        name = "fake"

        def diarize(self, window: AudioWindow, *, min_speakers=None, max_speakers=None, on_progress=None) -> DiarizationWindow:
            del min_speakers, max_speakers, on_progress
            return DiarizationWindow(window.idx, window.t0_ms, window.t1_ms, ())

    class _DummyEmbedder:
        model = "fake"
        dim = 4

        def embed(self, samples: np.ndarray, sample_rate: int) -> np.ndarray:
            del samples, sample_rate
            return np.ones(4, dtype=np.float32)

    deps = PipelineDeps(_ClosableTranscriber, _DummyDiarizer, _DummyEmbedder)
    deps.transcriber()
    assert closed == []
    deps.release()
    assert closed == [True]


def test_meeting_window_shutdown_then_close_never_prompts_unsaved_edits(qtbot, tmp_path, monkeypatch):
    from listener.model import SummaryKind
    from listener.store.summaries import SummaryInsert
    from listener.ui import minutes_view
    from listener.ui.meeting import MeetingWindow

    store = Store(tmp_path / "db")
    mid = store.create_meeting("Reunião", "app", None, None)
    jid = store.jobs.enqueue(mid)
    store.summaries.insert(SummaryInsert(mid, SummaryKind.MINUTES, "{}", "Texto original", "gemini", "m", "1", jid, None, "pt"))
    win = MeetingWindow(store, mid)
    qtbot.addWidget(win)
    asked: list[str] = []

    def fake_ask(_parent) -> str:
        asked.append("modal")
        return "cancel"

    monkeypatch.setattr(minutes_view, "ask_unsaved_edits", fake_ask)
    try:
        tab = win.llm.text_tabs[SummaryKind.MINUTES]
        tab.start_edit()
        tab.editor.setPlainText("Alteração não salva")
        tab.editor.document().setModified(True)
        assert tab.has_unsaved_edits()
        win.shutdown()
        assert win.close() is True
        assert asked == []
    finally:
        store.close()


def test_poll_queue_keeps_future_cooldown_when_other_worker_cooldown_expired(qtbot, qapp, tmp_path, monkeypatch):
    import time

    from listener.ui import controller as ctl

    store = Store(tmp_path / "db")
    platform = FakePlatform(tmp_path)
    ctrl = Controller(qapp, platform, store)
    mid = store.create_meeting("fila", "app", None, None)
    store.jobs.enqueue(mid)
    now_mono = time.monotonic()
    ctrl._worker_spawned_at[False] = now_mono - 120.0               # expirado há tempos
    ctrl._worker_spawned_at[True] = now_mono - 1.0                  # ainda em cooldown futuro
    monkeypatch.setattr(ctrl, "launch_worker", lambda *_a, **_k: False)
    try:
        ctrl._poll_queue()
        assert ctrl._poll_gate.recheck_mono is not None
        assert ctrl._poll_gate.recheck_mono > now_mono
        assert ctrl._poll_gate.recheck_mono <= now_mono + ctl.WORKER_SPAWN_COOLDOWN_S
    finally:
        ctrl.emergency_stop()
        store.close()


def test_maybe_checkpoint_32k_swallows_sqlite_error_without_raising(tmp_path):
    from listener.store.core import WAL_32K_BYTES

    with Store(tmp_path / "db") as store:
        assert store.core.maybe_checkpoint_32k("schema_inexistente", WAL_32K_BYTES + 1) is False
