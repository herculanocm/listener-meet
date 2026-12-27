"""F6.21. A ata é a versão. As revisões humanas ficam separadas do JSON da IA."""
from __future__ import annotations

import json
import re
from datetime import date
from typing import TYPE_CHECKING, Any

from ..model import ChunkKind, SummaryKind
from .summaries import SummaryRow

if TYPE_CHECKING:
    from .actions import ActionRow
    from .db import Store

CONFLICT = "A ata mudou em outra janela. Compare a versão atual antes de salvar."
GROUPS = ("decisions", "open_points", "highlights", "next_steps")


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
        if reviews and isinstance(data, dict) and "highlights" not in data:
            original = json.loads(row.get("data_json") or "{}")
            if isinstance(original, dict):
                for group in ("highlights", "next_steps"):
                    data[group] = original.get(group, [])
    except (ValueError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


def points(store: Store, row: SummaryRow) -> dict[str, Any]:
    return {} if row.get("pending_review") else _structured(store, row)


def _action_origins(row: SummaryRow, actions: list[ActionRow]) -> dict[int, dict[str, Any]]:
    """A inserção segue a ordem da saída da IA, pulando ações vazias. Conferir também a primeira referência."""
    try:
        data = json.loads(row.get("data_json") or "{}")
    except (ValueError, TypeError):
        return {}
    raw = data.get("actions") if isinstance(data, dict) else None
    if not isinstance(raw, list):
        return {}
    sent = [a for a in raw if isinstance(a, dict) and str(a.get("text") or "").strip()]
    if len(sent) != len(actions):
        return {}
    result = {}
    for action, source in zip(sorted(actions, key=lambda a: a["id"]), sent, strict=True):
        # O prazo original continua no texto mesmo se o reprocessamento religou a ação a outra fala.
        result[action["id"]] = {"due_text": source.get("due_text")}
        ids = source.get("segment_ids") or []
        if not isinstance(ids, list) or (ids and type(ids[0]) is not int):
            continue
        if action.get("segment_id") == (ids[0] if ids else None) and action.get("job_id") == row.get("job_id"):
            result[action["id"]] = source
    return result


def items(store: Store, row: SummaryRow) -> list[dict[str, Any]]:
    data = _structured(store, row)
    result = []
    for group in GROUPS:
        for index, item in enumerate(data.get(group) or []):
            if isinstance(item, dict) and item.get("text"):
                result.append({"key": f"{group}:{index}", "text": item["text"], "segment_ids": item.get("segment_ids", [])})
    actions = store.actions.list_for_meeting(row["meeting_id"], row["id"])
    origins = _action_origins(row, actions)
    for action in actions:
        origin = origins.get(action["id"], {})
        relative = origin.get("due_text") if not action.get("due") else None
        pid = action.get("owner_person_id")
        person = store.people.get_person(pid) if pid is not None else None
        segment = action.get("segment_id")
        result.append({"key": f"actions:{action['id']}", "text": action["text"],
                       "owner": (person or {}).get("name") or action.get("owner_text") or "", "due": action.get("due") or "",
                       **({"due_text": relative} if relative and (action["text"] or "").endswith(f" (prazo: {relative})") else {}),
                       "segment_ids": origin.get("segment_ids") or ([segment] if segment is not None else [])})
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
        if due and (len(due) != 10 or not valid_date(due)):
            raise ValueError("Prazo inválido. Use AAAA-MM-DD.")
        if due and old.get("due_text"):
            item["text"] = item["text"].removesuffix(f" (prazo: {old['due_text']})")
            item.pop("due_text", None)
        item.update(owner=owner, due=due)
        if item != old:
            _update_action(store, old, item)
    return item


def valid_date(value: str) -> bool:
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


def _patch(lines: list[str], old: dict[str, Any], item: dict[str, Any], language: str) -> tuple[int, str] | None:
    from ..llm.render import HEADINGS

    labels = HEADINGS.get(language.lower().split("-")[0], HEADINGS["en"])[6:8]
    prefix = r"^(\s*(?:- )?)"
    if item["key"].startswith("highlights:"):
        prefix = r"^(\s*(?:- )?(?:\*\*.*?\*\* — )?)"
    suffix = r"((?: · [^:\n]+: [^\n]*?)?)( \[[\d:]+\]| _\([^\n]*\)_)?(\s*)$"
    relative = f" (prazo: {old['due_text']})" if old.get("due_text") else ""
    for value in dict.fromkeys((old["text"], old["text"].removesuffix(relative), item["text"])):
        pattern = re.compile(prefix + re.escape(value) + suffix)
        hits = [(i, m) for i, line in enumerate(lines) if (m := pattern.match(line))]
        if len(hits) == 1:
            i, match = hits[0]
            lead, tail, mark, end = match.groups("")
            if "owner" in item:
                for label, key in zip(labels, ("owner", "due"), strict=True):
                    if old[key] != item[key]:
                        tail = re.sub(r" · " + label + r": .*?(?= · | \[[\d:]+\]| _\(|$)", "", tail)
                        if item[key]:
                            tail += f" · {label}: {item[key]}"
            display = item["text"].removesuffix(relative) if relative and value != old["text"] else item["text"]
            return i, lead + display + tail + mark + end
        if hits:
            break
    if old["text"] != item["text"] or old.get("due_text"):
        raise ValueError("Atualize também o texto da ata para identificar o item sem ambiguidade.")
    return None


def _confirm(store: Store, row: SummaryRow, incoming: Any, text: str) -> tuple[str, str]:
    lines = text.splitlines(keepends=True)
    patches: dict[int, str] = {}
    current = items(store, row)
    if not isinstance(incoming, list) or len(incoming) != len(current):
        raise ValueError(CONFLICT)
    reviewed: dict[str, list[dict[str, Any]]] = {key: [] for key in (*GROUPS, "actions")}
    for old, new in zip(current, incoming, strict=True):
        item = _apply_item(store, old, new)
        if item != old and (patch := _patch(lines, old, item, row.get("language") or "pt")):
            if patch[0] in patches:
                raise ValueError("Confira os itens repetidos na ata.")
            patches[patch[0]] = patch[1]
        reviewed[item["key"].split(":")[0]].append(item)
    for index, line in patches.items():
        lines[index] = line
    return "".join(lines), json.dumps(reviewed, ensure_ascii=False)


def save(store: Store, mid: int, expected: str, text: str, confirmed: Any = None) -> None:
    with store.core.transaction():
        row = check_version(store, mid, expected)
        if not row:
            raise ValueError(CONFLICT)
        _clean(text, required=True)
        if confirmed is not None:
            text, review = _confirm(store, row, confirmed, text)
        if confirmed is None and text == store.summaries.display_text(row):
            return
        if text != store.summaries.display_text(row):
            store.summaries.set_text_edited(row["id"], text)
        if confirmed is not None:
            store.meetings.add_revision("summary", row["id"], "minutes_items", None, review, "usuario")
        # Invalida só o índice derivado. FTS e vetores antigos não podem responder durante a espera da fila.
        stale = store.core.q("SELECT id FROM rag_chunks WHERE meeting_id=? AND kind NOT IN (?, ?)",
                             (mid, ChunkKind.TRANSCRIPT, ChunkKind.MEETING))
        store.rag.delete_chunks(r[0] for r in stale)


def outdated(row: SummaryRow, minutes: SummaryRow) -> bool:
    source = row.get("source_version")
    if source:
        return source != version(minutes)
    return row["id"] < minutes["id"] or bool(minutes.get("revision") or minutes.get("action_revision"))


def summary_input(store: Store, row: SummaryRow) -> str:
    if not row.get("revision") and not row.get("action_revision"):
        return row.get("data_json") or ""
    with store.core.snapshot():
        check_version(store, row["meeting_id"], version(row))
        if not row.get("revision"):
            original = _structured(store, row)
            original["actions"] = [a for a in items(store, row) if "owner" in a]
            return json.dumps(original, ensure_ascii=False)
        data: dict[str, Any] = {"ata_editada": store.summaries.display_text(row)}
        if not row.get("pending_review"):
            data["itens_confirmados"] = items(store, row)
        return json.dumps(data, ensure_ascii=False)
