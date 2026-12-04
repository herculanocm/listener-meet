"""Testes de serviço HTTP da F6.11: `/api/series`, filtros `series_id`, SSE e pré-voo."""
from __future__ import annotations

import http.client
import json
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import pytest

from listener.model import ActionStatus, Attribution, JobStatus, MeetingStatus, SegmentSource, SummaryKind, SummaryStatus
from listener.service.runtime import ServiceRuntime
from listener.service.server import ServiceServer
from listener.store import Store
from listener.store.actions import ActionInsert
from listener.store.rag import ChunkInsert
from listener.store.segments import SegmentInsert
from listener.store.summaries import SummaryInsert
from tests.fake_platform import FakePlatform

TEST_AUTH = "tok-f611-test"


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


def _seed_meeting(store: Store, title: str, text: str, series_id: int) -> int:
    mid = store.create_meeting(title, "teams", None, None, series_id=series_id)
    store.finish_meeting(mid, 60_000, MeetingStatus.PROCESSED)
    jid = store.jobs.enqueue(mid)
    store.core.execute("UPDATE processing_jobs SET status = ? WHERE id = ?", (str(JobStatus.DONE), jid))
    store.segments.insert_segments([
        SegmentInsert(mid, jid, "L", 0, 5000, text, str(Attribution.CHANNEL),
                      str(SegmentSource.FINAL), None, None, None, None, None, None),
    ])
    sum_id = store.summaries.insert(SummaryInsert(
        mid, SummaryKind.MINUTES, json.dumps({"open_points": [{"text": f"Ponto {mid}"}]}),
        "ata", "fake", "fake", "minutes/2.2", jid, None, "pt", SummaryStatus.CURRENT,
    ))
    store.actions.insert_many([
        ActionInsert(mid, sum_id, f"Ação {mid}", "Ana", None, "2026-01-01", 1000, None, jid, ActionStatus.OPEN),
    ])
    store.rag.insert_chunks([
        ChunkInsert(mid, "transcricao", 0, 5000, None, None, title, "Eu", (), text, f"h{mid}", jid),
    ])
    return mid


def test_series_crud_conflict_409_validation_and_sse(svc: tuple[ServiceServer, ServiceRuntime, Store]) -> None:
    server, rt, store = svc
    q = rt.bus.subscribe()
    try:
        assert _req(server, "GET", "/api/series", auth=None)[0] == 401
        code, empty = _req(server, "GET", "/api/series")
        assert code == 200 and empty["series"] == []

        code, created = _req(server, "POST", "/api/series", {
            "name": "Weekly Produto", "description": "Sync semanal", "glossary": "OKR, NPS",
            "default_participants": "Ana, Carlos", "minutes_template": "tecnica",
        })
        assert code == 200 and created["series"]["name"] == "Weekly Produto"
        sid = int(created["series"]["id"])

        assert _req(server, "POST", "/api/series", {"name": "weekly produto"})[0] == 409
        assert _req(server, "POST", "/api/series", {"name": "   "})[0] == 400
        assert _req(server, "POST", "/api/series", {"name": "Bad Tpl", "minutes_template": 123})[0] == 400

        sid2 = int(_req(server, "POST", "/api/series", {"name": "Outra"})[1]["series"]["id"])
        assert _req(server, "PATCH", f"/api/series/{sid2}", {"name": "WEEKLY PRODUTO"})[0] == 409
        code, upd = _req(server, "PATCH", f"/api/series/{sid}", {"description": "Nova descrição"})
        assert code == 200 and upd["series"]["description"] == "Nova descrição"

        mid = store.create_meeting("M1", "teams", None, None, series_id=sid)
        code, deleted = _req(server, "DELETE", f"/api/series/{sid}")
        assert code == 200 and deleted["deleted"] is True and deleted["unlinked_meetings"] == 1
        assert store.get_meeting(mid)["series_id"] is None and _req(server, "DELETE", f"/api/series/{sid}")[0] == 404

        events: list[str] = []
        while not q.empty():
            events.append(q.get_nowait().event)
        assert "series.changed" in events and "meetings.changed" in events
    finally:
        rt.bus.unsubscribe(q)


