"""F5.28 lote 1D (D-118): exportação de áudio e vídeo com decodificação FLAC em passe único e limpeza do temporário,
`libx264` multi-thread offline (`offline_video_threads`) e `xdist_group("subprocesso")` restrito apenas aos testes com
subprocesso real."""
from __future__ import annotations

import os
import tempfile
import threading
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
import soundfile as sf

from listener.media import audio as ma
from listener.media import audio_source as ps
from listener.media import cues as mc
from listener.media import pil_frames as pf
from listener.media import video as mv
from listener.model import ClusterStatus
from listener.store.segments import ClusterInsert, SegmentInsert
from tests import conftest as test_conftest
from tests.test_media_export import _audio_meeting
from tests.test_rag_index import _pipeline_job


# ---------------------------------------------------------------- 1. decodificação FLAC em passe único
def test_write_audio_reads_and_decodes_each_flac_chunk_at_most_once(store, tmp_path, monkeypatch):
    # 20 s em pedaços de 2 s = 10 pedaços por canal (bem acima de CHUNKS_KEPT=3); soma 1,2 > CEILING exercita ganho < 1
    mid = _audio_meeting(store, seconds=20, left=0.5, right=0.7, pause=(6000, 8000), tone=True)
    plan = ma.plan_audio(store, mid)
    assert plan is not None and plan.duration_ms == 18_000
    fmt = next(f for f in ma.available_formats() if f.key == "wav")

    reads: Counter[tuple[str, int]] = Counter()
    decodes = 0
    real_get = store.audio.get_chunk
    real_decode = ps.decode_flac

    def spy_get(meeting_id: int, channel: str, idx: int) -> Any:
        reads[(channel, idx)] += 1
        return real_get(meeting_id, channel, idx)

    def spy_decode(data: bytes) -> Any:
        nonlocal decodes
        decodes += 1
        return real_decode(data)

    monkeypatch.setattr(store.audio, "get_chunk", spy_get)
    monkeypatch.setattr(ps, "decode_flac", spy_decode)

    out = ma.write_audio(store, plan, tmp_path / "saida.wav", fmt, lambda _s, _f: False)
    assert reads and max(reads.values()) == 1 and decodes == len(reads)
    data, rate = sf.read(str(out), dtype="float32")
    assert rate == plan.rate and len(data) == plan.frames
    assert float(np.max(np.abs(data))) == pytest.approx(ma.CEILING, abs=0.002)


def test_write_video_reads_and_decodes_each_flac_chunk_at_most_once(store, tmp_path, monkeypatch):
    pytest.importorskip("av")

    mid = _audio_meeting(store, seconds=20, left=0.5, right=0.7, pause=(6000, 8000), tone=True)
    job = _pipeline_job(store, mid)
    ana = store.people.create_person("Ana", role="CFO")
    ids = store.segments.insert_clusters([ClusterInsert(mid, job, "R", "SPK_0", 4000, None, None, ClusterStatus.CONFIRMED, person_id=ana)])
    store.segments.insert_segments([SegmentInsert(mid, job, "R", 0, 3000, "Bom dia.", "pyannote", "final", "SPK_0", ids["SPK_0"], ana)])
    plan = ma.plan_audio(store, mid)
    assert plan is not None
    cues = [mc.Cue(0, 3000, "Ana", "CFO", "Bom dia.")]
    timeline = mc.screens(cues, plan.duration_ms)
    renderer = pf.PilFrameRenderer("Reunião longa", "22/11/2026", cues)

    reads: Counter[tuple[str, int]] = Counter()
    decodes = 0
    real_get = store.audio.get_chunk
    real_decode = ps.decode_flac

    def spy_get(meeting_id: int, channel: str, idx: int) -> Any:
        reads[(channel, idx)] += 1
        return real_get(meeting_id, channel, idx)

    def spy_decode(data: bytes) -> Any:
        nonlocal decodes
        decodes += 1
        return real_decode(data)

    monkeypatch.setattr(store.audio, "get_chunk", spy_get)
    monkeypatch.setattr(ps, "decode_flac", spy_decode)

    target = tmp_path / "longa.mp4"
    err: list[BaseException] = []

    def run() -> None:
        try:
            mv.write_video(store, plan, timeline, renderer.render, target, lambda _s, _f: False, (renderer.width, renderer.height))
        except BaseException as exc:
            err.append(exc)
        finally:
            store.close_thread()

    thread = threading.Thread(target=run)
    thread.start()
    thread.join(120)
    assert not err and target.exists() and target.stat().st_size > 0
    assert reads and max(reads.values()) == 1 and decodes == len(reads)


