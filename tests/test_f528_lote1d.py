"""F5.28 lote 1D (D-118): estimativa leve de revisão na UI (sem `build_context` nem `words_json`), exportação de áudio e
vídeo com decodificação FLAC em passe único e limpeza do temporário, `libx264` multi-thread offline (`offline_video_threads`)
e `xdist_group("subprocesso")` restrito apenas aos testes com subprocesso real nos três arquivos destravados."""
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

from listener.model import ClusterStatus
from listener.store.segments import ClusterInsert, SegmentInsert
from listener.ui import media_audio as ma
from listener.ui import media_compose as mcomp
from listener.ui import media_cues as mc
from listener.ui import media_video as mv
from listener.ui import media_video_dialog as mvd
from listener.ui import player_source as ps
from tests import conftest as test_conftest
from tests.test_llm_steps import _provider_ready
from tests.test_media_export import _audio_meeting, _speech_meeting
from tests.test_rag_index import _pipeline_job


# ---------------------------------------------------------------- 1. estimativa leve de revisão na UI
def test_revise_cost_uses_light_sql_without_build_context_or_words_json(store, monkeypatch):
    from listener.pipeline import llm_steps

    mid = _speech_meeting(store)
    store._x("UPDATE segments SET words_json = ? WHERE meeting_id = ?", ('[[0, 500, "Bom"], [500, 1000, "dia"]]', mid))

    def forbid(*_a: object, **_k: object) -> Any:
        raise AssertionError("revise_cost não deve montar Context nem ler words_json na thread da interface")

    monkeypatch.setattr(llm_steps, "build_context", forbid)
    monkeypatch.setattr(store.segments, "list_segments", forbid)

    assert mvd.revise_cost(store, mid) is None                               # sem provedor pronto com chave
    _provider_ready(store)
    cost = mvd.revise_cost(store, mid)
    assert cost is not None and cost > 0

    empty_mid = _audio_meeting(store)
    _pipeline_job(store, empty_mid)                                          # job concluído, mas 0 segmentos
    empty_cost = mvd.revise_cost(store, empty_mid)
    assert empty_cost is not None and empty_cost > 0 and empty_cost <= cost

    no_job_mid = _audio_meeting(store)                                       # sem job de pipeline concluído
    assert mvd.revise_cost(store, no_job_mid) is None

    store._x("UPDATE providers SET fast_model = 'modelo-sem-preco-cadastrado'")
    assert mvd.revise_cost(store, mid) is None


# ---------------------------------------------------------------- 2. decodificação FLAC em passe único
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


def test_write_video_reads_and_decodes_each_flac_chunk_at_most_once(store, tmp_path, monkeypatch, qapp):
    pytest.importorskip("av")
    from listener.ui.media_frames import FrameRenderer

    mid = _audio_meeting(store, seconds=20, left=0.5, right=0.7, pause=(6000, 8000), tone=True)
    job = _pipeline_job(store, mid)
    ana = store.people.create_person("Ana", role="CFO")
    ids = store.segments.insert_clusters([ClusterInsert(mid, job, "R", "SPK_0", 4000, None, None, ClusterStatus.CONFIRMED, person_id=ana)])
    store.segments.insert_segments([SegmentInsert(mid, job, "R", 0, 3000, "Bom dia.", "pyannote", "final", "SPK_0", ids["SPK_0"], ana)])
    plan = ma.plan_audio(store, mid)
    assert plan is not None
    cues = [mc.Cue(0, 3000, "Ana", "CFO", "Bom dia.")]
    timeline = mc.screens(cues, plan.duration_ms)
    renderer = FrameRenderer("Reunião longa", "22/11/2026", cues)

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

    monkeypatch.setattr(mcomp, "write_pictures", fake_write_pictures)
    mid = _audio_meeting(store)
    plan = ma.plan_audio(store, mid)
    assert plan is not None
    job: Any = mcomp.ScreenJob.__new__(mcomp.ScreenJob)
    job.store, job.plan, job.screen_bytes = store, plan, 0
    job.band, job.full = SimpleNamespace(), SimpleNamespace()

    job.write(tmp_path / "a.mp4", lambda _s, _f: False, [])
    job.write(tmp_path / "b.mp4", lambda _s, _f: False, [], threads=1)
    assert seen_threads == [4, 1]


# ---------------------------------------------------------------- 4. xdist_group("subprocesso") granular
def _xdist_groups(fn: Any) -> list[str]:
    marks = getattr(fn, "pytestmark", ())
    return [str(m.args[0]) for m in marks if m.name == "xdist_group" and m.args]


def test_subprocess_xdist_group_is_restricted_to_real_subprocess_tests():
    for name in ("test_rag_ui.py", "test_setup_l4.py", "test_language_l3.py"):
        assert name not in test_conftest.SUBPROCESS_FILES

    from tests import test_language_l3, test_rag_ui, test_setup_l4

    assert _xdist_groups(test_rag_ui.test_app_exit_with_the_network_stuck_exits_with_code_0) == ["subprocesso"]
    assert _xdist_groups(test_rag_ui.test_history_lists_filters_searches_and_opens_at_the_hit) == []
    assert _xdist_groups(test_rag_ui.test_meeting_window_opens_at_a_point_exports_and_stops_its_sound_on_close) == []

    assert _xdist_groups(test_setup_l4.test_the_cli_reads_the_token_from_stdin_and_answers_one_json_line) == ["subprocesso"]
    assert _xdist_groups(test_setup_l4.test_settings_tests_the_typed_token_before_saving_and_cancels_when_it_changes) == []

    assert _xdist_groups(test_language_l3.test_every_widget_alert_fits_in_two_lines_with_the_app_font) == ["subprocesso"]
    assert _xdist_groups(test_language_l3.test_no_parenthesized_plural_left_in_the_app) == []