def test_series_filters_across_meetings_actions_and_search(svc: tuple[ServiceServer, ServiceRuntime, Store]) -> None:
    server, _rt, store = svc
    sid_a = store.series.create("Projeto Alpha", glossary="WAL, FTS5")
    sid_b = store.series.create("Projeto Beta")
    sid_empty = store.series.create("Vazia")
    m1 = _seed_meeting(store, "Alpha #1", "decisão sobre pipeline alpha", sid_a)
    m2 = _seed_meeting(store, "Beta #1", "decisão sobre pipeline beta", sid_b)

    code, listed = _req(server, "GET", f"/api/meetings?series_id={sid_a}")
    assert code == 200 and [m["id"] for m in listed["meetings"]] == [m1]
    assert listed["meetings"][0]["series_id"] == sid_a and listed["meetings"][0]["series_name"] == "Projeto Alpha"

    code, acts = _req(server, "GET", f"/api/actions?series_id={sid_a}")
    assert code == 200 and [a["meeting_id"] for a in acts["actions"]] == [m1]
    assert acts["actions"][0]["series_name"] == "Projeto Alpha"

    code, srch = _req(server, "GET", f"/api/search?q=pipeline&series_id={sid_a}")
    assert code == 200 and [g["meeting_id"] for g in srch["groups"]] == [m1]
    code, srch_empty = _req(server, "GET", f"/api/search?q=pipeline&series_id={sid_empty}")
    assert code == 200 and srch_empty["groups"] == [] and srch_empty["total_hits"] == 0

    code, patched = _req(server, "PATCH", f"/api/meetings/{m2}", {"series_id": sid_a})
    assert code == 200 and patched["series_id"] == sid_a and patched["series_name"] == "Projeto Alpha"
    code, unlinked = _req(server, "PATCH", f"/api/meetings/{m2}", {"series_id": None})
    assert code == 200 and unlinked["series_id"] is None and unlinked["series_name"] is None
    assert _req(server, "PATCH", f"/api/meetings/{m2}", {"series_id": 99999})[0] == 400


def test_series_preflight_briefing_glossary_and_ask_query(svc: tuple[ServiceServer, ServiceRuntime, Store]) -> None:
    server, _rt, store = svc
    sid_a = store.series.create("Projeto Alpha", glossary="WAL, FTS5")
    sid_empty = store.series.create("Série Nova Vazia")
    m1 = _seed_meeting(store, "Alpha #1", "decisão sobre pipeline alpha", sid_a)

    # B1 + R2: série (vazia ou com glossário) sem título/participantes não chama LLM paga nem devolve erro
    store.providers.update_provider("gemini", api_key="fake-key-f611")
    code, gloss_empty = _req(server, "POST", "/api/recording/glossary", {"series_id": sid_empty})
    assert code == 200 and gloss_empty["terms"] == [] and gloss_empty["call_id"] is None and gloss_empty["error"] is None
    code, gloss_series = _req(server, "POST", "/api/recording/glossary", {"series_id": sid_a})
    assert code == 200 and "WAL" in gloss_series["terms"] and gloss_series["call_id"] is None
    assert store.core.q("SELECT COUNT(*) FROM llm_calls")[0][0] == 0
    assert _req(server, "POST", "/api/ask/query", {"sql": "SELECT 1", "params": [], "person_ids": False})[0] == 400

    code, brief = _req(server, "POST", "/api/recording/briefing", {"series_id": sid_a})
    assert code == 200 and brief["briefing"] is not None
    assert brief["briefing"]["open_points"][0]["text"] == f"Ponto {m1}"

    # POST /api/ask/query respeitando series_id e rejeitando bool em person_id (C5)
    assert _req(server, "POST", "/api/ask/query", {"sql": "SELECT 1", "params": [], "person_id": True})[0] == 400
    code, replay = _req(server, "POST", "/api/ask/query", {
        "sql": "SELECT reuniao_id FROM reunioes ORDER BY reuniao_id", "params": [], "series_id": sid_a,
    })
    assert code == 200 and replay["rows"] == [[m1]]

    code, started = _req(server, "POST", "/api/recording/start", {"title": "Alpha #2", "series_id": sid_a})
    assert code == 200 and store.get_meeting(int(started["meeting_id"]))["series_id"] == sid_a
    assert _req(server, "POST", "/api/recording/stop", {})[0] == 200
