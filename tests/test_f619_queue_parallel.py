"""Testes da F6.19 (Etapa 1): faixa rápida de `embed_range`, claim multi-reunião distinto, pool paralelo do worker leve
(`LLM` multi-reunião + `INDEX` desacoplado), grafo `IDENTIFY || MINUTES`, vigia de progresso sem falso positivo em pausa,
limpeza de `segments.person_id` no transporte de decisões, cancelamento em `LLMAudioTranscriber` e `Platform.is_pid_alive`."""
from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import threading
import time
from typing import Any, override

import numpy as np
import pytest

from listener.llm.fake import FakeProvider
from listener.llm.types import Capability, Completion, LlmTask, ProviderKind, Request, Usage
from listener.model import HEAVY_JOB_KINDS, ClusterStatus, JobKind, JobStatus, JobStep, SummaryKind
from listener.pipeline import llm_steps, worker
from listener.pipeline.jobbase import BaseJobRunner
from listener.pipeline.llm_audio import LLMAudioTranscriber
from listener.pipeline.llm_steps import LlmJobRunner
from listener.pipeline.types import AudioWindow
from listener.platform import get_platform
from listener.platform.common import process as common_process
from listener.store import Store
from listener.store.jobs import JobRow
from listener.store.segments import ClusterInsert, SegmentInsert


def _make_meeting(store: Store, title: str = "Reunião") -> int:
    mid = store.create_meeting(title, "teams", None, None)
    store.finish_meeting(mid, 10_000)
    return mid


def _seed_processed_meeting(store: Store, title: str = "Reunião") -> tuple[int, int]:
    store.upsert_me("Eu", role="Eng")
    mid = _make_meeting(store, title)
    parent = store.jobs.enqueue(mid, JobKind.MEETING)
    claimed = store.jobs.claim(os.getpid(), kinds=(JobKind.MEETING,))
    assert claimed is not None and int(claimed["id"]) == parent
    cids = store.segments.insert_clusters([
        ClusterInsert(mid, parent, "R", "SPK_0", 5000, np.ones(8, np.float32), "fake-emb", ClusterStatus.UNNAMED),
    ])
    store.segments.insert_segments([
        SegmentInsert(mid, parent, "R", 0, 4000, "Bom dia Ana, vamos revisar o cronograma 2027.", "pyannote", "final",
                      cluster="SPK_0", cluster_id=cids["SPK_0"]),
    ])
    store.jobs.finish(parent, JobStatus.DONE)
    store.meetings.mark_processed(mid, force=False)
    return mid, parent


def _enable_fake_llm(store: Store) -> None:
    store.providers.update_provider("gemini", api_key="AIzaSy-fake-test-key-1234567890",
                                    fast_model="gemini-2.5-flash", strong_model="gemini-2.5-pro")
    store.set_setting("llm.active_provider", "gemini")


def test_embed_range_fast_lane_jumps_ahead_of_queued_meetings(store: Store) -> None:
    m1, m2, m3 = _make_meeting(store, "M1"), _make_meeting(store, "M2"), _make_meeting(store, "M3")
    j_m1 = store.jobs.enqueue(m1, JobKind.MEETING)
    j_m2 = store.jobs.enqueue(m2, JobKind.REPROCESS)
    j_emb = store.jobs.enqueue(m3, JobKind.EMBED_RANGE, {"person_id": 1, "start_ms": 0, "end_ms": 3000})

    first = store.jobs.claim(101, kinds=HEAVY_JOB_KINDS)
    assert first is not None and int(first["id"]) == j_emb
    store.jobs.finish(j_emb, JobStatus.DONE)

    second = store.jobs.claim(101, kinds=HEAVY_JOB_KINDS)
    assert second is not None and int(second["id"]) == j_m1
    store.jobs.finish(j_m1, JobStatus.DONE)

    third = store.jobs.claim(101, kinds=HEAVY_JOB_KINDS)
    assert third is not None and int(third["id"]) == j_m2


