"""Testes da Etapa 1 da F6.7 (Item B): edições de reunião e revisão publicam `meetings.changed {meeting_id}`."""
from __future__ import annotations

import json
import queue
from pathlib import Path
from typing import Any

import numpy as np

from listener.model import ActionStatus, ClusterStatus, JobStatus, MeetingStatus, SummaryKind
from listener.service import ServiceRuntime, copilot_api, meetings_api, review_people_api
from listener.store import Store
from listener.store.actions import ActionInsert
from listener.store.segments import ClusterInsert, SegmentInsert
from listener.store.summaries import SummaryInsert
from tests.fake_platform import FakePlatform


def _drain(q: queue.Queue[Any]) -> list[tuple[str, dict[str, Any]]]:
    out: list[tuple[str, dict[str, Any]]] = []
    while True:
        try:
            msg = q.get_nowait()
        except queue.Empty:
            return out
        if msg is not None:
            out.append((str(msg.event), dict(msg.data)))


def _seed_meeting_with_voices(store: Store) -> tuple[int, int, int, int, int, int, int, int]:
    """Cria reunião processada com ata, ação e 4 clusters de voz pendentes."""
    mid = store.create_meeting("Original", "ms-teams.exe", None, "Ana")
    store.finish_meeting(mid, 60_000, MeetingStatus.PROCESSED)
    jid = store.jobs.enqueue(mid)
    store.jobs.claim(pid=1, kinds=("meeting",))
    store.jobs.finish(jid, JobStatus.DONE)
    p_ana = store.people.create_person("Ana", role="PM")
    vec = np.ones(8, dtype=np.float32) / np.sqrt(8.0)
    cids = store.segments.insert_clusters([
        ClusterInsert(mid, jid, "R", "SPK_0", 12_000, vec, "m", ClusterStatus.AMBIGUOUS, p_ana, 0.55, 0.02),
        ClusterInsert(mid, jid, "R", "SPK_1", 10_000, vec, "m", ClusterStatus.UNNAMED, None, None, None),
        ClusterInsert(mid, jid, "R", "SPK_2", 9_000, vec, "m", ClusterStatus.UNNAMED, None, None, None),
        ClusterInsert(mid, jid, "R", "SPK_3", 8_000, vec, "m", ClusterStatus.UNNAMED, None, None, None),
    ])
    sid = store.summaries.insert(SummaryInsert(
        meeting_id=mid, kind=SummaryKind.MINUTES, data_json="{}", text_llm="## Ata\nOriginal",
        provider="gemini", model="flash", prompt_version="minutes/2.2", job_id=jid, call_id=None, language="pt-BR",
    ))
    store.actions.insert_many([ActionInsert(
        meeting_id=mid, summary_id=sid, text="Enviar relatório", owner_text="Ana",
        owner_person_id=p_ana, due="2099-12-31", t_ms=100, segment_id=None, job_id=jid, status=ActionStatus.OPEN,
    )])
    aid = int(store.actions.list_for_meeting(mid)[0]["id"])
    return mid, p_ana, aid, jid, cids["SPK_0"], cids["SPK_1"], cids["SPK_2"], cids["SPK_3"]


def test_meeting_edits_publish_meetings_changed_with_meeting_id(tmp_path: Path) -> None:
    """Editar título, objetivo, resumo/ata, marcador e ação publica `meetings.changed` com `meeting_id`."""
    store = Store(tmp_path / "db")
    rt = ServiceRuntime(store, FakePlatform(tmp_path / "plat"))
    q = rt.bus.subscribe()
    try:
        mid, _p_ana, aid, *_ = _seed_meeting_with_voices(store)
        _drain(q)

        meetings_api.update_meeting(rt, mid, {"title": "Título Novo"})
        assert _drain(q) == [("meetings.changed", {"meeting_id": mid})]

        meetings_api.update_meeting(rt, mid, {"goal": "Fechar escopo"})
        assert _drain(q) == [("meetings.changed", {"meeting_id": mid})]

        meetings_api.update_meeting(rt, mid, {"language": "en-US"})
        evs_lang = _drain(q)
        assert ("meetings.changed", {"meeting_id": mid}) in evs_lang
        assert any(ev == "queue.changed" and data.get("meeting_id") == mid for ev, data in evs_lang)

        meetings_api.update_meeting(rt, mid, {})
        assert _drain(q) == []

        version = meetings_api.get_meeting_detail(rt, mid)["summaries"]["minutes"]["version"]
        meetings_api.edit_summary(rt, mid, str(SummaryKind.MINUTES), {"text": "## Ata\nEditada", "version": version})
        assert _drain(q) == [("meetings.changed", {"meeting_id": mid})]

        meetings_api.add_meeting_marker(rt, mid, {"t_ms": 5000, "note": "Decisão chave"})
        assert _drain(q) == [("meetings.changed", {"meeting_id": mid})]

        meetings_api.update_action(rt, aid, {"status": str(ActionStatus.DONE), "text": "Relatório enviado"})
        assert _drain(q) == [("meetings.changed", {"meeting_id": mid})]
    finally:
        rt.bus.unsubscribe(q)
        rt.shutdown()


