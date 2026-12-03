"""Testes de serviço HTTP da F6.12: rotas retroativas, saúde de voz, ranking na revisão e liberação de ata adiada."""
from __future__ import annotations

import http.client
import json
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import numpy as np
import pytest

from listener.model import Attribution, ClusterStatus, EmbeddingSource, JobStatus, JobStep, MeetingStatus, SegmentSource
from listener.pipeline import llm_requests
from listener.service.runtime import ServiceRuntime
from listener.service.server import ServiceServer
from listener.store import Store
from listener.store.segments import ClusterInsert, SegmentInsert
from tests.fake_platform import FakePlatform

TEST_AUTH = "tok-f612-test"
MODEL = "pyannote/test-emb"


@pytest.fixture
def svc(tmp_path: Path) -> Iterator[tuple[ServiceServer, ServiceRuntime, Store]]:
    store = Store(tmp_path / "db")
    rt = ServiceRuntime(store, FakePlatform(tmp_path / "plat"))
    server = ServiceServer(rt, token=TEST_AUTH, port=0)
    th = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    th.start()
    try:
        yield server, rt, store
    finally:
        server.shutdown()
        server.server_close()
        th.join(timeout=3)
        rt.shutdown()
        store.close()


def _req(server: ServiceServer, method: str, path: str, body: Any = None, *, auth: str | None = TEST_AUTH) -> tuple[int, Any]:
    parsed = urlparse(server.base_url)
    conn = http.client.HTTPConnection(parsed.hostname or "127.0.0.1", parsed.port or 80, timeout=5)
    data = None if body is None else json.dumps(body).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if auth is not None:
        headers["Authorization"] = f"Bearer {auth}"
    try:
        conn.request(method, path, body=data, headers=headers)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8", errors="replace")
        return resp.status, json.loads(raw) if raw.startswith("{") else raw
    finally:
        conn.close()


def _basis(idx: int, dim: int = 8, jitter: float = 0.0) -> np.ndarray:
    v = np.zeros(dim, dtype=np.float32)
    v[idx % dim] = 1.0
    if jitter:
        v[(idx + 1) % dim] = jitter
    return v / np.linalg.norm(v)


def _seed_meeting_and_profiles(store: Store) -> tuple[int, int, int, int]:
    ana = store.people.create_person("Ana", role="PM")
    bruno = store.people.create_person("Bruno", role="Dev")
    mid = store.create_meeting("Sync Semanal", "ms-teams.exe", None, "")
    store.finish_meeting(mid, 60_000, MeetingStatus.PROCESSED)
    jid = store.jobs.enqueue(mid)
    store.core.execute("UPDATE processing_jobs SET status = ? WHERE id = ?", (str(JobStatus.DONE), jid))
    cid = store.segments.insert_clusters([
        ClusterInsert(mid, jid, "R", "SPK_0", 15_000, _basis(0, jitter=0.05), MODEL, ClusterStatus.UNNAMED),
    ])["SPK_0"]
    store.segments.insert_segments([
        SegmentInsert(mid, jid, "R", 500, 4000, "Vamos revisar o cronograma.", str(Attribution.PYANNOTE),
                      str(SegmentSource.FINAL), "SPK_0", cid, None, None, None, None),
    ])
    for j in (0.0, 0.02, 0.03):
        store.profiles.confirm(ana, MODEL, _basis(0, jitter=j), mid, source=EmbeddingSource.CONFIRM)
    store.profiles.confirm(ana, MODEL, _basis(4), mid, source=EmbeddingSource.CONFIRM)
    store.profiles.confirm(bruno, MODEL, _basis(4), mid, source=EmbeddingSource.CONFIRM)
    return ana, bruno, mid, cid


def test_f612_auth_review_ranking_and_unknown_groups(svc: tuple[ServiceServer, ServiceRuntime, Store]) -> None:
    server, _rt, store = svc
    ana, _bruno, mid, _cid = _seed_meeting_and_profiles(store)
    assert _req(server, "GET", "/api/people/retroactive", auth=None)[0] == 401
    assert _req(server, "GET", "/api/people/voice-health", auth=None)[0] == 401
    code, rev = _req(server, "GET", f"/api/meetings/{mid}/review")
    assert code == 200 and rev["items"][0]["voice_ranking"][0]["person_id"] == ana
    code, unk = _req(server, "GET", "/api/people/unknown")
    assert code == 200 and unk["total_clusters"] == 1 and len(unk["groups"]) == 1


def test_f612_retroactive_confirm_emits_sse_and_releases_deferred_minutes(
    svc: tuple[ServiceServer, ServiceRuntime, Store],
) -> None:
    server, rt, store = svc
    ana, _bruno, mid, cid = _seed_meeting_and_profiles(store)
    store.providers.update_provider("gemini", api_key="fake-key-f612")
    # pedido adiado de ata "quando todos tiverem nome" (B4)
    res_req = llm_requests.request(store, mid, (JobStep.MINUTES,), llm_requests.Mode.NAMES, "teste")
    assert res_req.waiting is True
    assert bool(llm_requests.summary_gate.deferred(store, mid))

    sub = rt.bus.subscribe()
    try:
        code, prev = _req(server, "GET", "/api/people/retroactive")
        assert code == 200 and prev["total"] == 1 and prev["matches"][0]["suggested_person_id"] == ana
        code, ref = _req(server, "POST", "/api/people/retroactive/refresh", {})
        assert code == 200 and ref["updated"] == 1
        code, conf = _req(server, "POST", "/api/people/retroactive/confirm", {
            "items": [{"cluster_id": cid, "person_id": ana}], "learn": False,
        })
        assert code == 200 and conf["confirmed"] == 1 and conf["affected_meetings"] == [mid]
        events = []
        while not sub.empty():
            ev = sub.get_nowait()
            if ev is not None:
                events.append(ev.event)
        assert "people.changed" in events and "meetings.changed" in events
    finally:
        rt.bus.unsubscribe(sub)
    assert not llm_requests.summary_gate.deferred(store, mid)


def test_f612_voice_health_and_sample_invalidation(svc: tuple[ServiceServer, ServiceRuntime, Store]) -> None:
    server, _rt, store = svc
    ana, _bruno, _mid, _cid = _seed_meeting_and_profiles(store)
    code, health = _req(server, "GET", "/api/people/voice-health")
    assert code == 200 and health["total"] == 1 and health["counts_by_person"][str(ana)] == 1
    bad_eid = health["alerts"][0]["embedding_id"]
    code, samp = _req(server, "GET", f"/api/people/{ana}/samples")
    assert code == 200 and any(s["id"] == bad_eid and s["alert"] is not None for s in samp["samples"])
    code, inv = _req(server, "POST", f"/api/people/{ana}/samples/{bad_eid}/invalidate", {})
    assert code == 200 and inv["invalidated"] is True and inv["remaining_samples"] == 3
    code, health2 = _req(server, "GET", f"/api/people/voice-health?person_id={ana}")
    assert code == 200 and health2["total"] == 0
