"""F6.25. Contagens, origens e propostas conferidas no radar local."""
import json
from typing import Any

import pytest

from listener.model import ActionStatus, JobKind, JobStatus, SummaryKind
from listener.store import Store, action_radar, minutes_review, series_changes
from listener.store.actions import ActionInsert
from tests.test_f623_memory import _meeting
from tests.test_service_series import _req, svc  # noqa: F401

RADAR = "/api/actions/radar"


def _seed(store: Store) -> tuple[int, int, int, list[int], list[int]]:
    me = store.upsert_me("Eu")
    other = store.people.create_person("Equipe")
    series = store.series.create("Série A")
    second = store.series.create("Série B")
    mids = [_meeting(store, sid, day) for day, sid in enumerate((series, series, second), 1)]
    aids = []
    for mid in mids:
        first = store.actions.list_for_meeting(mid)[0]
        aids.append(first["id"])
        sid = first["summary_id"]
        assert sid
        # Uma decisão, uma ação sem vínculo e duas ações com perfil, por reunião.
        store.actions.insert_many([ActionInsert(mid, sid, "Teste", None, pid, due, 1000, None, first["job_id"])
                                   for pid, due in ((me, "2020-01-01?"), (other, None))])
    return series, me, other, mids, aids


def _version(store: Store, aid: int) -> str:
    return next(str(o["version"]) for g in action_radar.radar(store)["groups"] for o in g["origins"] if o["id"] == aid)


def _proposal(store: Store, mid: int, aid: int, *, foreign: int | None = None) -> None:
    sid = store.segments.list_segments(foreign or mid)[0]["id"]
    data = [{"action_id": aid, "status": "feita", "reason": "Finalizada", "segment_ids": [sid]}]
    store.core.execute("UPDATE summaries SET data_json=json_set(data_json,'$.resolved_actions',json(?)) WHERE meeting_id=?",
                       (json.dumps(data), mid))


def _confirm(store: Store, mid: int, aid: int) -> None:
    sent = series_changes.candidates(store, mid)
    change = {"candidate_id": 2, "current_index": 0, "segment_id": store.segments.list_segments(mid)[0]["id"], "kind": "due"}
    series_changes.record(store, mid, sent, [change], {0: aid})
    pair, = series_changes.list_changes(store, mid)
    series_changes.review_change(store, mid, pair["id"], pair["version"], "confirmed")


def test_twelve_origins_two_series_three_meetings_count_once_per_group(store: Store) -> None:
    series, me, other, mids, actions = _seed(store)
    _proposal(store, mids[1], actions[0])
    waiting = store.actions.list_open(person_id=other)[0]["id"]
    action_radar.update(store, waiting, _version(store, waiting), True)
    initial = action_radar.radar(store)
    assert initial["counts"] == {"all": 12, "mine": 3, "waiting": 1, "others": 2, "unassigned": 3,
                                 "decisions": 3, "repeated": 0, "renegotiated": 0, "proposals": 1, "overdue": 3}
    assert len({g["origins"][0]["key"] for g in initial["groups"]}) == 12
    assert action_radar.radar(store, series_id=series, person_id=me)["counts"]["all"] == 2
    assert action_radar.radar(store, date_from="2026-02-02", date_to="2026-02-02")["counts"]["all"] == 4
    _confirm(store, mids[1], actions[1])
    linked = action_radar.radar(store)
    assert linked["counts"] == initial["counts"] | {"all": 11, "unassigned": 2, "overdue": 2, "renegotiated": 1, "repeated": 1}
    assert action_radar.overdue_count(store) == linked["counts"]["overdue"]
    group, = [g for g in linked["groups"] if "repeated" in g["tags"]]
    assert group["meetings"] == 2 and [o["id"] for o in group["origins"]] == [actions[1], actions[0]]
    assert len({o["key"] for g in linked["groups"] for o in g["origins"]}) == 12
    assert not action_radar.radar(store, date_from="2026-02-02")["counts"]["repeated"]
    store.meetings.set_series(mids[1], None)
    moved = action_radar.radar(store)
    assert moved["counts"]["repeated"] == moved["counts"]["proposals"] == 0
    assert action_radar.radar(store, series_id=series)["counts"]["all"] == 4


def test_radar_uses_reviewed_items_and_real_dates_and_ignores_reprocessed_minutes(store: Store) -> None:
    series, _, _, mids, _ = _seed(store)
    mid = mids[0]
    row = store.summaries.current(mid, SummaryKind.MINUTES)
    text = "- Publicar\n- Entregar\n- Teste"
    minutes_review.save(store, mid, minutes_review.version(row), text)
    assert action_radar.radar(store, series_id=series)["counts"]["all"] == 4
    row = store.summaries.current(mid, SummaryKind.MINUTES)
    assert row
    items = [dict(i, confirmed=True) for i in minutes_review.items(store, row)]
    items[0]["text"] = "Decisão revisada"
    next(i for i in items if i.get("due") == "2020-01-01?")["due"] = ""
    next(i for i in items if i.get("text") == "Entregar")["due"] = "2099-01-10"
    minutes_review.save(store, mid, minutes_review.version(row), text, items)
    updated = action_radar.radar(store, series_id=series)
    assert updated["counts"]["overdue"] == 1 and updated["counts"]["renegotiated"] == 1
    assert any(g["origins"][0]["text"] == "Decisão revisada" for g in updated["groups"])
    store.jobs.finish(store.jobs.enqueue(mid, JobKind.REPROCESS), JobStatus.DONE)
    assert action_radar.radar(store, series_id=series)["counts"]["all"] == 4


