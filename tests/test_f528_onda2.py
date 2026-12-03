"""Testes da Onda 2 da F5.28: liberação determinística de `PipelineDeps` e resiliência de `maybe_checkpoint_32k`."""
from __future__ import annotations

import numpy as np

from listener.pipeline.base import PipelineDeps
from listener.pipeline.types import AudioWindow, DiarizationWindow, TranscriptWindow
from listener.store import Store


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


def test_maybe_checkpoint_32k_swallows_sqlite_error_without_raising(tmp_path):
    from listener.store.core import WAL_32K_BYTES

    with Store(tmp_path / "db") as store:
        assert store.core.maybe_checkpoint_32k("schema_inexistente", WAL_32K_BYTES + 1) is False
