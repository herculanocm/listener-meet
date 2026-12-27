"""F6.27. Alertas derivados, referências e revisão manual da ata antes de compartilhar."""
import json
from typing import Any

import pytest

from listener.llm.evidence import valid_segment_ids
from listener.model import ClusterStatus, JobKind, JobStatus, SummaryKind
from listener.store import Store, minutes_checks, minutes_review, series_changes
from listener.store.actions import ActionInsert
from listener.store.segments import ClusterInsert, SegmentInsert
from listener.store.summaries import SummaryInsert
from tests.test_f623_memory import _meeting
from tests.test_service_series import _req, svc  # noqa: F401


def _five(store: Store) -> tuple[int, int, int]:
    series = store.series.create("Exemplo")
    previous = _meeting(store, series, 1)
    mid = _meeting(store, series, 2)
    job = store.segments.current_job_id(mid)
    assert job
    first = store.segments.list_segments(mid)[0]["id"]
    other = store.segments.list_segments(previous)[0]["id"]
    cluster = ClusterInsert(mid, job, "R", "R1", 5000, None, None, ClusterStatus.AMBIGUOUS)
    cid = store.segments.insert_clusters([cluster])["R1"]
    store.segments.insert_segments([SegmentInsert(mid, job, "R", 4600, 9600, "Conferir", "pyannote", "final", "R1", cid)])
    last = store.segments.list_segments(mid)[-1]["id"]
    data = {"decisions": [{"text": "Adiar", "segment_ids": [first]}],
            "open_points": [{"text": "Conferir", "segment_ids": [first, last]}],
            "next_steps": [{"text": "Ligar", "segment_ids": [other, True, float(first), str(first), 2**64]}]}
    sid = store.summaries.insert(SummaryInsert(mid, SummaryKind.MINUTES, json.dumps(data), "- Adiar\n- Ligar\n- Agendar",
                                               "fake", "x", "1", job, None, "pt"))
    store.actions.insert_many([ActionInsert(mid, sid, "Agendar", "Equipe", None, None, 1000, first, job)])
    sent = series_changes.candidates(store, mid)
    series_changes.record(store, mid, sent, [{"kind": "decision", "candidate_id": 1, "current_index": 0, "segment_id": first}], {})
    return mid, cid, previous


def test_five_alerts_only_use_valid_speech_and_manual_acceptance_never_changes_sources(store: Store) -> None:
    mid, cid, prior = _five(store)
    row = store.summaries.current(mid, SummaryKind.MINUTES)
    old = store.core.q("SELECT * FROM clusters WHERE id=?", (cid,))
    alerts = minutes_checks.inspect_minutes(store, mid)["alerts"]
    by = {a["kind"]: a for a in alerts}
    assert len(alerts) == 5 and by.keys() == {"identity", "contradiction", "evidence", "date", "owner"}
    assert by["identity"]["speech"]["cluster_id"] == cid and by["identity"]["speech"]["t_ms"] == 4600
    assert by["evidence"]["speech"] is None and by["evidence"]["key"] == "next_steps:0"
    assert by["contradiction"]["before"]["meeting_id"] == prior and by["contradiction"]["speech"]["quote"] == "Fala privada"
    assert by["date"]["key"] == by["owner"]["key"] and by["owner"]["owner"] == "Equipe"
    for alert in alerts:
        minutes_checks.confirm(store, mid, alert["token"])
    assert all(a["confirmed"] for a in minutes_checks.inspect_minutes(store, mid)["alerts"])
    assert store.core.q("SELECT * FROM clusters WHERE id=?", (cid,)) == old
    assert store.summaries.current(mid, SummaryKind.MINUTES) == row
    assert series_changes.list_changes(store, mid)[0]["state"] == "pending"
    assert valid_segment_ids([False, True, 1.9, "1", 2, 2], {1: "", 2: ""}) == [2]
    assert not store.core.q("SELECT id FROM llm_calls")


