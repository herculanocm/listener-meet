"""F6.28. Populações, valores ausentes, reprocessamento e interrupção da leitura local."""
from __future__ import annotations

import json
from typing import Any

import pytest

from listener.model import ActionStatus, ClusterStatus, DecisionSource, JobKind, JobStatus, SummaryKind
from listener.service import productivity_api
from listener.service.productivity_api import get_productivity
from listener.store import Store
from listener.store.segments import ClusterInsert
from listener.store.summaries import SummaryInsert
from tests.test_f623_memory import _meeting
from tests.test_service_series import _req, svc  # noqa: F401

ROUTE = "/api/costs/productivity"


def _call(store: Store, mid: int | None, model: str, cost: float | None) -> None:
    store.core.insert("INSERT INTO llm_calls(meeting_id,task,provider,model,cost_usd,status,created_at) VALUES(?,?,?,?,?,?,?)",
                      (mid, "minutes", "fake", model, cost, "ok", "2026-02-02T12:00:00Z"))


def _read(store: Store, **filters: str) -> dict[str, Any]:
    result = get_productivity(store, filters, lambda: True)
    assert result is not None
    json.dumps(result, allow_nan=False)
    return result


def test_http_matches_manual_groups_and_local_filter_without_writes(svc: Any) -> None:  # noqa: F811
    server, _, store = svc
    one, two = store.series.create("Um"), store.series.create("Dois")
    first, last = _meeting(store, one, 1), _meeting(store, one, 2)
    other = _meeting(store, two, 3)
    _meeting(store, two, 4, missing=True)
    store.core.execute("UPDATE summaries SET model=? WHERE meeting_id=?", ("outro", other))
    _call(store, first, "fake", 0.125)
    _call(store, last, "fake", None)
    _call(store, other, "outro", 0)
    _call(store, None, "outro", 0.25)
    aid = store.actions.list_for_meeting(other)[0]["id"]
    store.actions.set_text(aid, "Corrigida")
    store.actions.set_text(aid, "Revisada")
    code, data = _req(server, "GET", ROUTE)
    assert code == 200 and len(data["meetings"]) == 4
    assert [(r["model"], r["calls"], r["unpriced"], r["cost_usd"]) for r in data["models"]] == [
        tuple(r) for r in store.core.q("SELECT model,count(*),count(*)-count(cost_usd),sum(cost_usd) FROM llm_calls GROUP BY model")]
    assert [(r["edited"], r["summaries"]) for r in data["models"]] == [(0, 2), (1, 1)]
    assert sorted((len(r["meetings"]), r["duration_ms"]) for r in data["projects"]) == [
        tuple(r) for r in store.core.q("SELECT count(*),sum(duration_ms) FROM meetings GROUP BY series_id")]
    assert data["topics"] == [{"text": "Publicar", "series_name": "Um", "meetings": [last, first]}]
    assert data["meetings"][0]["minutes"] == "missing"
    day = store.core.q("SELECT date(started_at,'localtime') FROM meetings WHERE id=?", (last,))[0][0]
    code, subset = _req(server, "GET", f"{ROUTE}?from={day}&to={day}&series_id={one}&provider=fake&model=fake")
    assert code == 200 and [m["id"] for m in subset["meetings"]] == [last]
    assert subset["models"][0]["cost_usd"] is None and subset["topics"] == []
    assert _read(store, series_id=str(two))["models"][0]["cost_usd"] == 0
    assert store.core.q("SELECT count(*) FROM llm_calls")[0][0] == 4