def test_api_waiting_requires_explicit_other_and_rejects_malformed_filters(svc: Any) -> None:  # noqa: F811
    server, _, store = svc
    series, me, other, _, _ = _seed(store)
    for query in ("series_id=-1", "person_id=x", "period=foo"):
        assert _req(server, "GET", RADAR + "?" + query)[0] == 400
    assert _req(server, "GET", RADAR, auth=None)[0] == 401
    route = f"{RADAR}?series_id={series}&person_id={other}"
    assert _req(server, "GET", route)[1]["counts"]["others"] == 2
    aid = store.actions.list_open(person_id=other, series_id=series)[0]["id"]
    patch = f"/api/actions/{aid}"
    for owner in (me, True, None):
        assert _req(server, "PATCH", patch, {"awaiting": True, "owner_person_id": owner})[0] == 400
    for value in (True, False):
        assert _req(server, "PATCH", patch, {"awaiting": value, "radar_version": _version(store, aid)})[0] == 200
        assert _req(server, "GET", route)[1]["counts"]["waiting"] == int(value)
    assert _req(server, "GET", "/api/actions")[1]["overdue_count"] == 3
    assert _req(server, "GET", "/api/actions?radar_count=1")[1] == {"overdue_count": 3}
    with pytest.raises(ValueError):
        mine = store.actions.list_open(person_id=me)[0]["id"]
        action_radar.update(store, mine, _version(store, mine), True)


def test_proposal_cannot_close_another_id_or_a_changed_action(svc: Any) -> None:  # noqa: F811
    server, _, store = svc
    _, _, _, mids, aids = _seed(store)
    mid, source = mids[1], aids[0]
    _proposal(store, mid, source, foreign=mids[2])
    route = f"/api/meetings/{mid}/proposals/{source}/accept"

    def proposal() -> dict[str, Any]:
        groups = _req(server, "GET", RADAR)[1]["groups"]
        item, = [g["origins"][0] for g in groups if "proposals" in g["tags"]]
        return item["proposals"][0]

    seen = proposal()
    assert seen["t_ms"] is None
    body = {"status": "feita", "radar_version": seen["version"]}
    store.actions.set_text(source, "Novo texto")
    assert _req(server, "POST", route, body)[0] == 400
    body["radar_version"] = proposal()["version"]
    assert _req(server, "POST", route, body | {"status": "descartada"})[0] == 400
    assert _req(server, "POST", route, body)[0] == 200
    assert _req(server, "POST", route, body)[0] == 400
    after = _req(server, "GET", RADAR)[1]
    assert after["counts"]["all"] == 11 and after["counts"]["proposals"] == 0
    assert store.actions.list_for_meeting(mids[0])[0]["status"] == ActionStatus.DONE
    assert store.core.q("SELECT COUNT(*) FROM llm_calls")[0][0] == 0


def test_deletion_and_owner_change_remove_waiting_without_inference(store: Store) -> None:
    first, _, other, mids, _ = _seed(store)
    action = store.actions.list_open(person_id=other, series_id=first)[0]
    action_radar.update(store, action["id"], _version(store, action["id"]), True)
    assert action_radar.radar(store)["counts"]["waiting"] == 1
    store.people.forget(other)
    counts = action_radar.radar(store)["counts"]
    assert counts["waiting"] == counts["others"] == 0 and counts["unassigned"] == 6
    store.meetings.delete_revisions(mids[0])
    store.meetings.delete_meeting_row(mids[0])
    assert action_radar.radar(store)["counts"]["all"] == 8


def test_confirmed_new_deadline_remains_after_previous_action_is_done(store: Store) -> None:
    _, _, _, mids, aids = _seed(store)
    _confirm(store, mids[1], aids[1])
    action_radar.update(store, aids[0], _version(store, aids[0]), None)
    counts = action_radar.radar(store)["counts"]
    assert counts["renegotiated"] == 1 and counts["repeated"] == 0


def test_reused_ids_do_not_allow_old_window_to_change_another_project(store: Store) -> None:
    other = store.people.create_person("Equipe")
    first = _meeting(store, store.series.create("A"), 1)
    store.core.execute("UPDATE action_items SET owner_person_id=? WHERE meeting_id=?", (other, first))
    aid = store.actions.list_for_meeting(first)[0]["id"]
    version = _version(store, aid)
    store.meetings.delete_revisions(first)
    store.meetings.delete_meeting_row(first)
    second = _meeting(store, store.series.create("B"), 2)
    store.core.execute("UPDATE action_items SET owner_person_id=? WHERE meeting_id=?", (other, second))
    assert first == second and store.actions.list_for_meeting(second)[0]["id"] == aid
    for change in (True, None):
        with pytest.raises(ValueError, match="mudou"):
            action_radar.update(store, aid, version, change)
    assert action_radar.radar(store)["counts"]["others"] == 1


def test_period_uses_local_day_even_when_recorded_date_differs(store: Store) -> None:
    from datetime import datetime

    series = store.series.create("Fuso")
    mid = _meeting(store, series, 1)
    for stamp in ("2026-03-15T00:05:00+14:00", "2026-03-15T23:55:00-12:00"):
        store.core.execute("UPDATE meetings SET started_at=? WHERE id=?", (stamp, mid))
        local = datetime.fromisoformat(stamp).astimezone().date().isoformat()
        assert action_radar.radar(store, date_from=local, date_to=local)["counts"]["all"] == 2