def test_reprocessing_rejects_nearest_segment_and_old_confirmation(store: Store) -> None:
    mid, _, _ = _five(store)
    old = minutes_checks.inspect_minutes(store, mid)
    minutes_checks.confirm(store, mid, old["alerts"][0]["token"])
    job = store.jobs.enqueue(mid, JobKind.REPROCESS)
    store.segments.insert_segments([SegmentInsert(mid, job, "L", 1000, 4000, "Outra fala", "canal", "final")])
    store.jobs.finish(job, JobStatus.DONE)
    assert store.segments.swap_job(mid, job)["actions_relinked"] >= 1
    current = minutes_checks.inspect_minutes(store, mid)
    assert all(not a["confirmed"] and a["speech"] is None for a in current["alerts"])
    assert sum(a["kind"] == "evidence" for a in current["alerts"]) == 4
    with pytest.raises(minutes_checks.CheckConflictError):
        minutes_checks.confirm(store, mid, old["alerts"][1]["token"])


def test_profile_and_comparison_decisions_retire_the_alerts_and_stale_tokens(store: Store) -> None:
    mid, cid, _ = _five(store)
    old = minutes_checks.inspect_minutes(store, mid)
    person = store.people.create_person("Nome confirmado")
    store.segments.update_cluster(cid, status=ClusterStatus.AUTO, person_id=person)
    pair = series_changes.list_changes(store, mid)[0]
    series_changes.review_change(store, mid, pair["id"], pair["version"], "distinct")
    for a in old["alerts"]:
        if a["kind"] in {"identity", "contradiction"}:
            with pytest.raises(minutes_checks.CheckConflictError):
                minutes_checks.confirm(store, mid, a["token"])
    assert {a["kind"] for a in minutes_checks.inspect_minutes(store, mid)["alerts"]} == {"date", "owner", "evidence"}
    assert (store.segments.get_cluster(cid) or {})["person_id"] == person


def test_http_confirmation_and_export_recheck_current_version_and_keep_free_edits_pending(svc: Any) -> None:  # noqa: F811
    server, _, store = svc
    mid, _, _ = _five(store)
    base = f"/api/meetings/{mid}"
    path = base + "/minutes-checks"
    code, report = _req(server, "GET", path)
    assert code == 200
    alert = next(a for a in report["alerts"] if a["kind"] == "evidence")
    version = report["version"]
    assert _req(server, "POST", path, {"token": 1})[0] == 400
    assert _req(server, "POST", path, {"token": alert["token"]})[0] == 200
    assert _req(server, "POST", path, {"token": alert["token"]})[0] == 409
    saved = store.core.q("SELECT after FROM revisions WHERE field='minutes_check'")
    assert len(saved) == 1 and json.loads(saved[0][0])["manual"] is True
    assert _req(server, "POST", base + "/export", {"format": "minutes_md", "review_version": version})[0] == 400
    latest = _req(server, "GET", path)[1]
    assert latest["version"] != version
    code, result = _req(server, "POST", base + "/export", {"format": "minutes_md", "review_version": latest["version"]})
    assert code == 200 and result["content"] == "- Adiar\n- Ligar\n- Agendar"
    minutes_review.save(store, mid, report["minutes_version"], "Editada")
    current = _req(server, "GET", path)[1]
    assert current["pending_review"] and not current["alerts"]
    assert _req(server, "POST", path, {"token": report["alerts"][0]["token"]})[0] == 409
    assert _req(server, "POST", base + "/export", {"format": "minutes_md"})[1]["content"] == "Editada"


