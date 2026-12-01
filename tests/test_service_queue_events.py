"""Testes do contrato 5 da fila no serviço local: separação entre `queue.changed` e `queue.progress` (F6.3, lote 1C)."""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from listener.model import JobKind, JobStatus, JobStep, MeetingStatus
from listener.service import EventBus, ServiceRuntime, queue_ops
from listener.store import Store
from tests.fake_platform import FakePlatform


def _drain_bus(bus: EventBus) -> tuple[Any, Callable[[], list[tuple[str, dict[str, Any]]]]]:
    q = bus.subscribe()

    def _drain() -> list[tuple[str, dict[str, Any]]]:
        out: list[tuple[str, dict[str, Any]]] = []
        while not q.empty():
            ev = q.get_nowait()
            if ev is not None:
                out.append((ev.event, dict(ev.data)))
        return out

    return q, _drain


def _setup_watcher(
    store: Store, tmp_path: Path, *, seed: bool = True,
) -> tuple[ServiceRuntime, queue_ops.QueueWatcher, Any, Callable[[], list[tuple[str, dict[str, Any]]]]]:
    plat = FakePlatform(tmp_path / "plat")
    rt = ServiceRuntime(store, plat)
    watcher = queue_ops.QueueWatcher(rt)
    if seed:
        watcher._seed_snapshot()
    q, drain = _drain_bus(rt.bus)
    return rt, watcher, q, drain


def _create_recorded_meeting(store: Store, title: str = "Reunião Fila") -> int:
    mid = store.create_meeting(title, "teams", None, None)
    store.finish_meeting(mid, 1000, MeetingStatus.RECORDED)
    return mid


