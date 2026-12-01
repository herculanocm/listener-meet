"""Testes do lote 1A da F6.3 (D-128): consultas agregadas/em lote, import preguiçoso, snapshot enxuto e `people.changed`."""
from __future__ import annotations

import ast
import json
import queue
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import numpy as np

from listener.model import (ActionStatus, Attribution, ClusterStatus, EmbeddingSource, JobStatus, MeetingStatus,
                            ScreenSource, ScreenStatus, SegmentSource, SuggestStatus, SummaryKind)
from listener.pipeline import review
from listener.pipeline.profiles import ClusterData, ProfileMatcher, ProfileRef
from listener.service import ServiceRuntime, ServiceServer, meetings_api, review_people_api
from listener.store import Store
from listener.store.actions import ActionInsert
from listener.store.captions import CaptionInsert
from listener.store.segments import ClusterInsert, SegmentInsert
from listener.store.suggestions import ScreenInsert, SuggestionInsert
from listener.store.summaries import SummaryInsert
from tests.test_service_api import TEST_AUTH, _req, svc  # noqa: F401


@contextmanager
def _trace_sql(store: Store) -> Any:
    queries: list[str] = []
    conn = store.core.conn()
    conn.set_trace_callback(queries.append)
    try:
        yield queries
    finally:
        conn.set_trace_callback(None)


def _drain_events(sub: queue.Queue[Any]) -> list[tuple[str, dict[str, Any]]]:
    items: list[tuple[str, dict[str, Any]]] = []
    while not sub.empty():
        msg = sub.get_nowait()
        if msg is not None:
            items.append((msg.event, msg.data))
    return items


def test_people_meeting_counts_match_meetings_of(svc: tuple[ServiceServer, ServiceRuntime, Store]) -> None:  # noqa: F811
    """1A.1: os 6 ramos de `meetings_of` (falas, clusters, llm_person_id, legendas, ações e expected_people_json) batem."""
    server, _rt, store = svc
    me_id = store.upsert_me("Usuário")
    ana = store.people.create_person("Ana", role="PM")
    bia = store.people.create_person("Bia", role="Eng")
    caio = store.people.create_person("Caio")
    duda = store.people.create_person("Duda")
    elena = store.people.create_person("Elena")
    sem_reuniao = store.people.create_person("Sem Reunião")

    # Reunião 1: Ana (segment + cluster + expected + action), Bia (cluster), Caio (llm_person_id), Duda (caption), Elena (expected)
    m1 = store.create_meeting("R1", "ms-teams.exe", None, None, expected_people_json=json.dumps([me_id, ana, elena, "ignorar"]))
    j1 = store.jobs.enqueue(m1)
    vec = np.ones(4, dtype=np.float32)
    cids1 = store.segments.insert_clusters([
        ClusterInsert(m1, j1, "R", "S0", 12_000, vec, "emb", ClusterStatus.CONFIRMED, ana, 0.9, 0.1),
        ClusterInsert(m1, j1, "R", "S1", 10_000, vec, "emb", ClusterStatus.AUTO, bia, 0.8, 0.1),
        ClusterInsert(m1, j1, "R", "S2", 8_000, vec, "emb", ClusterStatus.UNNAMED, None),
    ])
    store.segments.set_llm_suggestion(cids1["S2"], caio, "Caio", 0.7, "[]")
    store.segments.insert_segments([
        SegmentInsert(m1, j1, "L", 0, 500, "oi", str(Attribution.CHANNEL), str(SegmentSource.FINAL), None, None, me_id),
        SegmentInsert(m1, j1, "R", 600, 1200, "olá", str(Attribution.PYANNOTE), str(SegmentSource.FINAL), "S0", cids1["S0"], ana),
    ])
    store.captions.insert(CaptionInsert(m1, "R", 100, 300, "legenda", duda, "Duda"))
    store.actions.insert_many([ActionInsert(m1, None, "tarefa", "Ana", ana, None, None, None, j1, ActionStatus.OPEN)])
    store.finish_meeting(m1, 1500, MeetingStatus.PROCESSED)

    # Reunião 2: Elena só via action_items, Bia só via expected_people_json, Ana repetida em múltiplos ramos
    m2 = store.create_meeting("R2", "ms-teams.exe", None, None, expected_people_json=json.dumps([bia, bia]))
    j2 = store.jobs.enqueue(m2)
    cids2 = store.segments.insert_clusters([
        ClusterInsert(m2, j2, "R", "S0", 11_000, vec, "emb", ClusterStatus.CONFIRMED, ana, 0.9, 0.1),
    ])
    store.segments.insert_segments([
        SegmentInsert(m2, j2, "R", 0, 500, "fala", str(Attribution.PYANNOTE), str(SegmentSource.FINAL), "S0", cids2["S0"], ana),
    ])
    store.actions.insert_many([ActionInsert(m2, None, "outra", "Elena", elena, None, None, None, j2, ActionStatus.OPEN)])
    store.finish_meeting(m2, 1000, MeetingStatus.REVIEWED)

    code, data = _req(server, "GET", "/api/people")
    assert code == 200
    counts = {int(p["id"]): int(p["meetings_count"]) for p in data["people"]}
    for pid in (me_id, ana, bia, caio, duda, elena, sem_reuniao):
        assert counts[pid] == len(store.people.meetings_of(pid))
    assert counts[ana] == 2 and counts[bia] == 2 and counts[elena] == 2 and counts[sem_reuniao] == 0