def test_marker_highlight_edit_preserves_label_and_source_and_reopens_review(store: Store) -> None:
    mid = _meeting(store, store.series.create("Obra"), 1)
    job = store.segments.current_job_id(mid)
    data = {"highlights": [{"text": "Conferir", "segment_ids": []}]}
    sid = store.summaries.insert(SummaryInsert(mid, SummaryKind.MINUTES, json.dumps(data), "- **Marco** — Conferir _(sem evidência)_",
                                               "fake", "x", "1", job, None, "pt"))
    row = store.summaries.current(mid, SummaryKind.MINUTES)
    assert row
    alert = minutes_checks.inspect_minutes(store, mid)["alerts"][0]
    minutes_checks.confirm(store, mid, alert["token"])
    item = dict(minutes_review.items(store, row)[0], text="Publicar", confirmed=True, segment_ids=[1234])
    minutes_review.save(store, mid, minutes_review.version(row), store.summaries.display_text(row), [item])
    updated = store.summaries.current(mid, SummaryKind.MINUTES)
    assert updated and updated["id"] == sid and updated["data_json"] == row["data_json"]
    assert store.summaries.display_text(updated) == "- **Marco** — Publicar _(sem evidência)_"
    alert = minutes_checks.inspect_minutes(store, mid)["alerts"][0]
    assert not alert["confirmed"] and alert["speech"] is None


def test_ten_reports_and_exports_leave_all_corrections_to_the_user(svc: Any) -> None:  # noqa: F811
    server, _, store = svc
    series = store.series.create("Revisão")
    for day in range(1, 11):
        mid = _meeting(store, series, day)
        base = f"/api/meetings/{mid}"
        previous = store.core.q("SELECT * FROM revisions ORDER BY id")
        report = _req(server, "GET", base + "/minutes-checks")[1]
        assert {a["kind"] for a in report["alerts"]} == {"evidence", "owner"}
        assert store.core.q("SELECT * FROM revisions ORDER BY id") == previous
        code, doc = _req(server, "POST", base + "/export", {"format": "minutes_md", "review_version": report["version"]})
        assert code == 200 and doc["content"] == "- Publicar\n- Entregar"
        assert store.core.q("SELECT * FROM revisions ORDER BY id") == previous
        assert _req(server, "GET", base + "/minutes-checks")[1] == report


@pytest.mark.parametrize("reprocess", [False, True])
def test_second_source_flags_voice_and_correcting_relative_date_updates_the_export(store: Store, reprocess: bool) -> None:
    from listener.rag.export import gather

    mid, cid, _ = _five(store)
    first, last = store.segments.list_segments(mid)
    job = first["job_id"]
    data = {"actions": [{"text": "Agendar", "due_text": "depois", "segment_ids": [first["id"], last["id"]]}]}
    md = "- Agendar · dono: Equipe · prazo: depois [00:01]"
    sid = store.summaries.insert(SummaryInsert(mid, SummaryKind.MINUTES, json.dumps(data), md, "fake", "x", "1", job, None, "pt"))
    aid, = store.actions.insert_many([ActionInsert(mid, sid, "Agendar (prazo: depois)", "Equipe", None, None, 1000, first["id"], job)])
    report = minutes_checks.inspect_minutes(store, mid)
    voice, = [a for a in report["alerts"] if a["kind"] == "identity"]
    assert voice["speech"]["cluster_id"] == cid and voice["speech"]["segment_id"] == last["id"]
    if reprocess:
        new = store.jobs.enqueue(mid, JobKind.REPROCESS)
        store.segments.insert_segments([SegmentInsert(mid, new, "L", 1000, 4000, "Outra fala", "canal", "final")])
        store.jobs.finish(new, JobStatus.DONE)
        store.segments.swap_job(mid, new)
    row = store.summaries.get(sid)
    assert row
    item = dict(minutes_review.items(store, row)[0], due="2027-04-05", confirmed=True)
    minutes_review.save(store, mid, report["minutes_version"], md, [item])
    doc = gather(store, mid)
    assert doc and doc.minutes_md == "- Agendar · dono: Equipe · prazo: 2027-04-05 [00:01]"
    assert (store.actions.get(aid) or {})["text"] == "Agendar"
    expected = {"owner", "evidence"} if reprocess else {"owner", "identity"}
    assert {a["kind"] for a in minutes_checks.inspect_minutes(store, mid)["alerts"]} == expected