def test_progress_goes_to_queue_progress(store: Store, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Progresso percentual vai para `queue.progress`, limitado a 1 emissão a cada 2 s, sem disparar `queue.changed`."""
    clock = [100.0]
    monkeypatch.setattr(queue_ops.time, "monotonic", lambda: clock[0])

    store.upsert_me("Ana")
    mid = _create_recorded_meeting(store)
    jid = store.jobs.enqueue(mid)
    store.jobs.claim(1234)
    store.jobs.set_progress(jid, JobStep.DIARIZE, 0.0)

    rt, watcher, q, drain = _setup_watcher(store, tmp_path)
    try:
        store.jobs.set_progress(jid, JobStep.DIARIZE, 0.25)
        watcher.tick()
        ev1 = drain()
        assert [e for e, _ in ev1] == ["queue.progress"]
        assert ev1[0][1] == {"jobs": [{"id": jid, "meeting_id": mid, "step": str(JobStep.DIARIZE), "progress": 0.25}]}

        # Atualização dentro da janela de 2 s não emite novo queue.progress nem queue.changed.
        clock[0] = 101.0
        store.jobs.set_progress(jid, JobStep.DIARIZE, 0.50)
        watcher.tick()
        assert drain() == []

        # Passados 2 s desde a última emissão, o progresso pendente é publicado.
        clock[0] = 102.1
        watcher.tick()
        ev2 = drain()
        assert [e for e, _ in ev2] == ["queue.progress"]
        assert ev2[0][1]["jobs"][0]["progress"] == 0.5

        # Sem mudança de progresso após 2 s, nada é emitido.
        clock[0] = 105.0
        watcher.tick()
        assert drain() == []
    finally:
        rt.bus.unsubscribe(q)
        rt.shutdown()


def test_queue_changed_only_when_job_set_changes(store: Store, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`queue.changed` só é emitido quando muda `(id, status, step)` dos ativos ou quando um job termina."""
    clock = [200.0]
    monkeypatch.setattr(queue_ops.time, "monotonic", lambda: clock[0])
    store.upsert_me("Ana")
    mid = _create_recorded_meeting(store)
    rt, watcher, q, drain = _setup_watcher(store, tmp_path)
    try:
        jid = store.jobs.enqueue(mid)
        watcher.tick()
        assert drain() == [("queue.changed", {"active_count": 1})]

        store.jobs.claim(4321)
        watcher.tick()
        assert drain() == [("queue.changed", {"active_count": 1})]

        store.jobs.set_progress(jid, JobStep.DIARIZE, 0.0)
        watcher.tick()
        assert drain() == [("queue.changed", {"active_count": 1})]

        # Alterações apenas de progresso percentual não disparam `queue.changed`.
        for pct in (0.15, 0.40, 0.85):
            clock[0] += 3.0
            store.jobs.set_progress(jid, JobStep.DIARIZE, pct)
            watcher.tick()
            assert [e for e, _ in drain()] == ["queue.progress"]

        clock[0] += 3.0
        store.jobs.set_progress(jid, JobStep.EMBED, 0.85)
        watcher.tick()
        assert drain() == [("queue.changed", {"active_count": 1})]

        store.jobs.set_status(jid, JobStatus.PAUSED)
        watcher.tick()
        assert drain() == [("queue.changed", {"active_count": 1})]

        store.jobs.finish(jid, JobStatus.CANCELLED)
        watcher.tick()
        assert drain() == [("queue.changed", {"active_count": 0})]
    finally:
        rt.bus.unsubscribe(q)
        rt.shutdown()


def test_terminal_job_emits_meetings_changed_with_meeting_id(store: Store, tmp_path: Path) -> None:
    """Todo `meetings.changed` emitido ao terminar um job carrega `meeting_id` (DONE e ERROR; CANCELLED só fecha fila)."""
    store.upsert_me("Ana")
    m1 = _create_recorded_meeting(store, "R1")
    m2 = _create_recorded_meeting(store, "R2")
    m3 = _create_recorded_meeting(store, "R3")
    j1 = store.jobs.enqueue(m1)
    j2 = store.jobs.enqueue(m2)
    j3 = store.jobs.enqueue(m3)

    rt, watcher, q, drain = _setup_watcher(store, tmp_path)
    try:
        store.jobs.finish(j1, JobStatus.DONE)
        store.jobs.finish(j2, JobStatus.ERROR, error="falha simulada")
        store.jobs.finish(j3, JobStatus.CANCELLED)
        watcher.tick()
        events = drain()

        assert ("queue.changed", {"active_count": 0}) in events
        meetings_evs = [d for e, d in events if e == "meetings.changed"]
        assert len(meetings_evs) == 2
        assert all("meeting_id" in d and isinstance(d["meeting_id"], int) for d in meetings_evs)
        assert {d["meeting_id"] for d in meetings_evs} == {m1, m2}
        assert meetings_evs[0]["job_id"] == j1 and "error" not in meetings_evs[0]
        assert meetings_evs[1]["job_id"] == j2 and meetings_evs[1]["error"] is True

        watcher.tick()
        assert drain() == []
    finally:
        rt.bus.unsubscribe(q)
        rt.shutdown()


def test_multiple_active_jobs_progress_and_index_excluded_from_active_count(
    store: Store, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`queue.progress` lista os jobs ativos no formato do contrato 5; jobs `index` não entram em `active_count`."""
    clock = [300.0]
    monkeypatch.setattr(queue_ops.time, "monotonic", lambda: clock[0])

    store.upsert_me("Ana")
    m1 = _create_recorded_meeting(store, "M1")
    m2 = _create_recorded_meeting(store, "M2")
    j1 = store.jobs.enqueue(m1, JobKind.MEETING)
    j2 = store.jobs.enqueue(m2, JobKind.INDEX)

    rt, watcher, q, drain = _setup_watcher(store, tmp_path)
    try:
        store.jobs.set_progress(j1, JobStep.TRANSCRIBE_R, 0.3333)
        watcher.tick()
        events = drain()
        assert ("queue.changed", {"active_count": 1}) in events
        prog_evs = [d for e, d in events if e == "queue.progress"]
        assert prog_evs == [{
            "jobs": [
                {"id": j1, "meeting_id": m1, "step": str(JobStep.TRANSCRIBE_R), "progress": 0.333},
                {"id": j2, "meeting_id": m2, "step": "", "progress": 0.0},
            ],
        }]
    finally:
        rt.bus.unsubscribe(q)
        rt.shutdown()