def test_list_people_uses_at_most_5_statements(svc: tuple[ServiceServer, ServiceRuntime, Store]) -> None:  # noqa: F811
    """1A.1: `/api/people` executa no máximo 5 instruções SQL independentemente do número de pessoas."""
    _server, rt, store = svc
    store.upsert_me("Usuário")
    for idx in range(25):
        pid = store.people.create_person(f"Pessoa {idx}")
        mid = store.create_meeting(f"Reunião {idx}", "system", None, None, expected_people_json=json.dumps([pid]))
        store.finish_meeting(mid, 1000, MeetingStatus.PROCESSED)

    with _trace_sql(store) as queries:
        res = review_people_api.list_people(rt)
    assert res["total"] == 26
    assert len(queries) <= 5


def test_list_meetings_uses_at_most_20_statements(svc: tuple[ServiceServer, ServiceRuntime, Store]) -> None:  # noqa: F811
    """1A.2: `/api/meetings` com muitas reuniões executa <= 20 instruções SQL e preserva participantes, pendentes e pré-resumo."""
    _server, rt, store = svc
    me_id = store.upsert_me("Eu", role="Diretor")
    ana = store.people.create_person("Ana", role="PM")
    bia = store.people.create_person("Bia", role="Dev")
    vec = np.ones(4, dtype=np.float32)

    mids: list[int] = []
    for idx in range(30):
        mid = store.create_meeting(f"Reunião {idx}", "ms-teams.exe", None, None, language="pt-BR")
        jid = store.jobs.enqueue(mid)
        if idx % 3 != 0:
            store.jobs.finish(jid, JobStatus.DONE)
        pending_voice = idx % 2 == 0
        cids = store.segments.insert_clusters([
            ClusterInsert(mid, jid, "R", "S0", 12_000, vec, "emb", ClusterStatus.CONFIRMED, ana, 0.9, 0.1),
            ClusterInsert(mid, jid, "R", "S1", 9_000, vec, "emb",
                          ClusterStatus.UNNAMED if pending_voice else ClusterStatus.AUTO,
                          None if pending_voice else bia),
        ])
        store.segments.insert_segments([
            SegmentInsert(mid, jid, "L", 0, 400, "Olá", str(Attribution.CHANNEL), str(SegmentSource.FINAL),
                          None, None, me_id, "Diretor"),
            SegmentInsert(mid, jid, "R", 500, 900, "Oi", str(Attribution.PYANNOTE), str(SegmentSource.FINAL),
                          "S0", cids["S0"], ana, "Cargo do Dia"),
            SegmentInsert(mid, jid, "R", 1000, 1400, "Certo", str(Attribution.PYANNOTE), str(SegmentSource.FINAL),
                          "S1", cids["S1"], None if pending_voice else bia),
        ])
        store.summaries.insert(SummaryInsert(
            mid, SummaryKind.PRE_SUMMARY, "{}", f"Pré-resumo {idx}", "gemini", "fake", "pre/1.0", jid, None, "pt-BR",
        ))
        store.finish_meeting(mid, 2000, MeetingStatus.PROCESSED)
        mids.append(mid)

    with _trace_sql(store) as queries:
        res = meetings_api.list_meetings(rt, {})
    assert res["total"] == 30 and len(queries) <= 20
    by_id = {m["id"]: m for m in res["meetings"]}
    assert by_id[mids[0]]["pending_voices"] == 1
    assert by_id[mids[1]]["pending_voices"] == 0
    assert by_id[mids[0]]["participants"] == ["Eu — Diretor", "Ana — Cargo do Dia"]
    assert by_id[mids[1]]["participants"] == ["Eu — Diretor", "Ana — Cargo do Dia", "Bia — Dev"]
    assert by_id[mids[0]]["pre_summary"] == "Pré-resumo 0"
    # Coerência com `review.participants` e `review.review_items`
    for mid in mids[:4]:
        assert by_id[mid]["participants"] == review.participants(store, mid)
        assert by_id[mid]["pending_voices"] == len(review.pending(review.review_items(store, mid)))