def test_claim_distinct_meeting_allows_parallel_meetings_and_serializes_same_meeting(store: Store) -> None:
    m1, m2 = _make_meeting(store, "M1"), _make_meeting(store, "M2")
    j1_a = store.jobs.enqueue(m1, JobKind.LLM, {"tasks": ["title"]})
    j1_b = store.jobs.enqueue(m1, JobKind.LLM, {"tasks": ["minutes"]})
    j2_a = store.jobs.enqueue(m2, JobKind.LLM, {"tasks": ["title"]})

    c1 = store.jobs.claim(200, kinds=(JobKind.LLM,), max_running=2, distinct_meeting=True)
    assert c1 is not None and int(c1["id"]) == j1_a

    # j1_b é da mesma reunião m1 (ocupada): o claim pula j1_b e reclama j2_a (de m2)!
    c2 = store.jobs.claim(200, kinds=(JobKind.LLM,), max_running=2, distinct_meeting=True)
    assert c2 is not None and int(c2["id"]) == j2_a

    # Capacidade 2 atingida -> None
    assert store.jobs.claim(200, kinds=(JobKind.LLM,), max_running=2, distinct_meeting=True) is None

    # m2 termina -> slot livre, mas m1 segue ocupada por j1_a -> j1_b ainda não pode sair!
    store.jobs.finish(j2_a, JobStatus.DONE)
    assert store.jobs.claim(200, kinds=(JobKind.LLM,), max_running=2, distinct_meeting=True) is None

    # m1 termina j1_a -> agora j1_b é reclamado!
    store.jobs.finish(j1_a, JobStatus.DONE)
    c3 = store.jobs.claim(200, kinds=(JobKind.LLM,), max_running=2, distinct_meeting=True)
    assert c3 is not None and int(c3["id"]) == j1_b


def test_light_worker_runs_distinct_meetings_in_parallel(
    store: Store, monkeypatch: pytest.MonkeyPatch,
) -> None:
    store.set_setting("llm.max_parallel", 3)
    m1, m2 = _make_meeting(store, "M1"), _make_meeting(store, "M2")
    j1 = store.jobs.enqueue(m1, JobKind.LLM, {"tasks": ["title"]})
    j2 = store.jobs.enqueue(m2, JobKind.LLM, {"tasks": ["title"]})

    spans: list[tuple[float, float]] = []
    span_lock = threading.Lock()

    def slow_llm(st: Store, job: Any) -> JobStatus:
        s0 = time.perf_counter()
        time.sleep(0.25)
        s1 = time.perf_counter()
        with span_lock:
            spans.append((s0, s1))
        st.jobs.finish(int(job["id"]), JobStatus.DONE)
        return JobStatus.DONE

    monkeypatch.setattr(worker, "_announce", lambda *_a, **_k: None)
    monkeypatch.setattr(worker, "run_light_job", slow_llm)
    t0 = time.perf_counter()
    assert worker._serve(store, once=False, idle_exit_s=0.0, poll_s=0.01, light=True) == 0
    elapsed = time.perf_counter() - t0
    assert len(spans) == 2
    job_wall = max(e for _, e in spans) - min(s for s, _ in spans)
    assert job_wall < 0.45 and elapsed < 0.45, f"esperava sobreposição < 0.45 s, levou {job_wall:.3f} s (total {elapsed:.3f} s)"
    assert store.jobs.get(j1)["status"] == JobStatus.DONE  # type: ignore[index]
    assert store.jobs.get(j2)["status"] == JobStatus.DONE  # type: ignore[index]


