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