def test_recording_snapshot_reads_only_last_80_captions(svc: tuple[ServiceServer, ServiceRuntime, Store]) -> None:  # noqa: F811
    """1A.4: `recording_snapshot` lê só as 80 últimas legendas (`LIMIT 80`) em ordem cronológica."""
    server, rt, store = svc
    store.upsert_me("Eu")
    code, started = _req(server, "POST", "/api/recording/start", {"source_kind": "system", "live_enabled": False})
    assert code == 200
    mid = int(started["meeting_id"])
    for idx in range(150):
        store.captions.insert(CaptionInsert(mid, "R", idx * 1000, idx * 1000 + 800, f"fala {idx}"))

    with _trace_sql(store) as queries:
        snap = rt.recording_snapshot()
    caps = snap["captions"]
    assert len(caps) == 80
    assert [c["text"] for c in caps] == [f"fala {i}" for i in range(70, 150)]
    cap_sql = [q for q in queries if "captions" in q.lower()]
    assert len(cap_sql) == 1 and "LIMIT 80" in cap_sql[0]
    _req(server, "POST", "/api/recording/cancel", {})


def test_snapshot_suggestions_carry_thumb_url_not_base64(svc: tuple[ServiceServer, ServiceRuntime, Store]) -> None:  # noqa: F811
    """1A.4 / Contrato 14: snapshot da gravação manda `screen.thumb_url` em vez de `thumb_b64`."""
    server, _rt, store = svc
    store.upsert_me("Eu")
    code, started = _req(server, "POST", "/api/recording/start", {"source_kind": "system", "live_enabled": False})
    assert code == 200
    mid = int(started["meeting_id"])
    sid_with_thumb = store.suggestions.insert(SuggestionInsert(
        mid, 1000, "fala", None, None, 0, 0, 1000, False, 10, 10, None, "{}", "ok", "gemini", "fake",
        "suggest/1.0", None, 0.0, False, 10, 20, SuggestStatus.OK, None,
    ))
    jpeg = b"\xff\xd8\xff\xe0THUMB\xff\xd9"
    store.suggestions.insert_screen(ScreenInsert(
        sid_with_thumb, ScreenStatus.SENT, ScreenSource.MONITOR, "Monitor 1", 1920, 1080, 1234, 0, jpeg, None,
    ))
    sid_no_thumb = store.suggestions.insert(SuggestionInsert(
        mid, 2000, "fala", None, None, 0, 0, 2000, False, 10, 10, None, "{}", "ok", "gemini", "fake",
        "suggest/1.0", None, 0.0, False, 10, 20, SuggestStatus.OK, None,
    ))
    store.suggestions.insert_screen(ScreenInsert(
        sid_no_thumb, ScreenStatus.EMPTY, ScreenSource.WINDOW, "Teams", 0, 0, 0, 0, None, None,
    ))

    st_code, state = _req(server, "GET", "/api/recording/state")
    assert st_code == 200
    items = state["suggest"]["items"]
    assert len(items) == 2
    assert items[0]["screen"]["thumb_url"] == f"/api/live/suggestions/{sid_with_thumb}/thumb"
    assert "thumb_b64" not in items[0]["screen"]
    assert items[1]["screen"]["thumb_url"] is None
    assert "thumb_b64" not in items[1]["screen"]

    img_code, img_raw = _req(server, "GET", items[0]["screen"]["thumb_url"])
    assert img_code == 200 and img_raw == jpeg
    _req(server, "POST", "/api/recording/cancel", {})


