"""Testes da F6.15: exclusão segura unitária e ações em massa na tela Reuniões (`POST /api/meetings/bulk`)."""
from __future__ import annotations

import logging
import queue
import shutil
import subprocess
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from listener.capture.audio import encode_flac
from listener.model import (
    AppState,
    Attribution,
    ClusterStatus,
    EmbeddingSource,
    JobStatus,
    LlmCallStatus,
    MeetingStatus,
    SegmentSource,
    SummaryKind,
)
from listener.pipeline.delete import GONE_TEXT, RECORDING_TEXT
from listener.service import ServiceRuntime, ServiceServer, meetings_bulk_api
from listener.service.runtime import ActiveSession
from listener.store import Store, space
from listener.store.actions import ActionInsert
from listener.store.llm_calls import LlmCallInsert
from listener.store.screen_chapters import ScreenChapterInsert
from listener.store.segments import ClusterInsert, SegmentInsert
from listener.store.summaries import SummaryInsert
from tests.log_privacy import FORBIDDEN, leaks
from tests.test_service_api import _req, svc  # noqa: F401


def _drain(q: queue.Queue[Any]) -> list[tuple[str, dict[str, Any]]]:
    out: list[tuple[str, dict[str, Any]]] = []
    while True:
        try:
            msg = q.get_nowait()
        except queue.Empty:
            return out
        if msg is not None:
            out.append((str(msg.event), dict(msg.data)))


def _seed_meeting(
    store: Store,
    title: str = "Alinhamento",
    *,
    status: MeetingStatus = MeetingStatus.PROCESSED,
    with_screen: bool = False,
    with_voice: bool = False,
    series_id: int | None = None,
) -> tuple[int, int | None]:
    mid = store.create_meeting(title, "ms-teams.exe", None, "Ana", language="pt-BR", series_id=series_id)
    samples = (np.sin(np.linspace(0, 40, 8000)).astype(np.float32) * 0.2)
    store.insert_chunk(mid, "L", 0, 0, 8000, 16000, 0, encode_flac(samples, 16000))
    if with_screen:
        store.screen.ensure_file(mid)
        store.screen.insert_chunk(mid, idx=0, t_start_ms=0, t_end_ms=1000, frames=1, width=640, height=360, codec="h264", data=b"mp4")
        store.screen_chapters.replace_for_meeting(
            mid, [ScreenChapterInsert(idx=0, t_ms=0, chunk_idx=0, width=320, height=180, diff_score=0.5, jpeg=b"jpg")],
        )
    store.finish_meeting(mid, 1000, status)
    pid: int | None = None
    if with_voice:
        pid = store.people.create_person("Ana Martins", role="PM")
        jid = store.jobs.enqueue(mid)
        store.jobs.finish(jid, JobStatus.DONE)
        vec = np.ones(8, dtype=np.float32)
        cid = store.segments.insert_clusters([
            ClusterInsert(mid, jid, "R", "S0", 800, vec, "fake-emb", ClusterStatus.CONFIRMED, pid, 0.9, 0.2),
        ])["S0"]
        store.segments.insert_segments([
            SegmentInsert(mid, jid, "R", 0, 500, "Olá", str(Attribution.PYANNOTE), str(SegmentSource.FINAL), "S0", cid, pid),
        ])
        store.profiles.confirm(pid, "fake-emb", vec, mid, cluster_id=cid, source=EmbeddingSource.CONFIRM, ref_cos=0.9)
        store.llm_calls.insert(LlmCallInsert(
            mid, jid, "minutes", "gemini", "flash", "minutes/2.0", None, 100, 20, 0, 0, 0.02, 10,
            LlmCallStatus.OK, request={"q": 1}, response={"r": 2},
        ))
        sid = store.summaries.insert(SummaryInsert(mid, SummaryKind.MINUTES, "{}", "## Ata", "gemini", "flash", "m/1", jid, None, "pt-BR"))
        store.actions.insert_many([ActionInsert(mid, sid, "Enviar ata", "Ana", pid, None, None, None, jid)])
    return mid, pid


