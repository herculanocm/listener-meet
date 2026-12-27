"""F6.21. Duas janelas sobre a mesma versão e revisão dos itens sem perda de evidência."""
import json
from typing import Any

import pytest

from listener.model import ActionStatus, SummaryKind
from listener.store import Store, minutes_review
from listener.store.actions import ActionInsert
from listener.store.summaries import SummaryInsert


def _seed(store: Store) -> tuple[int, int, int]:
    mid = store.create_meeting("Teste", None, None, None)
    data = {"decisions": [{"text": "Publicar sexta", "segment_ids": [42]}]}
    sid = store.summaries.insert(SummaryInsert(mid, SummaryKind.MINUTES, json.dumps(data), "Publicar sexta",
                                               "fake", "x", "1", None, None, "pt"))
    aid = store.actions.insert_many([ActionInsert(mid, sid, "Revisar", None, None, None, None, None, None, ActionStatus.DONE)])[0]
    return mid, sid, aid


def _snapshot(store: Store, mid: int) -> tuple[str, list[dict[str, Any]]]:
    row = store.summaries.current(mid, SummaryKind.MINUTES)
    assert row
    return minutes_review.version(row), [dict(i, confirmed=True) for i in minutes_review.items(store, row)]


def test_compare_versions_preserves_original_and_human_action_status(store: Store) -> None:
    mid, sid, aid = _seed(store)
    initial, items = _snapshot(store, mid)
    minutes_review.save(store, mid, initial, "Publicar segunda")
    with pytest.raises(ValueError, match="outra janela"):
        minutes_review.save(store, mid, initial, "Publicar sábado")
    row = store.summaries.get(sid)
    assert row and row["pending_review"] and not minutes_review.points(store, row)
    now, items = _snapshot(store, mid)
    items[0]["text"] = "Publicar segunda"
    items[1].update(owner="Equipe", due="2027-01-04")
    minutes_review.save(store, mid, now, "Publicar segunda", items)
    store.close_thread()
    row = store.summaries.get(sid)
    assert row and not row["pending_review"] and row["text_llm"] == "Publicar sexta"
    assert "sexta" in str(row["data_json"]) and row["text_edited"] == "Publicar segunda"
    decision = minutes_review.points(store, row)["decisions"][0]
    assert decision["segment_ids"] == [42] and decision["text"] == "Publicar segunda"
    action = store.actions.get(aid)
    assert action and action["status"] == ActionStatus.DONE and action["due"] == "2027-01-04" and action["owner_text"] == "Equipe"
    assert _snapshot(store, mid)[0] != now


def test_invalid_review_rolls_back_text_and_replaced_minutes_reject_old_draft(store: Store) -> None:
    mid, sid, _ = _seed(store)
    before, items = _snapshot(store, mid)
    items[1]["due"] = "2027-02-29"
    with pytest.raises(ValueError, match="Prazo"):
        minutes_review.save(store, mid, before, "Alteração", items)
    assert (_snapshot(store, mid))[0] == before
    assert store.summaries.display_text(store.summaries.get(sid)) == "Publicar sexta"
    store.summaries.insert(SummaryInsert(mid, SummaryKind.MINUTES, "{}", "Nova", "fake", "x", "1", None, None, "pt"))
    with pytest.raises(ValueError, match="outra janela"):
        minutes_review.save(store, mid, before, "Alteração")


def test_first_revision_of_legacy_edit_has_distinct_version(store: Store) -> None:
    mid, sid, _ = _seed(store)
    store.core.execute("UPDATE summaries SET text_edited=? WHERE id=?", ("Legado", sid))
    before, _ = _snapshot(store, mid)
    minutes_review.save(store, mid, before, "Correção")
    with pytest.raises(ValueError, match="outra janela"):
        minutes_review.save(store, mid, before, "Rascunho antigo")


def test_free_edit_suppresses_old_briefing_and_index_until_confirmed(store: Store) -> None:
    from listener.llm.briefing import build_briefing
    from listener.rag.index import gather
    from listener.store.minutes_review import summary_input

    pid = store.people.create_person("Pessoa")
    mids = []
    for _ in range(2):
        mid, _, aid = _seed(store)
        mids.append(mid)
        store.core.execute("UPDATE meetings SET expected_people_json=? WHERE id=?", (json.dumps([pid]), mid))
        store.actions.set_status(aid, ActionStatus.OPEN)
        store.summaries.insert(SummaryInsert(mid, SummaryKind.EXECUTIVE, "{}", "Sexta", "fake", "x", "1", None, None, "pt"))
        initial, _ = _snapshot(store, mid)
        minutes_review.save(store, mid, initial, "## Decisões\n- Publicar segunda")
        row = store.summaries.current(mid, SummaryKind.MINUTES)
        assert row and "segunda" in summary_input(store, row) and "sexta" not in summary_input(store, row)
        indexed = gather(store, mid)
        assert indexed and "segunda" in indexed.minutes_md and not indexed.actions and not indexed.executive
    brief = build_briefing(store, [pid])
    assert brief and len(brief.edited_minutes) == 2 and not brief.decisions and not brief.open_actions
    for mid in mids:
        current, items = _snapshot(store, mid)
        items[0]["text"] = "Publicar segunda"
        minutes_review.save(store, mid, current, "## Decisões\n- Publicar segunda", items)
    brief = build_briefing(store, [pid])
    assert brief and brief.decisions[0].text == "Publicar segunda" and len(brief.open_actions) == 2


