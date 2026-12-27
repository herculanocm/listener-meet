"""F6.24. Sugestões da ata, pares rotulados e revisão humana das duas fontes."""
from typing import Any

import pytest

from listener.llm.fake import FakeProvider
from listener.llm.types import LlmTask, Request
from listener.model import JobStatus, SummaryKind
from listener.pipeline.llm_steps import enqueue_llm_job
from listener.store import Store, minutes_review, series_changes
from tests.test_f623_memory import _meeting
from tests.test_llm_steps import _provider_ready, _run_llm
from tests.test_service_series import _req, svc  # noqa: F401


def _pair(store: Store) -> tuple[int, int, int]:
    series = store.series.create("Projeto")
    prior = _meeting(store, series, 1)
    mid = _meeting(store, series, 2)
    _provider_ready(store)
    return series, prior, mid


def _output(sid: int, kind: str, text: str, *, bad_id: bool = False) -> dict[str, Any]:
    action = {"text": text, "owner_text": "Comercial", "owner_person_id": None, "due_date": "2020-04-02",
              "due_text": None, "segment_ids": [sid]}
    change = {"candidate_id": 1 if kind == "decision" else 2, "current_index": 0, "kind": kind,
              "segment_id": 999999 if bad_id else sid}
    return {"context": "", "decisions": [{"text": text, "segment_ids": [sid]}], "actions": [action],
            "highlights": [], "open_points": [], "next_steps": [], "series_changes": [change, change]}


def _generate(store: Store, mid: int, fake: FakeProvider) -> list[dict[str, Any]]:
    assert enqueue_llm_job(store, mid, ["minutes"], requested=True)
    runner, status, _ = _run_llm(store, fake)
    assert status == JobStatus.DONE, store.jobs.get(runner.job_id)["error"]
    return series_changes.list_changes(store, mid)


def _answer(store: Store, pair: dict[str, Any], state: str) -> None:
    series_changes.review_change(store, pair["after"]["meeting_id"], pair["id"], pair["version"], state)


# Rótulos humanos do cenário simulado. Duas sugestões plausíveis se referem a outros objetos.
CASES = [
    ("decision", "Cancelar publicação", "confirmed"), ("decision", "Adiar publicação", "confirmed"),
    ("due", "Entregar", "confirmed"), ("owner", "Entregar", "confirmed"),
    ("due", "Entregar em abril", "confirmed"), ("owner", "Entregar pacote", "confirmed"),
    ("decision", "Suspender outro projeto", "distinct"), ("due", "Comprar insumos", "distinct"),
    ("decision", "Publicar", "omit"), ("due", "Sem apoio", "omit"),
]


@pytest.mark.parametrize(("kind", "text", "label"), CASES)
def test_labeled_pairs_require_two_clips_and_human_review(store: Store, kind: str, text: str, label: str) -> None:
    _, prior, mid = _pair(store)
    sid = store.segments.list_segments(mid)[0]["id"]
    output = _output(sid, kind, text, bad_id=text == "Sem apoio")
    fake = FakeProvider(scripts={LlmTask.MINUTES: output})
    pairs = _generate(store, mid, fake)
    assert len(fake.calls()) == 1
    if label == "omit":
        assert not pairs
        return
    pair, = pairs
    assert pair["state"] == "pending" and pair["kind"] == kind
    for side, meeting in (("before", prior), ("after", mid)):
        item = pair[side]
        assert item["meeting_id"] == meeting and item["quote"] == "Fala privada"
        assert item["segment_id"] == store.segments.list_segments(meeting)[0]["id"]
    originals = [store.summaries.current(i, SummaryKind.MINUTES) for i in (prior, mid)]
    _answer(store, pair, label)
    assert series_changes.list_changes(store, mid)[0]["state"] == label
    assert [store.summaries.current(i, SummaryKind.MINUTES) for i in (prior, mid)] == originals
    with pytest.raises(ValueError, match="comparação mudou"):
        _answer(store, pair, "later")