def test_person_ops_emit_people_changed(svc: tuple[ServiceServer, ServiceRuntime, Store]) -> None:  # noqa: F811
    """Contrato 5: criar/atualizar/apagar/mesclar/separar pessoa emite `people.changed {person_id}`, nunca `meetings.changed`."""
    server, rt, store = svc
    sub = rt.bus.subscribe()
    try:
        # 1. Criar
        c1, p1 = _req(server, "POST", "/api/people", {"name": "Ana"})
        assert c1 == 200
        ana_id = int(p1["id"])
        # 2. Atualizar
        c2, _ = _req(server, "PATCH", f"/api/people/{ana_id}", {"role": "PM"})
        assert c2 == 200
        # Preparar amostras para separar e mesclar
        m1 = store.create_meeting("M1", "system", None, None)
        j1 = store.jobs.enqueue(m1)
        vec = np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32)
        cid = store.segments.insert_clusters([ClusterInsert(m1, j1, "R", "S0", 600, vec, "emb-1", ClusterStatus.CONFIRMED, ana_id)])["S0"]
        store.profiles.confirm(ana_id, "emb-1", vec, m1, cluster_id=cid, source=EmbeddingSource.CONFIRM, ref_cos=0.9)
        sample_id = int(store.profiles.list_samples(ana_id)[0]["id"])
        # 3. Separar
        c3, spl = _req(server, "POST", f"/api/people/{ana_id}/split", {"sample_ids": [sample_id], "new_name": "Bia"})
        assert c3 == 200
        bia_id = int(spl["dest_person_id"])
        # 4. Mesclar
        c4, _ = _req(server, "POST", "/api/people/merge", {"source_id": bia_id, "target_id": ana_id})
        assert c4 == 200
        # 5. Apagar (keep_names=True e keep_names=False)
        c5, _ = _req(server, "DELETE", f"/api/people/{ana_id}?keep_names=1")
        c6, _ = _req(server, "DELETE", f"/api/people/{ana_id}")
        assert c5 == 200 and c6 == 200

        events = _drain_events(sub)
        people_events = [d for ev, d in events if ev == "people.changed"]
        assert len(people_events) == 6
        assert [d["person_id"] for d in people_events] == [ana_id, ana_id, ana_id, ana_id, ana_id, ana_id]
        assert not any(ev == "meetings.changed" for ev, _ in events)
    finally:
        rt.bus.unsubscribe(sub)


def test_pending_voices_ignores_the_user_channel_cluster(svc: tuple[ServiceServer, ServiceRuntime, Store]) -> None:  # noqa: F811
    """0.22.1: sem "Você" cadastrado, o runner grava o cluster L/L como `UNNAMED`; a lista não o conta como voz
    pendente, como a revisão (`review.review_items` o exclui), e o rótulo do serviço é o do runner."""
    from listener.pipeline.runner import USER_CLUSTER

    assert meetings_api._USER_CLUSTER == USER_CLUSTER
    _server, rt, store = svc
    vec = np.ones(4, dtype=np.float32)
    mid = store.create_meeting("Sem você", "ms-teams.exe", None, None, language="pt-BR")
    jid = store.jobs.enqueue(mid)
    store.jobs.finish(jid, JobStatus.DONE)
    store.segments.insert_clusters([
        ClusterInsert(mid, jid, "L", USER_CLUSTER, 20_000, vec, "emb", ClusterStatus.UNNAMED, None),
        ClusterInsert(mid, jid, "R", "S0", 9_000, vec, "emb", ClusterStatus.UNNAMED, None),
    ])
    store.finish_meeting(mid, 2000, MeetingStatus.PROCESSED)

    row = next(m for m in meetings_api.list_meetings(rt, {})["meetings"] if m["id"] == mid)
    assert row["pending_voices"] == len(review.pending(review.review_items(store, mid))) == 1


def test_profiles_lazy_scipy_import_and_matcher_works() -> None:
    """1A.3: `listener/pipeline/profiles.py` não importa `scipy` no nível do módulo e continua casando perfis."""
    path = Path(__file__).resolve().parent.parent / "listener" / "pipeline" / "profiles.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    top_mods: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.Import):
            top_mods.extend(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            top_mods.append(node.module.split(".")[0])
    assert "scipy" not in top_mods

    matcher = ProfileMatcher(threshold=0.6, margin=0.05, min_speech_ms=1000)
    res = matcher.match(
        [ClusterData("SPK_0", 12_000, np.array([1.0, 0.0], dtype=np.float32), 3)],
        [ProfileRef(1, 10, np.array([1.0, 0.0], dtype=np.float32), name="Ana")],
    )
    assert len(res) == 1 and res[0].status == ClusterStatus.AUTO and res[0].person_id == 10