def test_requested_summaries_use_latest_edit_without_regenerating_minutes(platform: Any, store: Store) -> None:
    from listener.llm.types import LlmTask
    from listener.model import JobStatus
    from listener.pipeline import llm_requests
    from tests.test_llm_steps import _ask, _pipeline, _provider_ready, _record, _run_llm

    _provider_ready(store)
    mid = _record(platform, store)
    _pipeline(store, mid)
    assert _run_llm(store)[1] == JobStatus.DONE
    _ask(store, mid)
    assert _run_llm(store)[1] == JobStatus.DONE
    initial, _ = _snapshot(store, mid)
    count = len(store.llm_calls.list_for_meeting(mid))
    minutes_review.save(store, mid, initial, "Publicar segunda")
    assert len(store.llm_calls.list_for_meeting(mid)) == count
    assert "ata nova" in llm_requests.request_state(store, mid, "summary").reasons
    _ask(store, mid, ["executive", "pre_summary"])
    _, status, fake = _run_llm(store)
    assert status == JobStatus.DONE and not fake.calls(LlmTask.MINUTES)
    for task in (LlmTask.EXECUTIVE, LlmTask.PRE_SUMMARY):
        assert "Publicar segunda" in fake.calls(task)[0].messages[1].text
    assert "ata nova" not in llm_requests.request_state(store, mid, "summary").reasons


def test_item_only_edits_update_markdown_without_losing_evidence(store: Store) -> None:
    from listener.rag.index import gather

    mid, sid, _ = _seed(store)
    initial, items = _snapshot(store, mid)
    items[0]["text"] = "Publicar segunda"
    items[1].update(owner="Equipe", due="2027-01-04")
    text = "## Decisões\n- Publicar sexta [00:01]\n## Ações\n- Revisar [00:02]\n"
    minutes_review.save(store, mid, initial, text, items)
    row = store.summaries.get(sid)
    indexed = gather(store, mid)
    assert row and indexed and indexed.minutes_md == row["text_edited"]
    assert "Publicar segunda [00:01]" in indexed.minutes_md and "sexta" not in minutes_review.summary_input(store, row)
    assert "Revisar · dono: Equipe · prazo: 2027-01-04 [00:02]" in indexed.minutes_md
    current, items = _snapshot(store, mid)
    items[1].update(owner="", due="2027-01-05")
    minutes_review.save(store, mid, current, indexed.minutes_md, items)
    assert "Revisar · prazo: 2027-01-05 [00:02]" in store.summaries.display_text(store.summaries.get(sid))


def test_action_edited_outside_minutes_supersedes_generated_action(store: Store) -> None:
    mid, sid, aid = _seed(store)
    store.core.execute("UPDATE summaries SET data_json=? WHERE id=?", ('{"actions":[{"text":"Revisar"}]}', sid))
    store.actions.set_text(aid, "Homologar")
    row = store.summaries.get(sid)
    assert row and row["meeting_id"] == mid
    payload = minutes_review.summary_input(store, row)
    assert "Homologar" in payload and "Revisar" not in payload


def test_global_questions_omit_stale_summaries_and_unconfirmed_actions(store: Store) -> None:
    from listener.rag import index, semantic
    from tests.test_rag_semantic import _rows

    mid, _, _ = _seed(store)
    store.summaries.insert(SummaryInsert(mid, SummaryKind.EXECUTIVE, "{}", "Sexta", "fake", "x", "1", None, None, "pt"))
    index.sync_text(store, mid)
    with semantic.open_sandbox(store) as box:
        assert _rows(box, "SELECT texto FROM trechos WHERE tipo = 'executivo'")
        assert len(_rows(box, "SELECT * FROM resumos")) == 2 and _rows(box, "SELECT texto FROM acoes")
    source, _ = _snapshot(store, mid)
    minutes_review.save(store, mid, source, "## Decisões\n- Publicar segunda")
    with semantic.open_sandbox(store) as box:
        assert not _rows(box, "SELECT texto FROM trechos WHERE tipo IN ('executivo', 'acao', 'ata', 'decisao')")
        assert not _rows(box, "SELECT texto FROM ata_itens")
    index.sync_text(store, mid)
    with semantic.open_sandbox(store) as box:
        assert _rows(box, "SELECT texto FROM resumos") == [("## Decisões\n- Publicar segunda",)]
        assert _rows(box, "SELECT texto FROM ata_itens") == [("Publicar segunda",)]
        assert not _rows(box, "SELECT texto FROM acoes")
    current, items = _snapshot(store, mid)
    items[0]["text"] = "Publicar segunda"
    minutes_review.save(store, mid, current, "## Decisões\n- Publicar segunda", items)
    with semantic.open_sandbox(store) as box:
        assert _rows(box, "SELECT texto FROM acoes") == [("Revisar",)]
        assert len(_rows(box, "SELECT * FROM resumos")) == 1


def test_index_never_publishes_a_draft_invalidated_on_last_attempt(store: Store, monkeypatch: Any) -> None:
    from listener.rag import index

    mid, _, _ = _seed(store)
    gather = index.gather

    def concurrent_edit(db: Store, meeting_id: int) -> Any:
        data = gather(db, meeting_id)
        source, _ = _snapshot(db, meeting_id)
        minutes_review.save(db, meeting_id, source, "Versão " + source)
        return data

    monkeypatch.setattr(index, "gather", concurrent_edit)
    with pytest.raises(RuntimeError, match="ata mudou"):
        index.sync_text(store, mid)
    assert not store.rag.list_chunks(mid)