def test_mixed_blocks_cleans_temporary_file_on_success_cancel_and_error(store, tmp_path, monkeypatch):
    mid = _audio_meeting(store)
    plan = ma.plan_audio(store, mid)
    assert plan is not None
    fmt = next(f for f in ma.available_formats() if f.key == "wav")
    scratch = tmp_path / "mix_tmp"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))

    ma.write_audio(store, plan, tmp_path / "ok.wav", fmt, lambda _s, _f: False)
    assert list(scratch.iterdir()) == []

    with pytest.raises(ma.ExportCancelledError):
        ma.write_audio(store, plan, tmp_path / "cancel_peak.wav", fmt, lambda stage, frac: stage == ma.PEAK and frac > 0.0)
    assert list(scratch.iterdir()) == []

    with pytest.raises(ma.ExportCancelledError):
        ma.write_audio(store, plan, tmp_path / "cancel_write.wav", fmt, lambda stage, _f: stage == ma.WRITE)
    assert list(scratch.iterdir()) == []

    monkeypatch.setattr(sf.SoundFile, "write", lambda _self, _data: (_ for _ in ()).throw(AssertionError()))
    with pytest.raises(ma.MediaWriteError):
        ma.write_audio(store, plan, tmp_path / "erro.wav", fmt, lambda _s, _f: False)
    assert list(scratch.iterdir()) == []


# ---------------------------------------------------------------- 3. libx264 multi-thread offline
@pytest.mark.parametrize(("cpus", "expected"), [(None, 1), (1, 1), (2, 1), (3, 1), (4, 2), (6, 3), (8, 4), (14, 4), (32, 4)])
def test_offline_video_threads_formula_and_bounds(monkeypatch, cpus, expected):
    monkeypatch.setattr(os, "cpu_count", lambda: cpus)
    assert mv.offline_video_threads() == expected


def test_video_stream_and_compose_use_offline_video_threads_and_honour_explicit_override(store, tmp_path, monkeypatch):
    monkeypatch.setattr(os, "cpu_count", lambda: 8)
    monkeypatch.setattr(mv, "pick_codec", lambda _av, _size: "libx264")

    class FakeStream:
        def __init__(self) -> None:
            self.width = 0
            self.height = 0
            self.pix_fmt = ""
            self.time_base: Any = None
            self.options: dict[str, str] = {}
            self.codec_context = SimpleNamespace(time_base=None, thread_count=0, gop_size=0, bit_rate=0)

    class FakeOut:
        def add_stream(self, _codec: str, rate: Any = None) -> FakeStream:
            return FakeStream()

    default_stream = mv._video_stream(SimpleNamespace(), FakeOut(), (1280, 720))
    assert default_stream.codec_context.thread_count == 4
    explicit_stream = mv._video_stream(SimpleNamespace(), FakeOut(), (1280, 720), threads=2)
    assert explicit_stream.codec_context.thread_count == 2

    seen_threads: list[int | None] = []

    def fake_write_pictures(_store: Any, _plan: Any, _pictures: Any, target: Path, _tick: Any, _size: Any, _text: Any = (), *,
                            render: Any = None, threads: int | None = None) -> tuple[Path, int]:
        seen_threads.append(threads)
        return target, 1

    monkeypatch.setattr(pf, "write_pictures", fake_write_pictures)
    mid = _audio_meeting(store)
    plan = ma.plan_audio(store, mid)
    assert plan is not None
    job = pf.PilScreenVideoJob(store, plan, "Reunião", "22/11/2026", [])

    job.write(tmp_path / "a.mp4", lambda _s, _f: False, [])
    job.write(tmp_path / "b.mp4", lambda _s, _f: False, [], threads=1)
    assert seen_threads == [4, 1]


# ---------------------------------------------------------------- 3. xdist_group("subprocesso") granular
def _xdist_groups(fn: Any) -> list[str]:
    marks = getattr(fn, "pytestmark", ())
    return [str(m.args[0]) for m in marks if m.name == "xdist_group" and m.args]


def test_subprocess_xdist_group_is_restricted_to_real_subprocess_tests():
    expected = {"test_hang_guard.py", "test_live_child.py", "test_win32_devices.py", "test_worker.py"}
    assert set(test_conftest.SUBPROCESS_FILES) == expected
    assert "test_setup_l4.py" not in test_conftest.SUBPROCESS_FILES

    from tests import test_setup_l4

    assert _xdist_groups(test_setup_l4.test_the_cli_reads_the_token_from_stdin_and_answers_one_json_line) == ["subprocesso"]
    assert _xdist_groups(test_setup_l4.test_a_check_stuck_in_native_code_becomes_no_answer_within_the_deadline) == []