def test_delete_single_meeting_preserves_profiles_cancels_jobs_and_rejects_recording(
    svc: tuple[ServiceServer, ServiceRuntime, Store],  # noqa: F811
) -> None:
    """`DELETE /api/meetings/{id}` apaga dados preservando perfis/custos, cancela jobs e recusa gravação/SAVING com 409."""
    server, rt, store = svc
    mid, pid = _seed_meeting(store, "Comitê Sigiloso", with_screen=True, with_voice=True)
    assert pid is not None
    pending_jid = store.jobs.enqueue(mid)
    rec_mid, _ = _seed_meeting(store, "Gravando Agora", status=MeetingStatus.RECORDING)

    code_404, _ = _req(server, "DELETE", "/api/meetings/99999")
    assert code_404 == 404

    code_409, data_409 = _req(server, "DELETE", f"/api/meetings/{rec_mid}")
    assert code_409 == 409 and RECORDING_TEXT in data_409["error"]
    assert store.get_meeting(rec_mid) is not None

    # Sessão ativa em SAVING também deve ser recusada com 409 mesmo que o status no banco tenha mudado
    sav_mid, _ = _seed_meeting(store, "Salvando Agora", status=MeetingStatus.RECORDED)
    with rt._lock:
        rt._state = AppState.SAVING
        rt._session = ActiveSession(recorder=object(), meeting_id=sav_mid, title="Salvando Agora", screen_monitor=None)  # type: ignore[arg-type]
    try:
        code_sav, _ = _req(server, "DELETE", f"/api/meetings/{sav_mid}")
        assert code_sav == 409
    finally:
        with rt._lock:
            rt._state = AppState.IDLE
            rt._session = None

    q = rt.bus.subscribe()
    try:
        code_ok, res = _req(server, "DELETE", f"/api/meetings/{mid}")
        assert code_ok == 200 and res["deleted"] is True and res["cancelled_jobs"] >= 1
        events = _drain(q)
        assert ("meetings.changed", {"deleted_id": mid}) in events
        assert ("queue.changed", {"deleted_id": mid}) in events
    finally:
        rt.bus.unsubscribe(q)
        meetings_bulk_api.stop_space_reclaim(rt)

    assert store.get_meeting(mid) is None
    assert store.jobs.get(pending_jid) is None
    assert store.people.get_person(pid) is not None
    samples = store.profiles.list_samples(pid)
    assert len(samples) == 1 and samples[0]["cluster_id"] is None and samples[0]["segment_id"] is None
    assert len(store._q("SELECT id, meeting_id, cost_usd FROM llm_calls")) == 1
    assert store._q("SELECT id, meeting_id, cost_usd FROM llm_calls")[0]["meeting_id"] is None


def test_bulk_delete_handles_partial_failures_and_validation(
    svc: tuple[ServiceServer, ServiceRuntime, Store],  # noqa: F811
) -> None:
    """`POST /api/meetings/bulk` `delete` exclui elegíveis, relata recusas e emite 1 único `meetings.changed`."""
    server, rt, store = svc
    m1, _ = _seed_meeting(store, "Reunião Um")
    m2, _ = _seed_meeting(store, "Reunião Dois")
    m_rec, _ = _seed_meeting(store, "Reunião Gravando", status=MeetingStatus.PAUSED)

    for bad in (
        {"action": "nope", "meeting_ids": [m1]},
        {"action": "delete", "meeting_ids": []},
        {"action": "delete", "meeting_ids": [True]},
        {"action": "delete", "meeting_ids": list(range(1, 205))},
    ):
        c_bad, _ = _req(server, "POST", "/api/meetings/bulk", bad)
        assert c_bad == 400

    q = rt.bus.subscribe()
    try:
        code, res = _req(server, "POST", "/api/meetings/bulk", {
            "action": "delete",
            "meeting_ids": [m1, m1, m_rec, m2, 99999],
        })
        assert code == 200
        assert res["action"] == "delete" and res["total"] == 4 and res["succeeded"] == 2 and res["failed"] == 2
        by_id = {int(r["meeting_id"]): r for r in res["results"]}
        assert by_id[m1]["ok"] is True and by_id[m2]["ok"] is True
        assert by_id[m_rec]["ok"] is False and RECORDING_TEXT in by_id[m_rec]["message"]
        assert by_id[99999]["ok"] is False and GONE_TEXT in by_id[99999]["message"]
        evs = [e for e in _drain(q) if e[0] == "meetings.changed"]
        assert evs == [("meetings.changed", {"deleted_ids": [m1, m2]})]
    finally:
        rt.bus.unsubscribe(q)
        meetings_bulk_api.stop_space_reclaim(rt)

    assert store.get_meeting(m1) is None and store.get_meeting(m2) is None
    assert store.get_meeting(m_rec) is not None


