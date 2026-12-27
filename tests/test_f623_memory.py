"""F6.23. Histórico local, evidências e lacunas da série escolhida."""
import json
from typing import Any

from listener.llm.project_memory import project_memory
from listener.model import ActionStatus, JobKind, JobStatus, SummaryKind
from listener.store import Store, minutes_review
from listener.store.actions import ActionInsert
from listener.store.segments import SegmentInsert
from listener.store.summaries import SummaryInsert
from tests.test_service_series import _req, svc  # noqa: F401

ROUTE = "/api/recording/project-memory"


def _meeting(store: Store, series: int, day: int, title: str = "Projeto", *, missing: bool = False) -> int:
    mid = store.create_meeting(title, "teams", None, None, series_id=series)
    store.finish_meeting(mid, 60_000)
    store.core.execute("UPDATE meetings SET started_at=?, notes=? WHERE id=?", (f"2026-02-{day:02}T08:00:00Z", "Privado", mid))
    if missing:
        return mid
    job = store.jobs.enqueue(mid)
    store.jobs.finish(job, JobStatus.DONE)
    ms = (day - 1) * 1000
    store.segments.insert_segments([SegmentInsert(mid, job, "L", ms, ms + 900, "Fala privada", "canal", "final")])
    segment = store.segments.list_segments(mid)[0]["id"]
    data = {"decisions": [{"text": "Publicar", "segment_ids": [segment]}], "open_points": [{"text": f"Ponto {day}"}]}
    sid = store.summaries.insert(SummaryInsert(mid, SummaryKind.MINUTES, json.dumps(data), "- Publicar\n- Entregar", "fake",
                                               "fake", "1", job, None, "pt"))
    store.actions.insert_many([ActionInsert(mid, sid, "Entregar", "Equipe", None, f"2020-03-{day:02}", ms, segment, job)])
    return mid


def test_ten_meetings_retain_both_deadlines_and_audio_without_inferred_links(store: Store) -> None:
    series = store.series.create("Teste")
    for day in range(1, 11):
        mid = _meeting(store, series, day)
        memory = project_memory(store, series)
        if day == 1:
            assert not memory["comparisons"]
            continue
        action, decision, new, prior = memory["comparisons"]
        assert action["relation"] == "possible_reschedule"
        for item, n in ((action["before"], day - 1), (action["after"], day)):
            assert item["t_ms"] == (n - 1) * 1000 and item["due"] == f"2020-03-{n:02}"
            assert item["overdue"] and item["status"] == ActionStatus.OPEN and not item["due_history"]
        assert decision["relation"] == "repeated" and decision["after"]["meeting_id"] == mid
        assert new["relation"] == "only_latest" and prior["relation"] == "only_previous"
        assert new["after"]["t_ms"] is None
    assert store.core.q("SELECT COUNT(*) FROM llm_calls")[0][0] == 0


def test_http_strict_series_history_detects_missing_minutes_and_never_calls_ai(svc: Any) -> None:  # noqa: F811
    server, _, store = svc
    one, two = store.series.create("Um"), store.series.create("Dois")
    latest = _meeting(store, one, 5)
    _meeting(store, two, 4, "Outro projeto")
    gap = _meeting(store, one, 3, missing=True)
    first = _meeting(store, one, 1)
    for bad in (None, True, 1.5, -1, 2**64):
        assert _req(server, "POST", ROUTE, {"series_id": bad})[0] == 400
    assert _req(server, "POST", ROUTE, {"series_id": 9999})[0] == 404
    code, memory = _req(server, "POST", ROUTE, {"series_id": one})
    assert code == 200 and memory["series_id"] == one
    assert [r["meeting_id"] for r in memory["history"]] == [latest, gap, first]
    assert [r["state"] for r in memory["history"]] == ["selected", "missing", "selected"]
    assert not any(term in json.dumps(memory) for term in ("Outro projeto", "Privado", "Fala privada"))
    store.meetings.set_series(latest, two)
    assert not _req(server, "POST", ROUTE, {"series_id": one})[1]["comparisons"]
    assert len(_req(server, "POST", ROUTE, {"series_id": two})[1]["comparisons"]) == 4
    assert store.core.q("SELECT COUNT(*) FROM llm_calls")[0][0] == 0


