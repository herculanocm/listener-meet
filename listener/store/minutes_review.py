"""F6.21. A ata é a versão. As revisões humanas ficam separadas do JSON da IA."""
from __future__ import annotations

import json
from datetime import date
from typing import TYPE_CHECKING, Any

from ..model import SummaryKind
from .summaries import SummaryRow

if TYPE_CHECKING:
    from .db import Store

CONFLICT = "A ata mudou em outra janela. Compare a versão atual antes de salvar."
GROUPS = ("decisions", "open_points")


def version(row: SummaryRow | None) -> str:
    return f"{row['id']}:{row.get('revision', 0)}:{row.get('action_revision', 0)}" if row else ""


def check_version(store: Store, mid: int, expected: str) -> SummaryRow | None:
    row = store.summaries.current(mid, SummaryKind.MINUTES)
    if version(row) != expected:
        raise ValueError(CONFLICT)
    return row


def _structured(store: Store, row: SummaryRow) -> dict[str, Any]:
    reviews = store.core.q("SELECT after FROM revisions WHERE entity='summary' AND entity_id=? AND field='minutes_items' "
                           "ORDER BY id DESC LIMIT 1", (row["id"],))
    try:
        data = json.loads(reviews[0][0] if reviews else row.get("data_json") or "{}")
    except (ValueError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


def points(store: Store, row: SummaryRow) -> dict[str, Any]:
    return {} if row.get("pending_review") else _structured(store, row)


def items(store: Store, row: SummaryRow) -> list[dict[str, Any]]:
    data = _structured(store, row)
    result = []
    for group in GROUPS:
        for index, item in enumerate(data.get(group) or []):
            if isinstance(item, dict) and item.get("text"):
                result.append({"key": f"{group}:{index}", "text": item["text"], "segment_ids": item.get("segment_ids", [])})
    for action in store.actions.list_for_meeting(row["meeting_id"], row["id"]):
        pid = action.get("owner_person_id")
        person = store.people.get_person(pid) if pid is not None else None
        segment = action.get("segment_id")
        result.append({"key": f"actions:{action['id']}", "text": action["text"],
                       "owner": (person or {}).get("name") or action.get("owner_text") or "", "due": action.get("due") or "",
                       "segment_ids": [segment] if segment is not None else []})
    return result


def _clean(raw: Any, *, required: bool = False) -> str:
    if not isinstance(raw, str) or (required and not raw.strip()):
        raise ValueError("Confira os campos dos itens da ata.")
    return raw.strip()


def _apply_item(store: Store, old: dict[str, Any], new: Any) -> dict[str, Any]:
    if not isinstance(new, dict) or new.get("key") != old["key"] or new.get("confirmed") is not True:
        raise ValueError("Confirme cada item antes de aplicar a revisão.")
    item = {**old, "text": _clean(new.get("text"), required=True)}
    if "owner" in old:
        owner, due = _clean(new.get("owner")), _clean(new.get("due"))
        if due and (len(due) != 10 or not _valid_date(due)):
            raise ValueError("Prazo inválido. Use AAAA-MM-DD.")
        item.update(owner=owner, due=due)
        if item != old:
            _update_action(store, old, item)
    return item


def _valid_date(value: str) -> bool:
    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def _update_action(store: Store, old: dict[str, Any], item: dict[str, Any]) -> None:
    aid = int(item["key"].split(":")[1])
    store.actions.set_text(aid, item["text"])
    if item["owner"] != old["owner"]:
        matches = store.people.find_all_by_name(item["owner"]) if item["owner"] else []
        pid = matches[0]["id"] if len(matches) == 1 else None
        store.core.execute("UPDATE action_items SET owner_text=?, owner_person_id=? WHERE id=?", (item["owner"] or None, pid, aid))
        store.meetings.add_revision("action_item", aid, "owner_text", old["owner"], item["owner"], "usuario")
    if item["due"] != old["due"]:
        store.core.execute("UPDATE action_items SET due=? WHERE id=?", (item["due"] or None, aid))
        store.meetings.add_revision("action_item", aid, "due", old["due"], item["due"], "usuario")


def _confirm(store: Store, row: SummaryRow, incoming: Any) -> None:
    current = items(store, row)
    if not isinstance(incoming, list) or len(incoming) != len(current):
        raise ValueError(CONFLICT)
    reviewed: dict[str, list[dict[str, Any]]] = {key: [] for key in (*GROUPS, "actions")}
    for old, new in zip(current, incoming, strict=True):
        item = _apply_item(store, old, new)
        reviewed[item["key"].split(":")[0]].append(item)
    store.meetings.add_revision("summary", row["id"], "minutes_items", None, json.dumps(reviewed, ensure_ascii=False), "usuario")


def save(store: Store, mid: int, expected: str, text: str, confirmed: Any = None) -> None:
    with store.core.transaction():
        row = check_version(store, mid, expected)
        if not row:
            raise ValueError(CONFLICT)
        _clean(text, required=True)
        if text != store.summaries.display_text(row):
            store.summaries.set_text_edited(row["id"], text)
        if confirmed is not None:
            _confirm(store, row, confirmed)