def test_review_operations_publish_meetings_changed_and_people_changed_on_new_person(tmp_path: Path) -> None:
    """Confirmar, criar pessoa, mesclar, ignorar e concluir revisão publicam `meetings.changed {meeting_id}`."""
    store = Store(tmp_path / "db")
    rt = ServiceRuntime(store, FakePlatform(tmp_path / "plat"))
    q = rt.bus.subscribe()
    try:
        mid, p_ana, _aid, _jid, c1, c2, c3, c4 = _seed_meeting_with_voices(store)
        _drain(q)

        review_people_api.confirm_voice(rt, mid, {"cluster_id": c1, "person_id": p_ana})
        evs_c1 = _drain(q)
        assert ("meetings.changed", {"meeting_id": mid, "person_id": p_ana}) in evs_c1
        assert ("people.changed", {"person_id": p_ana}) in evs_c1

        res_new = review_people_api.confirm_voice(rt, mid, {"cluster_id": c2, "mode": "new", "name": "Carlos", "role": "Dev"})
        new_pid = int(res_new["person_id"])
        evs_new = _drain(q)
        assert ("meetings.changed", {"meeting_id": mid, "person_id": new_pid}) in evs_new
        assert ("people.changed", {"person_id": new_pid}) in evs_new

        review_people_api.merge_voice(rt, mid, {"cluster_id": c3, "into_cluster_id": c1})
        evs_merge = _drain(q)
        assert ("meetings.changed", {"meeting_id": mid}) in evs_merge
        assert ("people.changed", {"meeting_id": mid}) in evs_merge

        review_people_api.ignore_voice(rt, mid, {"cluster_id": c4})
        evs_ign = _drain(q)
        assert ("meetings.changed", {"meeting_id": mid}) in evs_ign
        assert ("people.changed", {"meeting_id": mid}) in evs_ign
        # Última voz pendente resolvida: status promove automaticamente para `revisada`
        assert str((store.get_meeting(mid) or {})["status"]) == str(MeetingStatus.REVIEWED)

        review_people_api.finish_review(rt, mid)
        assert ("meetings.changed", {"meeting_id": mid}) in _drain(q)
    finally:
        rt.bus.unsubscribe(q)
        rt.shutdown()


