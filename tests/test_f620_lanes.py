"""F6.20: faixas paralelas no job pesado (vozes, Whisper do R, Whisper do L) com os fakes: as três rodam ao mesmo tempo e
dão a mesma saída do job em série; falha e cancelamento numa faixa param as irmãs; durante a lease só uma faixa calcula;
a retomada pula o que cada faixa gravou; `parallel_streams = 1` fica na thread do job; a coluna `step` só mostra a
transcrição depois dos clusters gravados; o plano divide as threads sem passar do total."""
from __future__ import annotations

import dataclasses
import threading
import time
from collections import Counter
from datetime import datetime, timedelta

import pytest

from listener.capture.recorder import Recorder, SourceSpec
from listener.model import JobKind, JobStatus, MeetingStatus
from listener.pipeline.lanes import LANE_L, LANE_R, LANE_T, VOICES, LanePlan, lane_order, plan_lanes
from listener.pipeline.runner import JobRunner
from listener.pipeline.types import JobConfig
from listener.store import Store
from tests.conftest import make_config
from tests.fake_platform import FakePlatform
from tests.fake_pipeline import FakeDeps

CFG = JobConfig(diar_window_s=2, whisper_window_s=1, whisper_overlap_s=0, diar_overlap_s=1, silence_rms=0.01, threshold=0.6, margin=0.05)
CFG3 = dataclasses.replace(CFG, parallel_streams=3, torch_threads=12)
SCRIPT = {"R": [(0.2, 1.4, "bom dia pessoal"), (1.6, 2.9, "tudo certo então")], "L": [(0.3, 1.2, "oi gente"), (2.0, 2.8, "sim claro")]}


@pytest.fixture
def platform(tmp_path, clock):
    return FakePlatform(tmp_path, clock=clock, r_format=(16000, 1), system_format=(16000, 1))


def _record(platform: FakePlatform, store: Store) -> int:
    """Reunião de 3 s: R com 220 Hz e depois 330 Hz; L com 440 Hz o tempo todo (como em `test_runner.py`)."""
    mid = store.create_meeting("Planejamento", "meeting", None, "Ana, Bia")
    rec = Recorder(platform, store, mid, make_config(), clock=platform.clock, inline_worker=True)
    rec.start()
    platform.pump(1.5)
    rec.switch_source(SourceSpec("system", label="Sistema"))
    platform.pump(1.5)
    rec.stop()
    return mid


def _runner(store: Store, deps: FakeDeps, config: JobConfig = CFG3, **kw) -> JobRunner:
    job = store.jobs.claim(pid=1)
    assert job is not None
    kw.setdefault("heartbeat_thread", False)
    return JobRunner(store, deps, job, config=config, **kw)


def _segments(store: Store, mid: int) -> list[tuple]:
    return [(s["channel"], s["t_start_ms"], s["t_end_ms"], s["text"], s["attribution"], s["cluster"])
            for s in store.segments.list_segments(mid)]


def _lane() -> str:
    name = threading.current_thread().name
    return name.split("-")[1] if name.startswith("lane-") else name


def test_three_lanes_overlap_and_give_the_serial_output(platform, store):
    store.upsert_me("Eu")
    mid = _record(platform, store)
    store.jobs.enqueue(mid)
    assert _runner(store, FakeDeps(SCRIPT), config=CFG).run() == JobStatus.DONE
    serial = _segments(store, mid)
    barrier = threading.Barrier(3, timeout=10)                      # sem paralelismo de verdade, a barreira estoura
    seen: set[str] = set()

    def gate(window, i):
        seen.add(_lane())
        if window.idx == 0 and i == 0:
            barrier.wait()

    deps = FakeDeps(SCRIPT)
    deps.tones.during = deps.scripted.during = gate
    job_id = store.jobs.enqueue(mid, JobKind.REPROCESS)                # a mesma reunião, agora em faixas
    assert _runner(store, deps).run() == JobStatus.DONE
    assert seen == {VOICES, LANE_R, LANE_L}
    assert serial and _segments(store, mid) == serial
    assert store.get_meeting(mid)["status"] == MeetingStatus.PROCESSED
    timings = __import__("json").loads(store.jobs.get(job_id)["timings_json"])
    assert timings["lanes"] == {"streams": 3, "torch_threads": 4, "whisper_threads": 4, "whisper_workers": 2}
    assert store.jobs.get(job_id)["progress"] == 1.0 and store._q("SELECT COUNT(*) FROM job_artifacts")[0][0] == 0