@pytest.mark.parametrize("side", ["before", "after"])
def test_edit_invalidates_response_and_old_window_even_if_item_still_exists(store: Store, side: str) -> None:
    _, prior, mid = _pair(store)
    sid = store.segments.list_segments(mid)[0]["id"]
    pair, = _generate(store, mid, FakeProvider(scripts={LlmTask.MINUTES: _output(sid, "due", "Entregar pacote")}))
    _answer(store, pair, "confirmed")
    old, = series_changes.list_changes(store, mid)
    aid = int(old[side]["key"].split(":")[1])
    store.actions.set_text(aid, "Entregar relatório")
    with pytest.raises(ValueError, match="comparação mudou"):
        _answer(store, old, "confirmed")
    new, = series_changes.list_changes(store, mid)
    assert new["changed"] and new["state"] == "pending" and new[side]["text"] == "Entregar relatório"
    _answer(store, new, "later")
    assert series_changes.list_changes(store, mid)[0]["state"] == "later"
    store.meetings.set_series(prior, None)
    assert not series_changes.list_changes(store, mid)


def test_hierarchical_sends_history_only_in_reduction_and_filters_candidates(store: Store) -> None:
    series, prior, mid = _pair(store)
    other = _meeting(store, store.series.create("Outra"), 1)
    later = _meeting(store, series, 3)
    for meeting in (other, later):
        store.core.execute("UPDATE segments SET text='Fora do recorte' WHERE meeting_id=?", (meeting,))
    sid = store.segments.list_segments(mid)[0]["id"]
    store.providers.update_provider("gemini", models_json=[{"id": "fake-strong", "input_limit": 600}])

    def respond(req: Request) -> dict[str, Any]:
        body = req.messages[-1].text
        data = _output(sid, "decision", "Cancelar")
        assert "Fora do recorte" not in body
        if "Notas do bloco" in body:
            assert "candidate_id" in body and "Publicar" in body
        else:
            assert "candidate_id" not in body
            data.pop("series_changes")
        return data

    fake = FakeProvider(input_limit=600, scripts={LlmTask.MINUTES: respond})
    pair, = _generate(store, mid, fake)
    assert pair["before"]["meeting_id"] == prior and len(fake.calls()) == 2
    assert "series_changes" not in (fake.calls()[0].json_schema or {})["required"]
    assert "series_changes" in (fake.calls()[1].json_schema or {})["required"]


def test_previous_edited_during_generation_is_not_used(store: Store) -> None:
    _, prior, mid = _pair(store)
    sid = store.segments.list_segments(mid)[0]["id"]

    def respond(req: Request) -> dict[str, Any]:
        row = store.summaries.current(prior, SummaryKind.MINUTES)
        minutes_review.save(store, prior, minutes_review.version(row), "Alterada")
        return _output(sid, "decision", "Cancelar")

    assert not _generate(store, mid, FakeProvider(scripts={LlmTask.MINUTES: respond}))


def test_foreign_segment_and_future_meeting_cannot_back_a_change(store: Store) -> None:
    series, prior, mid = _pair(store)
    _meeting(store, series, 3)
    sent = series_changes.candidates(store, mid)
    assert len(sent.prompt) <= 4000 and {i["meeting_id"] for i in sent.items} == {prior}
    foreign = store.segments.list_segments(prior)[0]["id"]
    assert not _generate(store, mid, FakeProvider(scripts={LlmTask.MINUTES: _output(foreign, "decision", "Cancelar")}))
    assert not series_changes.candidates(store, prior).items


def test_candidates_are_bounded_and_ignore_missing_or_replaced_minutes(store: Store) -> None:
    series = store.series.create("Limites")
    mids = [_meeting(store, series, i) for i in range(1, 6)]
    sent = series_changes.candidates(store, mids[-1])
    assert {i["meeting_id"] for i in sent.items} == set(mids[1:-1])
    for i in range(10):
        store.core.execute("INSERT INTO action_items(meeting_id,summary_id,text,owner_text,due,status,segment_id,job_id,created_at) "
                           "SELECT meeting_id,summary_id,?,owner_text,due,status,segment_id,job_id,created_at "
                           "FROM action_items WHERE meeting_id=? LIMIT 1", (f"Teste {i}", mids[-2]))
    sent = series_changes.candidates(store, mids[-1])
    assert len(sent.items) == 8 and len(sent.prompt) <= 4000
    assert {i["meeting_id"] for i in sent.items} == {mids[-2]}
    store.core.execute("UPDATE segments SET text='' WHERE meeting_id=?", (mids[-2],))
    assert {i["meeting_id"] for i in series_changes.candidates(store, mids[-1]).items} == set(mids[1:3])