def test_confirming_all_voices_updates_transcript_merged_segments_status_and_export(tmp_path: Path) -> None:
    """Confirmar vozes (incluindo alvo com cluster mesclado) atualiza transcrição, lista, exportação e status `revisada`."""
    store = Store(tmp_path / "db")
    rt = ServiceRuntime(store, FakePlatform(tmp_path / "plat"))
    try:
        mid, p_ana, _aid, jid, c1, c2, c3, c4 = _seed_meeting_with_voices(store)
        store.segments.insert_segments([
            SegmentInsert(mid, jid, "R", 0, 3000, "Fala da voz 1", "pyannote", "final", "SPK_0", c1),
            SegmentInsert(mid, jid, "R", 3500, 6000, "Fala da voz 2", "pyannote", "final", "SPK_1", c2),
            SegmentInsert(mid, jid, "R", 6500, 9000, "Fala mesclada na voz 2", "pyannote", "final", "SPK_2", c3),
            SegmentInsert(mid, jid, "R", 9500, 12000, "Ruído ignorado", "pyannote", "final", "SPK_3", c4),
        ])
        # Mescla c3 -> c2 ANTES de confirmar c2, e depois confirma c2 como nova pessoa "Bruno"
        review_people_api.merge_voice(rt, mid, {"cluster_id": c3, "into_cluster_id": c2})
        review_people_api.confirm_voice(rt, mid, {"cluster_id": c1, "person_id": p_ana})
        res_bruno = review_people_api.confirm_voice(rt, mid, {"cluster_id": c2, "mode": "new", "name": "Bruno", "role": "CTO"})
        bruno_id = int(res_bruno["person_id"])
        assert str((store.get_meeting(mid) or {})["status"]) == str(MeetingStatus.PROCESSED)  # c4 ainda pendente

        # Resolve última voz pendente (c4) -> promove automaticamente para `revisada` e indexa sem atraso
        review_people_api.ignore_voice(rt, mid, {"cluster_id": c4})
        detail = meetings_api.get_meeting_detail(rt, mid)
        assert detail["pending_voices"] == 0 and detail["status"] == str(MeetingStatus.REVIEWED)

        listed = meetings_api.list_meetings(rt, {})["meetings"][0]
        assert listed["pending_voices"] == 0 and listed["status"] == str(MeetingStatus.REVIEWED)

        rows = meetings_api.get_transcript(rt, mid, {})["rows"]
        assert [r["name"] for r in rows[:3]] == ["Ana", "Bruno", "Bruno"]
        assert [r["cluster_id"] for r in rows[:4]] == [c1, c2, c3, c4]
        # Segmento do cluster mesclado (c3) também ganhou person_id e role_at_time no SQLite
        segs = store.segments.list_segments_light(mid, jid)
        seg_c3 = next(s for s in segs if s["cluster_id"] == c3)
        assert seg_c3["person_id"] == bruno_id and seg_c3["role_at_time"] == "CTO"
        assert mid in store.people.meetings_of(bruno_id)

        opts = rt.exports.options(mid)
        assert opts["blocking_voices"] == 0
        assert store.jobs.active(kinds=("index",), due_only=True)
    finally:
        rt.shutdown()


def test_generation_chat_and_cross_meeting_proposal_publish_meetings_changed(tmp_path: Path, monkeypatch: Any) -> None:
    """Pedido de geração, chat da reunião e aceite de proposta de outra reunião publicam `meetings.changed`."""
    monkeypatch.setenv("LISTENER_LLM", "fake")
    store = Store(tmp_path / "db")
    store.upsert_provider("gemini", "gemini", api_key="fake-test-key")
    store.set_setting("llm.active_provider", "gemini")
    rt = ServiceRuntime(store, FakePlatform(tmp_path / "plat"))
    q = rt.bus.subscribe()
    try:
        mid1, p_ana, aid1, jid1, *_ = _seed_meeting_with_voices(store)
        store.segments.insert_segments([
            SegmentInsert(mid1, jid1, "R", 0, 4000, "Vamos fechar o escopo hoje.", None, None, None),
        ])
        mid2 = store.create_meeting("Segunda", "ms-teams.exe", None, "Ana")
        store.finish_meeting(mid2, 30_000, MeetingStatus.PROCESSED)
        jid2 = store.jobs.enqueue(mid2)
        store.jobs.claim(pid=1, kinds=("meeting",))
        store.jobs.finish(jid2, JobStatus.DONE)
        proposal_json = json.dumps({
            "resolved_actions": [
                {"action_id": aid1, "status": "feita", "reason": "concluída", "segment_ids": [],
                 "text": "Enviar relatório", "owner": "Ana", "meeting_title": "Original"},
            ]
        })
        store.summaries.insert(SummaryInsert(
            meeting_id=mid2, kind=SummaryKind.MINUTES,
            data_json=proposal_json,
            text_llm="## Ata 2", provider="gemini", model="flash", prompt_version="minutes/2.2",
            job_id=jid2, call_id=None, language="pt-BR",
        ))
        assert p_ana > 0
        _drain(q)

        gen = meetings_api.request_generation(rt, mid1, {"species": "summary", "mode": "now"})
        assert not gen.get("refused")
        assert ("meetings.changed", {"meeting_id": mid1}) in _drain(q)

        chat_res = meetings_api.post_meeting_chat(rt, mid1, {"question": "O que decidimos?"})
        assert not chat_res.get("error")
        assert ("meetings.changed", {"meeting_id": mid1}) in _drain(q)

        copilot_api.accept_action_proposal(rt, mid2, aid1, {"status": str(ActionStatus.DONE)})
        evs = _drain(q)
        assert ("meetings.changed", {"meeting_id": mid1, "reconciled_from": mid2}) in evs
        assert ("meetings.changed", {"meeting_id": mid2}) in evs
    finally:
        rt.bus.unsubscribe(q)
        rt.shutdown()