def test_empty_invalid_filters_and_reprocessed_meeting_keep_only_current_results(store: Store) -> None:
    empty = _read(store)
    assert not any(empty[k] for k in ("models", "projects", "topics", "meetings"))
    assert empty["actions"]["mean_days"] is None and empty["voices"]["verified"] == 0
    for query in ({"from": "2026-02-30"}, {"from": "2026-02-02", "to": "2026-02-01"}, {"series_id": "-1"}, {"model": "x"}):
        with pytest.raises(ValueError):
            _read(store, **query)
    mid = _meeting(store, store.series.create("Um"), 1)
    _call(store, mid, "fake", 1)
    job = store.jobs.enqueue(mid, JobKind.REPROCESS)
    store.jobs.finish(job, JobStatus.DONE)
    stale = _read(store)
    assert stale["meetings"][0]["minutes"] == "unavailable" and stale["actions"]["pending"] == 0
    sid = store.summaries.insert(SummaryInsert(mid, SummaryKind.MINUTES, '{"decisions":[]}', "Nova", "fake", "fake", "1", job, None, "pt"))
    _call(store, mid, "fake", 1)
    data = _read(store)
    assert len(data["meetings"]) == 1 and data["meetings"][0]["minutes"] == "empty"
    assert data["models"][0]["summaries"] == 1 and data["models"][0]["cost_usd"] == 2
    store.summaries.set_text_edited(sid, "Mudou")
    store.core.execute("UPDATE meetings SET duration_ms=NULL WHERE id=?", (mid,))
    data = _read(store)
    assert data["models"][0]["edited"] == 1 and data["meetings"][0]["minutes"] == "unavailable"
    assert data["projects"][0]["duration_ms"] is None


def test_resolution_uses_last_completion_and_omits_dates_without_evidence(store: Store) -> None:
    one = store.series.create("Um")
    for day, created, closed in ((1, "2026-02-01", "2026-02-03T12:00:00"), (2, None, "2026-02-03"),
                                 (3, "2026-02-30", "2026-03-03T12:00:00"), (4, "2026-02-01", "2026-02-30")):
        aid = store.actions.list_for_meeting(_meeting(store, one, day))[0]["id"]
        for status in (ActionStatus.DONE, ActionStatus.OPEN, ActionStatus.DONE):
            store.actions.set_status(aid, status)
        store.core.execute("UPDATE action_items SET created_at=? WHERE id=?", (created, aid))
        store.core.execute("UPDATE revisions SET created_at=? WHERE id=(SELECT MAX(id) FROM revisions WHERE entity='action_item' "
                           "AND entity_id=?)", (closed, aid))
    assert _read(store)["actions"] == {"pending": 0, "done": 4, "measured": 1, "mean_days": 2.5}


def test_verified_voices_exclude_automatic_user_merged_and_unobserved_candidates(store: Store) -> None:
    mid = _meeting(store, store.series.create("Um"), 1)
    job = store.segments.current_job_id(mid)
    assert job
    pid = store.people.create_person("Privado")
    clusters = store.segments.insert_clusters([
        ClusterInsert(mid, job, "L" if label == "L" else "R", label, 1000, None, None,
                      ClusterStatus.AUTO if label == "A" else ClusterStatus.CONFIRMED, pid)
        for label in "LABCDE"])
    store.segments.update_cluster(clusters["E"], merged_into=clusters["B"])
    for label, source in (("C", DecisionSource.USER_LLM), ("B", DecisionSource.USER_PYANNOTE)):
        store.segments.update_cluster(clusters[label], status=ClusterStatus.AMBIGUOUS)
        store.segments.set_llm_suggestion(clusters[label], pid, None, 0.8, None)
        store.segments.update_cluster(clusters[label], status=ClusterStatus.CONFIRMED, decision_source=source)
    for label, original in (("B", pid), ("C", pid + 1), ("D", None), ("C", pid)):
        store.add_revision("cluster", clusters[label], "person_id", original, pid, "usuario")
    data = _read(store)
    assert data["voices"] == {"total": 4, "reviewed": 3, "verified": 2, "matched": 1, "suggested": 2, "accepted": 1}
    assert "Privado" not in json.dumps(data)
    store.jobs.finish(store.jobs.enqueue(mid, JobKind.REPROCESS), JobStatus.DONE)
    assert _read(store)["voices"]["total"] == 0


def test_disconnect_interrupts_sql_and_releases_connection(store: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    for day in range(1, 16):
        _meeting(store, store.series.create(f"S{day}"), day)
    ticks = iter(range(10000))
    monkeypatch.setattr(productivity_api, "monotonic", lambda: next(ticks))
    alive = iter([True, False])
    assert get_productivity(store, {}, lambda: next(alive, False)) is None
    assert not store.core.conn().in_transaction
    assert len(_read(store)["meetings"]) == 15