def test_failure_in_one_lane_stops_the_siblings(platform, store):
    store.upsert_me("Eu")
    mid = _record(platform, store)
    job_id = store.jobs.enqueue(mid)
    deps = FakeDeps(SCRIPT, fail_once_at={("R", 0)})
    holder: dict[str, JobRunner] = {}

    def wait_abort(window, i):
        lanes = holder["runner"]._lanes
        if lanes is not None:
            assert lanes.abort.wait(5)

    deps.tones.during = deps.scripted.during = wait_abort
    holder["runner"] = runner = _runner(store, deps)
    t0 = time.perf_counter()
    assert runner.run() == JobStatus.ERROR
    assert time.perf_counter() - t0 < 1.0
    job = store.jobs.get(job_id)
    assert "queda simulada" in job["error"] and job["attempts"] == 1 and job["step"] == "diarize"   # a coluna: V sem clusters
    assert [e["data"]["step"] for e in store.list_events(mid) if e["type"] == "job_error"] == ["transcribe_r"]   # o evento: a faixa
    assert len(deps.tones.calls) <= 1 and [c[:2] for c in deps.scripted.calls if c[0] == "L"] in ([], [("L", 0)])   # só a janela em curso
    assert store.segments.count_segments(mid) == 0 and runner._lanes is None


def test_cancel_seen_by_one_lane_cancels_the_job(platform, store):
    store.upsert_me("Eu")
    mid = _record(platform, store)
    job_id = store.jobs.enqueue(mid)
    deps = FakeDeps(SCRIPT)
    holder: dict[str, JobRunner] = {}

    def wait_abort(window, i):
        lanes = holder["runner"]._lanes
        if lanes is not None:
            assert lanes.abort.wait(5)                              # R e L só saem pelo aborto pedido por V

    deps.tones.during = lambda window, i: store.jobs.request_cancel(job_id) if i == 0 else None
    deps.scripted.during = wait_abort
    holder["runner"] = runner = _runner(store, deps)
    t0 = time.perf_counter()
    assert runner.run() == JobStatus.CANCELLED
    assert time.perf_counter() - t0 < 1.0
    assert store.jobs.get(job_id)["status"] == "cancelado" and store.segments.list_clusters(mid) == []
    assert store._q("SELECT COUNT(*) FROM job_artifacts")[0][0] == 0 and store.get_meeting(mid)["status"] == "gravada"


def test_recording_lease_lets_only_one_lane_compute(platform, store):
    store.upsert_me("Eu")
    mid = _record(platform, store)
    job_id = store.jobs.enqueue(mid)
    store.set_setting("pipeline.paused_until", (datetime.now().astimezone() + timedelta(minutes=10)).isoformat(timespec="milliseconds"))
    lock = threading.Lock()
    state = {"active": 0, "peak": 0}
    order: list[str] = []

    def busy(window, i):
        with lock:
            state["active"] += 1
            state["peak"] = max(state["peak"], state["active"])
            if not order or order[-1] != _lane():
                order.append(_lane())
        time.sleep(0.01)
        with lock:
            state["active"] -= 1

    deps = FakeDeps(SCRIPT)
    deps.tones.during = deps.scripted.during = busy
    runner = _runner(store, deps, sleep=lambda s: time.sleep(0.005))
    assert runner.run() == JobStatus.DONE
    assert state["peak"] == 1 and order[0] == VOICES and store.jobs.get(job_id)["status"] == "concluído"
    assert set(order) == {VOICES, LANE_R, LANE_L}


