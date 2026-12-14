"""Testes da F6.19 (Etapa 2): troca atômica e reversível de idioma, `QueueWatcher` acima de 50 jobs ativos e aviso
`voices_ready` pós-`match`, cooldown consciente de PID em `launch_worker`, desbloqueio automático ao salvar chave de LLM,
`cancel_requested` + `retry(reset_config=True)` e rotas `/api/rag/{status,complete,reindex}` + varredura do índice."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from listener.model import ClusterStatus, EventType, JobKind, JobStatus, JobStep, MeetingStatus
from listener.pipeline import llm_requests, review
from listener.service import queue_ops, router
from listener.service.runtime import ServiceRuntime
from listener.store import Store
from listener.store.segments import ClusterInsert, SegmentInsert
from tests.fake_platform import FakePlatform


@pytest.fixture
def rt(tmp_path: Path, store: Store) -> ServiceRuntime:
    plat = FakePlatform(tmp_path)
    store.upsert_me("Eu", role="Eng")
    return ServiceRuntime(store, plat)


def _seed_processed_meeting(store: Store, *, title: str = "Reunião PT", lang: str = "pt",
                            unnamed_voice: bool = True) -> tuple[int, int]:
    mid = store.create_meeting(title, "teams", None, None, language=lang)
    store.finish_meeting(mid, 12_000)
    jid = store.jobs.enqueue(mid, JobKind.MEETING)
    store.jobs.claim(10, kinds=(JobKind.MEETING,))
    status = ClusterStatus.UNNAMED if unnamed_voice else ClusterStatus.CONFIRMED
    person_id = None if unnamed_voice else int((store.get_me() or {})["id"])
    cids = store.segments.insert_clusters([
        ClusterInsert(mid, jid, "R", "SPK_0", 6000, np.ones(8, np.float32), "fake-emb", status, person_id),
    ])
    store.segments.insert_segments([
        SegmentInsert(mid, jid, "R", 0, 5000, "Fala original em português preservada.", "pyannote", "final",
                      cluster="SPK_0", cluster_id=cids["SPK_0"], person_id=person_id),
    ])
    store.jobs.finish(jid, JobStatus.DONE)
    store.meetings.mark_processed(mid, force=False)
    store.add_event(mid, None, EventType.JOB_DONE, {"job_id": jid, "llm_chain": True})
    return mid, jid


def test_atomic_language_change_preserves_language_until_swap_and_supports_undo(rt: ServiceRuntime) -> None:
    mid, _jid = _seed_processed_meeting(rt.store, lang="pt")
    before_segs = [dict(s) for s in rt.store.segments.list_segments(mid)]

    detail = router.dispatch_api(rt, "PATCH", f"/api/meetings/{mid}", {}, {"language": "en"})
    assert detail["language"] == "pt-BR"
    assert detail["pending_language"] == "en"
    assert detail["pending_language_job_id"] is not None
    assert (rt.store.get_meeting(mid) or {})["language"] == "pt"

    # Desfazer pedindo o idioma atual da reunião cancela o job `only_for_language` e preserva tudo
    undone = router.dispatch_api(rt, "PATCH", f"/api/meetings/{mid}", {}, {"language": "pt-BR"})
    assert undone["language"] == "pt-BR"
    assert undone["pending_language"] is None
    assert (rt.store.get_meeting(mid) or {})["language"] == "pt"
    after_segs = [dict(s) for s in rt.store.segments.list_segments(mid)]
    assert [s["text"] for s in after_segs] == [s["text"] for s in before_segs]


def test_queue_watcher_emits_terminal_events_above_50_active_jobs_and_voices_ready_once(rt: ServiceRuntime) -> None:
    events: list[tuple[str, dict[str, Any]]] = []
    sub = rt.bus.subscribe()

    def drain_events() -> list[tuple[str, dict[str, Any]]]:
        out: list[tuple[str, dict[str, Any]]] = []
        while not sub.empty():
            ev = sub.get_nowait()
            out.append((ev.event, dict(ev.data)))
        events.extend(out)
        return out

    m_target = rt.store.create_meeting("Alvo", "teams", None, None)
    rt.store.finish_meeting(m_target, 5000)
    target_job = rt.store.jobs.enqueue(m_target, JobKind.MEETING)

    # Mais 64 jobs ativos (total 65 ativos > antigo limite de 50!)
    for i in range(64):
        m = rt.store.create_meeting(f"Extra {i}", "teams", None, None)
        rt.store.finish_meeting(m, 3000)
        rt.store.jobs.enqueue(m, JobKind.MEETING)

    rt.queue_watcher._seed_snapshot()
    drain_events()

    # Job pesado entra em `match` -> ainda não emite voices_ready
    rt.store.jobs.claim(77, kinds=(JobKind.MEETING,))
    rt.store.jobs.set_progress(target_job, JobStep.MATCH, 0.5)
    rt.queue_watcher.tick()
    batch1 = drain_events()
    assert not [d for e, d in batch1 if e == "meetings.changed" and d.get("voices_ready")]

    # Avança para `transcribe_r` -> emite `voices_ready: True` exatamente 1 vez!
    rt.store.jobs.set_progress(target_job, JobStep.TRANSCRIBE_R, 0.55)
    rt.queue_watcher.tick()
    batch2 = drain_events()
    vr = [d for e, d in batch2 if e == "meetings.changed" and d.get("voices_ready")]
    assert len(vr) == 1 and vr[0]["meeting_id"] == m_target and vr[0]["job_id"] == target_job

    # Em `transcribe_l` e `segments`, não repete `voices_ready`
    rt.store.jobs.set_progress(target_job, JobStep.TRANSCRIBE_L, 0.85)
    rt.queue_watcher.tick()
    assert not [d for e, d in drain_events() if e == "meetings.changed" and d.get("voices_ready")]

    # Conclui `target_job` enquanto 64 outros jobs continuam ativos -> `meetings.changed` NÃO é perdido!
    rt.store.jobs.finish(target_job, JobStatus.DONE)
    rt.queue_watcher.tick()
    batch_done = drain_events()
    done_ev = [d for e, d in batch_done if e == "meetings.changed" and d.get("job_id") == target_job]
    assert len(done_ev) == 1 and done_ev[0]["meeting_id"] == m_target
    rt.bus.unsubscribe(sub)


def test_pid_aware_worker_cooldown_relaunches_immediately_after_worker_exits(rt: ServiceRuntime) -> None:
    plat: FakePlatform = rt.platform  # type: ignore[assignment]
    mid = rt.store.create_meeting("Cooldown", "teams", None, None)
    rt.store.finish_meeting(mid, 4000)
    rt.store.jobs.enqueue(mid, JobKind.LLM, {"tasks": ["title"]})

    assert queue_ops.launch_worker(rt, light=True) is True
    assert len(plat.spawned) == 1
    first_pid = plat.next_pid

    # Enquanto o PID segue vivo, o cooldown de 60 s impede segundo spawn sem `force`
    assert queue_ops.launch_worker(rt, light=True) is False
    assert len(plat.spawned) == 1

    # Assim que o worker encerra, `is_pid_alive` cai a False e o próximo `launch_worker` sobe na hora!
    plat.alive_pids.discard(first_pid)
    assert queue_ops.launch_worker(rt, light=True) is True
    assert len(plat.spawned) == 2


def test_updating_provider_key_unblocks_unchained_and_deferred_meetings(rt: ServiceRuntime) -> None:
    plat: FakePlatform = rt.platform  # type: ignore[assignment]
    # Reunião processada quando NÃO havia chave de LLM: ficou sem job `llm` (`unchained`)
    mid, _parent = _seed_processed_meeting(rt.store, unnamed_voice=False)
    assert [j for j in rt.store.jobs.for_meeting(mid) if j["kind"] == JobKind.LLM] == []

    router.dispatch_api(rt, "PUT", "/api/providers/gemini", {}, {
        "api_key": "AIzaSy-new-valid-test-key-123456",
        "fast_model": "gemini-2.5-flash",
        "strong_model": "gemini-2.5-pro",
        "active_llm": True,
    })
    llm_jobs = [j for j in rt.store.jobs.for_meeting(mid) if j["kind"] == JobKind.LLM]
    assert len(llm_jobs) == 1
    assert any("--light" in argv for argv, _env in plat.spawned)


def test_reviewed_meeting_generate_defaults_to_now_and_exposes_custom_request_states(rt: ServiceRuntime) -> None:
    mid, _parent = _seed_processed_meeting(rt.store, unnamed_voice=True)
    rt.store.providers.update_provider("gemini", api_key="AIzaSy-key-1234567890",
                                       fast_model="gemini-2.5-flash", strong_model="gemini-2.5-pro")
    rt.store.providers.set_role("llm", "gemini")
    # Usuário concluiu a revisão deixando 1 voz sem nome (`status == revisada`, `pending_voices == 1`)
    review.finish(rt.store, mid)
    assert (rt.store.get_meeting(mid) or {})["status"] == str(MeetingStatus.REVIEWED)

    res = router.dispatch_api(rt, "POST", f"/api/meetings/{mid}/generate", {}, {"species": "minutes"})
    assert res["waiting"] is False and res["job_id"] is not None
    detail = router.dispatch_api(rt, "GET", f"/api/meetings/{mid}", {}, {})
    assert "custom" in detail["request_states"]["minutes"]
    assert detail["request_states"]["minutes"]["state"] in (str(llm_requests.State.RUNNING), str(llm_requests.State.REQUESTED))


def test_cancel_and_retry_job_expose_cancel_requested_and_reset_config(rt: ServiceRuntime) -> None:
    mid, parent = _seed_processed_meeting(rt.store, unnamed_voice=False)
    jid = rt.store.jobs.enqueue(mid, JobKind.LLM, {"tasks": ["title"], "parent_job_id": parent})
    rt.store.jobs.claim(88, config_json='{"provider_id":"old_provider"}', kinds=(JobKind.LLM,))

    q_after_cancel = router.dispatch_api(rt, "POST", f"/api/queue/{jid}/cancel", {}, {})
    item = next(j for j in q_after_cancel["jobs"] if j["id"] == jid)
    assert item["cancel_requested"] is True

    rt.store.jobs.finish(jid, JobStatus.ERROR, error="falha antiga")
    assert (rt.store.jobs.get(jid) or {})["config_json"] == '{"provider_id":"old_provider"}'

    q_after_retry = router.dispatch_api(rt, "POST", f"/api/queue/{jid}/retry", {}, {})
    retried = next(j for j in q_after_retry["jobs"] if j["id"] == jid)
    assert retried["status"] == str(JobStatus.PENDING) and retried["cancel_requested"] is False
    assert (rt.store.jobs.get(jid) or {})["config_json"] is None


def test_rag_status_complete_reindex_routes_and_post_recording_sweep(rt: ServiceRuntime) -> None:
    mid, _parent = _seed_processed_meeting(rt.store, unnamed_voice=False)
    rt.store.providers.ensure_local()
    rt.store.providers.set_role("embed", "local")

    st0 = router.dispatch_api(rt, "GET", "/api/rag/status", {}, {})
    assert st0["eligible_meetings"] == 1 and st0["without_chunks"] == 1
    assert isinstance(st0["estimate"]["text"], str)

    comp = router.dispatch_api(rt, "POST", "/api/rag/complete", {}, {})
    assert comp["enqueued"] == 1
    pending = rt.store.jobs.active(kinds=(JobKind.INDEX,))
    assert len(pending) == 1 and json.loads(pending[0]["params_json"] or "{}").get("force") is True

    # Simula um `index` concluído com vetores adiados durante gravação (`timings_json.index.deferred = 1`)
    idx_id = int(pending[0]["id"])
    rt.store.jobs.claim(99, kinds=(JobKind.INDEX,))
    rt.store.jobs.finish(idx_id, JobStatus.DONE, timings={"index": {"deferred": True}})
    assert rt.store.jobs.deferred_index_meetings() == [mid]

    swept = queue_ops.run_index_sweep(rt)
    assert swept == 1

    # Reindexar tudo marca backfill e enfileira/força as reuniões elegíveis
    reidx = router.dispatch_api(rt, "POST", "/api/rag/reindex", {}, {})
    assert reidx["status"]["eligible_meetings"] == 1