def test_review_and_reprocessing_change_pair_and_preserve_explicit_status(store: Store) -> None:
    series = store.series.create("Teste")
    oldest = _meeting(store, series, 1)
    previous = _meeting(store, series, 2)
    latest = _meeting(store, series, 2)
    row = store.summaries.current(latest, SummaryKind.MINUTES)
    assert row
    text = "- Publicar segunda\n- Entregar"
    minutes_review.save(store, latest, minutes_review.version(row), text)
    pending = project_memory(store, series)
    assert pending["history"][0]["state"] == "pending" and pending["history"][2]["meeting_id"] == oldest
    updated = store.summaries.current(latest, SummaryKind.MINUTES)
    assert updated
    items = [dict(i, confirmed=True) for i in minutes_review.items(store, updated)]
    items[0]["text"] = "Publicar segunda"
    items[-1]["due"] = "2020-04-10"
    minutes_review.save(store, latest, minutes_review.version(updated), text, items)
    aid = store.actions.list_for_meeting(previous)[0]["id"]
    store.actions.set_status(aid, ActionStatus.DONE)
    current = project_memory(store, series)
    assert [r["meeting_id"] for r in current["history"]] == [latest, previous]
    action = current["comparisons"][0]
    assert action["before"]["status"] == ActionStatus.DONE and not action["before"]["overdue"]
    confirmed, = action["after"]["due_history"]
    assert (confirmed["before"], confirmed["after"]) == ("2020-03-02", "2020-04-10")
    assert current["comparisons"][1]["after"]["text"] == "Publicar segunda"
    store.jobs.finish(store.jobs.enqueue(latest, JobKind.REPROCESS), JobStatus.DONE)
    assert project_memory(store, series)["history"][0]["state"] == "outdated"


def test_ambiguous_actions_and_foreign_evidence_are_never_paired(store: Store) -> None:
    series = store.series.create("Teste")
    prev = _meeting(store, series, 1)
    latest = _meeting(store, series, 2)
    old = store.actions.list_for_meeting(prev)[0]
    sid = old["summary_id"]
    assert sid
    store.actions.insert_many([ActionInsert(prev, sid, "Entregar", "Equipe", None, None, None, None, None)])
    store.core.execute("UPDATE action_items SET segment_id=? WHERE meeting_id=?", (old["segment_id"], latest))
    rows = project_memory(store, series)["comparisons"]
    assert not any(r["relation"].startswith("possible") for r in rows)
    assert rows[0]["after"]["t_ms"] is None
    assert len([r for r in rows if (r["before"] or {}).get("kind") == "action"]) == 2
    assert all(a["status"] == ActionStatus.OPEN for a in store.actions.list_for_meeting(prev))


def test_empty_template_is_a_gap_and_repeated_decisions_share_valid_evidence(store: Store) -> None:
    series = store.series.create("Teste")
    _meeting(store, series, 1)
    empty = _meeting(store, series, 2)
    store.summaries.insert(SummaryInsert(empty, SummaryKind.MINUTES, "{}", "## Decisões\n- —", "fake", "x", "1", None, None, "pt"))
    latest = _meeting(store, series, 3)
    sid = store.segments.list_segments(latest)[0]["id"]
    data = {"decisions": [{"text": "Publicar"}, {"text": " PUBLICAR ", "segment_ids": [sid]}], "open_points": [{"text": "Publicar"}]}
    store.summaries.insert(SummaryInsert(latest, SummaryKind.MINUTES, json.dumps(data), "Publicar", "fake", "x", "1", None, None, "pt"))
    result = project_memory(store, series)
    assert [r["state"] for r in result["history"]] == ["selected", "empty", "selected"]
    decisions = [r for r in result["comparisons"] if (r["after"] or r["before"])["kind"] == "decision"]
    assert len(decisions) == 1 and decisions[0]["relation"] == "repeated"
    assert decisions[0]["after"]["t_ms"] == 2000
    assert any(r["after"] and r["after"]["kind"] == "point" and r["relation"] == "only_latest" for r in result["comparisons"])


def test_both_evidence_shortcuts_read_audio_from_correct_meeting_and_time(svc: Any) -> None:  # noqa: F811
    import io
    import wave

    import numpy as np

    from listener.capture.audio import encode_flac
    from tests.test_service_api import _req as audio_request
    from tests.test_service_series import TEST_AUTH

    server, _, store = svc
    series = store.series.create("Teste")
    for day, amplitude in ((1, 0.25), (2, -0.25)):
        mid = _meeting(store, series, day)
        samples = np.zeros(16000 * 14, dtype=np.float32)
        samples[(day - 1) * 16000:day * 16000] = amplitude
        store.insert_chunk(mid, "L", 0, 0, len(samples), 16000, 0, encode_flac(samples, 16000))
    _, memory = _req(server, "POST", ROUTE, {"series_id": series})
    action = memory["comparisons"][0]
    for side, sign in (("before", 1), ("after", -1)):
        item = action[side]
        t = item["t_ms"]
        path = f"/api/meetings/{item['meeting_id']}/audio?t0_ms={t}&t1_ms={t + 12000}"
        code, data = audio_request(server, "GET", path, auth=TEST_AUTH)
        assert code == 200
        with wave.open(io.BytesIO(data), "rb") as stream:
            assert stream.getnframes() == 12 * stream.getframerate()
            assert np.frombuffer(stream.readframes(100), dtype="<i2").mean() * sign > 0