def test_light_worker_serializes_llm_jobs_of_same_meeting(
    store: Store, monkeypatch: pytest.MonkeyPatch,
) -> None:
    store.set_setting("llm.max_parallel", 3)
    m1 = _make_meeting(store, "M1")
    ja = store.jobs.enqueue(m1, JobKind.LLM, {"tasks": ["title"]})
    jb = store.jobs.enqueue(m1, JobKind.LLM, {"tasks": ["minutes"]})
    lock = threading.Lock()
    active_same = 0
    overlaps = 0

    def check_serial(st: Store, job: Any) -> JobStatus:
        nonlocal active_same, overlaps
        with lock:
            if active_same > 0:
                overlaps += 1
            active_same += 1
        time.sleep(0.08)
        with lock:
            active_same -= 1
        st.jobs.finish(int(job["id"]), JobStatus.DONE)
        return JobStatus.DONE

    monkeypatch.setattr(worker, "_announce", lambda *_a, **_k: None)
    monkeypatch.setattr(worker, "run_light_job", check_serial)
    assert worker._serve(store, once=False, idle_exit_s=0.05, poll_s=0.01, light=True) == 0
    assert overlaps == 0
    assert store.jobs.get(ja)["status"] == JobStatus.DONE  # type: ignore[index]
    assert store.jobs.get(jb)["status"] == JobStatus.DONE  # type: ignore[index]


def test_light_worker_starts_llm_job_immediately_while_slow_index_runs(
    store: Store, monkeypatch: pytest.MonkeyPatch,
) -> None:
    m1, m2 = _make_meeting(store, "Idx"), _make_meeting(store, "Llm")
    idx_id = store.jobs.enqueue(m1, JobKind.INDEX, {"reason": "sweep"})
    idx_started = threading.Event()
    release_idx = threading.Event()
    llm_started_at: list[float] = []

    def fake_light(st: Store, job: Any) -> JobStatus:
        jid = int(job["id"])
        if str(job.get("kind")) == JobKind.INDEX:
            idx_started.set()
            release_idx.wait(timeout=2.0)
            st.jobs.finish(jid, JobStatus.DONE)
            return JobStatus.DONE
        llm_started_at.append(time.perf_counter())
        st.jobs.finish(jid, JobStatus.DONE)
        return JobStatus.DONE

    monkeypatch.setattr(worker, "run_light_job", fake_light)
    t_worker = threading.Thread(
        target=lambda: worker._serve(store, once=False, idle_exit_s=0.08, poll_s=0.02, light=True),
        daemon=True,
    )
    t_worker.start()
    assert idx_started.wait(timeout=1.5)
    enqueued_at = time.perf_counter()
    llm_id = store.jobs.enqueue(m2, JobKind.LLM, {"tasks": ["title"]})
    deadline = time.monotonic() + 1.0
    while not llm_started_at and time.monotonic() < deadline:
        time.sleep(0.01)
    release_idx.set()
    t_worker.join(timeout=2.0)
    assert llm_started_at, "o job LLM deveria iniciar enquanto o INDEX ainda rodava"
    assert llm_started_at[0] - enqueued_at < 0.2
    assert store.jobs.get(idx_id)["status"] == JobStatus.DONE  # type: ignore[index]
    assert store.jobs.get(llm_id)["status"] == JobStatus.DONE  # type: ignore[index]