def test_reduction_ignores_valid_segment_from_wrong_block_or_group() -> None:
    from listener.llm.prompts.common import Line
    from listener.pipeline.llm_hierarchical import _supported_changes

    blocks = [(Line(1, 0, "A", "Um"),), (Line(2, 900, "B", "Dois"),)]
    notes = ['{"decisions":[{"segment_ids":[2]}]}', '{"actions":[{"segment_ids":[2]}]}']
    wrong = {"segment_id": 2, "kind": "decision"}
    right = {"segment_id": 2, "kind": "due"}
    assert _supported_changes([wrong, right], notes, blocks) == [right]


def test_api_rechecks_both_versions_and_projects_answers_only_into_own_series(svc: Any) -> None:  # noqa: F811
    server, _, store = svc
    series, prior, mid = _pair(store)
    sid = store.segments.list_segments(mid)[0]["id"]
    output = _output(sid, "due", "Entregar")
    output["actions"][0]["owner_text"] = "Equipe"
    pair, = _generate(store, mid, FakeProvider(scripts={LlmTask.MINUTES: output}))
    route = f"/api/meetings/{mid}/series-changes"
    post = {"id": pair["id"], "version": pair["version"], "state": "confirmed"}
    assert _req(server, "GET", route, auth=None)[0] == 401
    assert _req(server, "GET", route) == (200, {"changes": [pair]})
    for bad in ({"id": True}, {"state": "other"}, {"version": None}):
        assert _req(server, "POST", route, post | bad)[0] == 400
    assert _req(server, "POST", f"/api/meetings/{prior}/series-changes", post)[0] == 409
    assert _req(server, "POST", route, post)[0] == 200
    assert _req(server, "POST", route, post)[0] == 409
    body = {"series_id": series}
    memory = "/api/recording/project-memory"
    current = _req(server, "POST", memory, body)[1]
    assert current["comparisons"][0]["relation"] == "confirmed"
    changes = current["confirmed_changes"]
    assert len(changes) == 1 and changes[0]["state"] == "confirmed"
    briefing = "/api/recording/briefing"
    assert _req(server, "POST", briefing, body)[1]["briefing"]["confirmed_changes"] == changes
    other = store.series.create("Segunda")
    assert not _req(server, "POST", memory, {"series_id": other})[1]["confirmed_changes"]
    assert _req(server, "POST", route, post | {"state": "distinct", "version": changes[0]["version"]})[0] == 200
    current = _req(server, "POST", memory, body)[1]
    assert not current["confirmed_changes"] and not any(i["relation"].startswith("possible") for i in current["comparisons"])
    assert len(store.llm_calls.list_for_meeting(mid)) == 1


def test_later_or_distinct_reviews_never_displace_an_earlier_valid_confirmation(store: Store) -> None:
    series = store.series.create("Histórico")
    _meeting(store, series, 1)
    for day, state in enumerate(("confirmed", "later", "distinct", "later"), 2):
        mid = _meeting(store, series, day)
        action = store.actions.list_for_meeting(mid)[0]
        sent = series_changes.candidates(store, mid)
        proposal = {"kind": "due", "candidate_id": 2, "current_index": 0, "segment_id": action["segment_id"]}
        series_changes.record(store, mid, sent, [proposal], {0: action["id"]})
        pair, = series_changes.list_changes(store, mid)
        _answer(store, pair, state)
    confirmed, = series_changes.confirmed(store, series)
    assert confirmed["after"]["due"] == "2020-03-02"


def test_offline_generation_keeps_current_minutes_and_retries_same_job(store: Store) -> None:
    from listener.llm.base import TransientError

    _, _, mid = _pair(store)
    sid = store.segments.list_segments(mid)[0]["id"]
    current = store.summaries.current(mid, SummaryKind.MINUTES)
    fake = FakeProvider(scripts={LlmTask.MINUTES: _output(sid, "decision", "Adiar publicação")})
    fake.fail_next(TransientError("sem rede"), LlmTask.MINUTES)
    job = enqueue_llm_job(store, mid, ["minutes"], requested=True)
    assert job and _run_llm(store, fake)[1] == JobStatus.ERROR
    assert store.summaries.current(mid, SummaryKind.MINUTES) == current
    assert not series_changes.list_changes(store, mid)
    assert store.jobs.retry(job, reset_config=True)
    runner, status, _ = _run_llm(store, fake)
    assert runner.job_id == job and status == JobStatus.DONE
    assert series_changes.list_changes(store, mid)[0]["state"] == "pending"