def test_bulk_set_series_and_reprocess(
    svc: tuple[ServiceServer, ServiceRuntime, Store],  # noqa: F811
    monkeypatch: Any,
) -> None:
    """`set_series` e `reprocess` em lote atualizam/enfileiram e coalescem eventos SSE."""
    server, rt, store = svc
    monkeypatch.setattr(rt, "launch_worker", lambda **_kw: False)
    s1 = store.series.create("Projeto Alfa")
    m1, _ = _seed_meeting(store, "Alfa 1")
    m2, _ = _seed_meeting(store, "Alfa 2")
    m_rec, _ = _seed_meeting(store, "Gravando", status=MeetingStatus.RECORDING)

    c_bad, _ = _req(server, "POST", "/api/meetings/bulk", {"action": "set_series", "meeting_ids": [m1], "series_id": 9999})
    assert c_bad == 400

    q = rt.bus.subscribe()
    try:
        c1, r1 = _req(server, "POST", "/api/meetings/bulk", {"action": "set_series", "meeting_ids": [m1, m2], "series_id": s1})
        assert c1 == 200 and r1["succeeded"] == 2 and r1["failed"] == 0
        evs1 = _drain(q)
        assert ("series.changed", {"series_id": s1, "meeting_ids": [m1, m2]}) in evs1
        assert ("meetings.changed", {"meeting_ids": [m1, m2], "series_id": s1}) in evs1

        c2, r2 = _req(server, "POST", "/api/meetings/bulk", {"action": "set_series", "meeting_ids": [m1], "series_id": None})
        assert c2 == 200 and r2["succeeded"] == 1
        assert (store.get_meeting(m1) or {}).get("series_id") is None
        assert (store.get_meeting(m2) or {}).get("series_id") == s1
        _drain(q)

        c3, r3 = _req(server, "POST", "/api/meetings/bulk", {"action": "reprocess", "meeting_ids": [m1, m2, m_rec]})
        assert c3 == 200 and r3["succeeded"] == 2 and r3["failed"] == 1
        evs3 = _drain(q)
        assert ("queue.changed", {"meeting_ids": [m1, m2]}) in evs3
        assert ("meetings.changed", {"meeting_ids": [m1, m2]}) in evs3
    finally:
        rt.bus.unsubscribe(q)


def test_bulk_delete_screen_updates_has_screen_in_list(
    svc: tuple[ServiceServer, ServiceRuntime, Store],  # noqa: F811
) -> None:
    """`delete_screen` remove pedaços/capítulos e `GET /api/meetings` passa a retornar `has_screen: false`."""
    server, rt, store = svc
    m_screen, _ = _seed_meeting(store, "Com Tela", with_screen=True)
    m_plain, _ = _seed_meeting(store, "Sem Tela", with_screen=False)
    m_rec, _ = _seed_meeting(store, "Gravando Tela", status=MeetingStatus.RECORDING, with_screen=True)

    c_list1, d_list1 = _req(server, "GET", "/api/meetings")
    assert c_list1 == 200
    by_id1 = {int(m["id"]): m for m in d_list1["meetings"]}
    assert by_id1[m_screen]["has_screen"] is True and by_id1[m_plain]["has_screen"] is False

    try:
        c_bulk, r_bulk = _req(server, "POST", "/api/meetings/bulk", {
            "action": "delete_screen",
            "meeting_ids": [m_screen, m_plain, m_rec],
        })
        assert c_bulk == 200 and r_bulk["succeeded"] == 2 and r_bulk["failed"] == 1
    finally:
        meetings_bulk_api.stop_space_reclaim(rt)

    c_list2, d_list2 = _req(server, "GET", "/api/meetings")
    assert c_list2 == 200
    by_id2 = {int(m["id"]): m for m in d_list2["meetings"]}
    assert by_id2[m_screen]["has_screen"] is False
    assert store.get_meeting(m_screen) is not None
    assert store.screen.list_chunks(m_screen) == []
    assert store.screen_chapters.list_for_meeting(m_screen) == []
    # Como m_rec está gravando, `free_pending` mantém o arquivo pendente para não disputar I/O com a gravação.
    assert space.pending(store.core) == [store.screen.file_for(m_screen)]


