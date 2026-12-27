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