def test_resume_after_crash_skips_what_each_lane_saved(platform, store):
    store.upsert_me("Eu")
    mid = _record(platform, store)
    job_id = store.jobs.enqueue(mid)
    deps = FakeDeps(SCRIPT, fail_once_at={("L", 1)})
    assert _runner(store, deps).run() == JobStatus.ERROR
    saved = {ch: store.jobs.artifact_indexes(job_id, step) for ch, step in (("R", "transcribe_r"), ("L", "transcribe_l"))}
    saved_diar = store.jobs.artifact_indexes(job_id, "diarize")
    first_calls, first_tones = len(deps.scripted.calls), len(deps.tones.calls)
    assert store.jobs.retry(job_id)
    job = store.jobs.claim(pid=1)
    assert JobRunner(store, deps, job, config=CFG3, heartbeat_thread=False).run() == JobStatus.DONE
    again = Counter((c[0], c[1]) for c in deps.scripted.calls[first_calls:])
    assert all(again[(ch, idx)] == 0 for ch, idxs in saved.items() for idx in idxs)
    assert all(c[0] not in saved_diar for c in deps.tones.calls[first_tones:])
    assert store.segments.count_segments(mid) > 0 and store.get_meeting(mid)["status"] == "processada"


def test_one_stream_keeps_the_serial_order_in_the_job_thread(platform, store):
    store.upsert_me("Eu")
    mid = _record(platform, store)
    store.jobs.enqueue(mid)
    seen: list[tuple[str, str]] = []
    deps = FakeDeps(SCRIPT)
    deps.tones.during = lambda window, i: seen.append((_lane(), "diar"))
    deps.scripted.during = lambda window, i: seen.append((_lane(), window.channel))
    assert _runner(store, deps, config=dataclasses.replace(CFG, parallel_streams=1, torch_threads=12)).run() == JobStatus.DONE
    assert {t for t, _ in seen} == {threading.current_thread().name}
    kinds = [k for _, k in seen]
    assert kinds.index("R") > max(i for i, k in enumerate(kinds) if k == "diar") and kinds.index("L") > max(
        i for i, k in enumerate(kinds) if k == "R")


def test_step_column_shows_transcription_only_after_clusters_are_saved(platform, store):
    store.upsert_me("Eu")
    mid = _record(platform, store)
    job_id = store.jobs.enqueue(mid)
    seen: list[tuple[str | None, float, int]] = []
    real = store.jobs.set_progress

    def spy(jid, step, progress, timings=None):
        seen.append((str(step) if step else None, progress, len(store.segments.list_clusters(mid, job_id))))
        real(jid, step, progress, timings)

    store.jobs.set_progress = spy  # type: ignore[method-assign]
    try:
        assert _runner(store, FakeDeps(SCRIPT)).run() == JobStatus.DONE
    finally:
        store.jobs.set_progress = real  # type: ignore[method-assign]
    post = [n for st, _, n in seen if st in ("transcribe_r", "transcribe_l", "segments")]
    assert post and all(n > 0 for n in post)
    values = [p for _, p, _ in seen]
    assert values == sorted(values) and values[-1] <= 1.0


def test_without_diarization_r_and_l_run_in_parallel(platform, store):
    store.upsert_me("Eu")
    mid = _record(platform, store)
    store.jobs.enqueue(mid)
    barrier = threading.Barrier(2, timeout=10)
    deps = FakeDeps(SCRIPT, diarization=False)

    def gate(window, i) -> None:
        if window.idx == 0 and i == 0:
            barrier.wait()

    deps.scripted.during = gate
    assert _runner(store, deps).run() == JobStatus.DONE
    assert deps.tones.calls == [] and {s["attribution"] for s in store.segments.list_segments(mid)} == {"canal"}


def test_llm_transcriber_uses_one_transcription_lane_in_order(platform, store):
    store.upsert_me("Eu")
    mid = _record(platform, store)
    store.jobs.enqueue(mid)
    seen: list[tuple[str, str]] = []
    deps = FakeDeps(SCRIPT)
    deps.scripted.during = lambda window, i: seen.append((_lane(), window.channel))
    assert _runner(store, deps, config=dataclasses.replace(CFG3, transcriber="llm")).run() == JobStatus.DONE
    assert {t for t, _ in seen} == {LANE_T}
    channels = [c for _, c in seen]
    assert channels == sorted(channels, key=lambda c: c == "L")