def test_bulk_and_delete_privacy_in_logs(
    svc: tuple[ServiceServer, ServiceRuntime, Store],  # noqa: F811
    caplog: Any,
) -> None:
    """Logs nunca vazam título de reunião, nome de série nem nome de pessoa (AST + caplog)."""
    root = Path(__file__).resolve().parent.parent
    for rel in (
        "listener/service/meetings_bulk_api.py",
        "listener/service/meetings_api.py",
        "listener/service/meetings_list.py",
    ):
        assert leaks(root / rel, FORBIDDEN) == []

    server, rt, store = svc
    hidden_title = "Orçamento Privado X9"
    hidden_series = "Série Privada Y7"
    sid = store.series.create(hidden_series)
    m1, _ = _seed_meeting(store, hidden_title, with_voice=True)
    m2, _ = _seed_meeting(store, f"{hidden_title} 2")

    with caplog.at_level(logging.INFO, logger="listener"):
        _req(server, "POST", "/api/meetings/bulk", {"action": "set_series", "meeting_ids": [m1], "series_id": sid})
        _req(server, "POST", "/api/meetings/bulk", {"action": "delete", "meeting_ids": [m1]})
        _req(server, "DELETE", f"/api/meetings/{m2}")
        meetings_bulk_api.stop_space_reclaim(rt)

    joined = "\n".join(rec.getMessage() for rec in caplog.records)
    assert hidden_title not in joined
    assert hidden_series not in joined
    assert "Ana Martins" not in joined


def test_meeting_events_classifier_avoids_other_meeting_fetches() -> None:
    """Critério 4: `classifyMeetingsChanged` e assinantes de reunião ignoram lotes de outras reuniões."""
    root = Path(__file__).resolve().parent.parent
    for rel in (
        "ui/src/pages/meeting/useMeetingData.ts",
        "ui/src/pages/meeting/useScreenPlayback.ts",
        "ui/src/components/MeetingExportMenu.tsx",
        "ui/src/components/PlayerDock.tsx",
    ):
        assert "classifyMeetingsChanged" in (root / rel).read_text(encoding="utf-8"), rel

    node = shutil.which("node")
    if node is None:
        pytest.skip("node ausente para testar TypeScript")
    mod = (root / "ui/src/lib/meetingEvents.ts").as_uri()
    script = (
        f"import assert from 'node:assert/strict';"
        f"const m = await import({mod!r});"
        f"assert.equal(m.classifyMeetingsChanged(10, {{deleted_ids: [1, 2]}}), 'ignore');"
        f"assert.equal(m.classifyMeetingsChanged(2, {{deleted_ids: [1, 2]}}), 'deleted');"
        f"assert.equal(m.classifyMeetingsChanged(10, {{meeting_ids: [1, 2]}}), 'ignore');"
        f"assert.equal(m.classifyMeetingsChanged(2, {{meeting_ids: [1, 2]}}), 'changed');"
        f"assert.equal(m.classifyMeetingsChanged(10, {{deleted_id: 2}}), 'ignore');"
        f"assert.equal(m.classifyMeetingsChanged(2, {{deleted_id: 2}}), 'deleted');"
        f"assert.equal(m.classifyMeetingsChanged(10, {{meeting_id: 2}}), 'ignore');"
        f"assert.equal(m.classifyMeetingsChanged(10, {{}}), 'changed');"
        f"assert.equal(m.isSeriesEventRelevant(10, {{meeting_ids: [1, 2]}}), false);"
        f"assert.equal(m.isSeriesEventRelevant(2, {{meeting_ids: [1, 2]}}), true);"
    )
    proc = subprocess.run([node, "--input-type=module", "-e", script], capture_output=True, text=True, check=False)  # noqa: S603
    assert proc.returncode == 0, proc.stderr or proc.stdout