def test_progress_watchdog_fires_on_stalled_step_and_ignores_paused_job(store: Store) -> None:
    mid = _make_meeting(store, "Watchdog")
    stalled_reasons: list[str] = []
    unblock = threading.Event()

    class HangingRunner(BaseJobRunner):
        @override
        def _execute(self) -> JobStatus:
            self._begin_step(JobStep.DIARIZE)
            unblock.wait(timeout=1.5)
            return self._finish_ok()

        @override
        def _finish_ok(self) -> JobStatus:
            self.store.jobs.finish(self.job_id, JobStatus.DONE)
            return JobStatus.DONE

    jid1 = store.jobs.enqueue(mid, JobKind.MEETING)
    job1: JobRow = store.jobs.claim(301, kinds=(JobKind.MEETING,))  # type: ignore[assignment]
    t0 = time.perf_counter()
    def _on_stall(reason: str) -> None:
        stalled_reasons.append(reason)
        unblock.set()

    runner1 = HangingRunner(store, job1, heartbeat_s=0.03, stall_timeout_s=0.15, on_stall=_on_stall)
    runner1._start_heartbeat()
    runner1._begin_step(JobStep.DIARIZE)
    assert unblock.wait(timeout=1.0)
    dt = time.perf_counter() - t0
    runner1._stop_heartbeat()
    assert dt < 0.5 and len(stalled_reasons) == 1
    hb_stopped = store.jobs.get(jid1)["heartbeat_at"]  # type: ignore[index]
    time.sleep(0.08)
    assert store.jobs.get(jid1)["heartbeat_at"] == hb_stopped  # type: ignore[index]
    store.jobs.finish(jid1, JobStatus.CANCELLED)

    # Pausa manual ativa: zero falso positivo após > 0.4 s
    store.set_setting("pipeline.paused_manual", True)
    try:
        paused_stalls: list[str] = []
        jid2 = store.jobs.enqueue(mid, JobKind.MEETING)
        job2: JobRow = store.jobs.claim(302, kinds=(JobKind.MEETING,))  # type: ignore[assignment]
        runner2 = HangingRunner(store, job2, heartbeat_s=0.03, stall_timeout_s=0.15, on_stall=paused_stalls.append)
        runner2._start_heartbeat()
        time.sleep(0.42)
        runner2._stop_heartbeat()
        store.jobs.finish(jid2, JobStatus.CANCELLED)
        assert paused_stalls == []
    finally:
        store.set_setting("pipeline.paused_manual", False)


def test_transport_decisions_clears_person_on_ignored_and_unnamed_merged_clusters(store: Store) -> None:
    from tests.fake_pipeline import FakeDeps
    from listener.pipeline.runner import JobRunner

    ana = store.people.create_person("Ana", role="Diretora")
    bia = store.people.create_person("Bia", role="PM")
    mid = _make_meeting(store, "Transporte")
    vec_a = np.array([1.0, 0.0, 0.0, 0.0], np.float32)
    vec_b = np.array([0.0, 1.0, 0.0, 0.0], np.float32)
    vec_c = np.array([0.0, 0.0, 1.0, 0.0], np.float32)

    old_job = store.jobs.enqueue(mid, JobKind.MEETING)
    store.jobs.claim(400, kinds=(JobKind.MEETING,))
    old_cids = store.segments.insert_clusters([
        ClusterInsert(mid, old_job, "R", "SPK_0", 4000, vec_a, "fake", ClusterStatus.IGNORED, None),
        ClusterInsert(mid, old_job, "R", "SPK_1", 4000, vec_b, "fake", ClusterStatus.UNNAMED, None),
        ClusterInsert(mid, old_job, "R", "SPK_2", 4000, vec_c, "fake", ClusterStatus.UNNAMED, None),
    ])
    # SPK_1 foi mesclado em SPK_2 (que continua sem nome!)
    store.segments.update_cluster(old_cids["SPK_1"], merged_into=old_cids["SPK_2"])
    store.jobs.finish(old_job, JobStatus.DONE)

    new_job_id = store.jobs.enqueue(mid, JobKind.REPROCESS)
    new_job: JobRow = store.jobs.claim(401, kinds=(JobKind.REPROCESS,))  # type: ignore[assignment]
    # No novo job, o matcher deu AUTO (Ana e Bia) antes do transporte!
    new_cids = store.segments.insert_clusters([
        ClusterInsert(mid, new_job_id, "R", "SPK_0", 4000, vec_a, "fake", ClusterStatus.AUTO, ana, 0.91, 0.2),
        ClusterInsert(mid, new_job_id, "R", "SPK_1", 4000, vec_b, "fake", ClusterStatus.AUTO, bia, 0.89, 0.2),
        ClusterInsert(mid, new_job_id, "R", "SPK_2", 4000, vec_c, "fake", ClusterStatus.UNNAMED, None),
    ])
    store.segments.insert_segments([
        SegmentInsert(mid, new_job_id, "R", 0, 2000, "ruído de fundo", "pyannote", "final",
                      cluster="SPK_0", cluster_id=new_cids["SPK_0"], person_id=ana, role_at_time="Diretora"),
        SegmentInsert(mid, new_job_id, "R", 2000, 4000, "fala mesclada sem dono", "pyannote", "final",
                      cluster="SPK_1", cluster_id=new_cids["SPK_1"], person_id=bia, role_at_time="PM"),
    ])

    runner = JobRunner(store, FakeDeps(), new_job, heartbeat_thread=False)
    old_clusters = store.segments.list_clusters(mid, old_job)
    runner._transport_decisions(old_clusters)

    segs = store.segments.list_segments(mid, new_job_id)
    assert all(s["person_id"] is None and s["role_at_time"] is None for s in segs)