@pytest.mark.parametrize(("streams", "threads", "transcriber", "diarization", "plan", "order"), [
    (3, 12, "whisper", True, LanePlan(3, 4, 4, 2), (VOICES, LANE_R, LANE_L)),
    (3, 14, "whisper", True, LanePlan(3, 6, 4, 2), (VOICES, LANE_R, LANE_L)),
    (2, 12, "whisper", True, LanePlan(2, 6, 6, 1), (VOICES, LANE_T)),
    (3, 12, "llm", True, LanePlan(2, 12, 12, 1), (VOICES, LANE_T)),
    (3, 12, "whisper", False, LanePlan(2, 12, 6, 2), (LANE_R, LANE_L)),
    (3, 12, "llm", False, LanePlan(1, 12, 12, 1), (LANE_T,)),
    (1, 12, "whisper", True, LanePlan(1, 12, 12, 1), (VOICES, LANE_T)),
    (3, 1, "whisper", True, LanePlan(1, 1, 1, 1), (VOICES, LANE_T)),
    (3, 2, "whisper", True, LanePlan(2, 1, 1, 1), (VOICES, LANE_T)),
])
def test_plan_splits_threads_without_exceeding_the_total(streams, threads, transcriber, diarization, plan, order):
    config = dataclasses.replace(CFG, parallel_streams=streams, torch_threads=threads, transcriber=transcriber)
    got = plan_lanes(config, diarization=diarization)
    assert got == plan and lane_order(got, diarization=diarization) == order
    if got.parallel and transcriber == "whisper":
        assert got.torch_threads * diarization + got.whisper_threads * got.whisper_workers <= threads


def test_manual_pause_marks_paused_once_and_resumes_when_the_last_lane_leaves(platform, store):
    store.upsert_me("Eu")
    mid = _record(platform, store)
    job_id = store.jobs.enqueue(mid)
    statuses: list[str] = []
    polls: list[int] = []
    real = store.jobs.set_status

    def spy(jid, status, *a, **kw):
        statuses.append(str(status))
        return real(jid, status, *a, **kw)

    def pause(window, i):
        if _lane() == VOICES and window.idx == 0 and i == 0:
            store.set_setting("pipeline.paused_manual", True)

    def release(seconds: float) -> None:
        polls.append(1)
        if len(polls) == 6:
            store.set_setting("pipeline.paused_manual", False)
        time.sleep(0.005)

    deps = FakeDeps(SCRIPT)
    deps.tones.during = pause
    store.jobs.set_status = spy  # type: ignore[method-assign]
    try:
        assert _runner(store, deps, sleep=release, lease_poll_s=0.0).run() == JobStatus.DONE
    finally:
        store.jobs.set_status = real  # type: ignore[method-assign]
    paused = [k for k, st in enumerate(statuses) if st == JobStatus.PAUSED]
    assert len(paused) == 1 and JobStatus.RUNNING in statuses[paused[0] + 1:] and len(polls) >= 6
    assert store.jobs.get(job_id)["status"] == "concluído"


def test_stall_watch_sees_one_stuck_lane_while_the_others_progress(platform, store):
    store.upsert_me("Eu")
    mid = _record(platform, store)
    store.jobs.enqueue(mid)
    reasons: list[str] = []

    def pace(window, i):
        if window.channel == "L" and window.idx == 0 and i == 0:
            time.sleep(0.6)                                         # L parada, sem gancho
        elif window.channel == "R":
            time.sleep(0.05)                                        # R anda: o relógio do job inteiro não envelhece

    deps = FakeDeps(SCRIPT)
    deps.scripted.during = pace
    runner = _runner(store, deps, heartbeat_thread=True, heartbeat_s=0.03, stall_timeout_s=0.2, on_stall=reasons.append)
    assert runner.run() == JobStatus.DONE
    assert len(reasons) == 1 and "faixa L" in reasons[0]