def test_llm_runner_does_not_block_minutes_behind_slow_identify(store: Store) -> None:
    _enable_fake_llm(store)
    store.people.create_person("Ana", role="Diretora")
    mid, parent = _seed_processed_meeting(store, "DAG LLM")
    jid = llm_steps.enqueue_llm_job(store, mid, [JobStep.IDENTIFY, JobStep.MINUTES], parent, requested=True)
    assert jid is not None
    job: JobRow = store.jobs.claim(500, kinds=(JobKind.LLM,))  # type: ignore[assignment]

    finish_order: list[LlmTask] = []

    class SlowIdentifyProvider(FakeProvider):
        @override
        async def complete(self, req: Request) -> Completion:
            if req.task == LlmTask.IDENTIFY:
                await asyncio.sleep(0.32)
            elif req.task == LlmTask.MINUTES:
                await asyncio.sleep(0.03)
            comp = await super().complete(req)
            finish_order.append(req.task)
            return comp

    status = LlmJobRunner(store, job, provider=SlowIdentifyProvider(), heartbeat_thread=False).run()
    assert status == JobStatus.DONE
    assert finish_order.index(LlmTask.MINUTES) < finish_order.index(LlmTask.IDENTIFY)
    assert store.summaries.current(mid, SummaryKind.MINUTES) is not None


def test_llm_audio_transcriber_cancels_promptly_mid_call(store: Store) -> None:
    from tests.fake_pipeline import FakeDeps
    from listener.pipeline.runner import JobRunner

    mid = _make_meeting(store, "Audio Cancel")
    jid = store.jobs.enqueue(mid, JobKind.MEETING)
    job: JobRow = store.jobs.claim(600, kinds=(JobKind.MEETING,))  # type: ignore[assignment]
    runner = JobRunner(store, FakeDeps(), job, heartbeat_thread=False)
    hook = runner.window_hook()
    started = threading.Event()

    class SlowAudioProvider(FakeProvider):
        capabilities = frozenset({Capability.AUDIO_IN})

        @override
        async def complete(self, req: Request) -> Completion:
            del req
            started.set()
            await asyncio.sleep(4.0)
            return Completion(text="{}", data={"utterances": []}, usage=Usage(), model="m", latency_ms=1)

    trans = LLMAudioTranscriber(SlowAudioProvider, ProviderKind.GEMINI, "gemini-2.5-flash", "gemini")
    win = AudioWindow(0, "R", 0, 1000, np.ones(16_000, np.float32) * 0.1)

    def cancel_soon() -> None:
        started.wait(timeout=1.5)
        time.sleep(0.05)
        store.jobs.request_cancel(jid)

    threading.Thread(target=cancel_soon, daemon=True).start()
    t0 = time.perf_counter()
    with pytest.raises(llm_steps.JobCancelledError):
        trans.transcribe(win, language="pt", initial_prompt="", on_segment=hook)
    trans.close()
    assert time.perf_counter() - t0 < 0.8


def test_is_pid_alive_detects_running_and_exited_subprocess() -> None:
    assert common_process.is_pid_alive(os.getpid()) is True
    assert common_process.is_pid_alive(-1) is False
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(2.0)"])
    try:
        assert get_platform().is_pid_alive(proc.pid) is True
    finally:
        proc.terminate()
        proc.wait(timeout=5)
    assert get_platform().is_pid_alive(proc.pid) is False
