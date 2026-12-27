"""F6.23. Comparação local das duas últimas atas utilizáveis de uma série (D-179)."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from ..model import ActionStatus, SummaryKind
from ..store import minutes_review, series_changes
from ..store.meetings import effective_title
from .briefing import _is_overdue

if TYPE_CHECKING:
    from ..store import Store
    from ..store.summaries import SummaryRow

type Item = dict[str, Any]


def _pair(store: Store, series_id: int) -> tuple[list[Item], list[list[Item]]]:
    history: list[Item] = []
    pair: list[list[Item]] = []
    today = datetime.now(UTC).astimezone().date().isoformat()
    for meeting in store.series.memory_history(series_id):
        mid = meeting["id"]
        entry = {"meeting_id": mid, "started_at": meeting["started_at"],
                 "title": effective_title(meeting) or f"Reunião {mid}", "state": "missing"}
        history.append(entry)
        if not meeting["has_minutes"]:
            continue
        row = store.summaries.current(mid, SummaryKind.MINUTES)
        if not row or not store.summaries.display_text(row).strip():
            continue
        if row.get("pending_review"):
            entry["state"] = "pending"
        elif row.get("job_id") is not None and row["job_id"] != store.segments.current_job_id(mid):
            entry["state"] = "outdated"
        elif not (items := _items(store, row, today)):
            entry["state"] = "empty"
        else:
            entry["state"] = "selected"
            entry["summary_id"] = row["id"]
            pair.append(items)
            if len(pair) == 2:
                break
    return history, pair


def _ids(raw: Any) -> list[int]:
    return [i for i in raw if type(i) is int and 0 < i < 2**63] if isinstance(raw, list) else []


def _evidence(store: Store, mid: int, items: list[Item]) -> None:
    from itertools import batched

    ids = {sid for item in items for sid in item["segment_ids"]}
    job = store.segments.current_job_id(mid)
    times: dict[int, int] = {}
    for batch in batched(sorted(ids), 500):
        marks = ",".join("?" * len(batch))
        rows = store.core.q(
            f"SELECT id, t_start_ms FROM segments WHERE meeting_id=? AND job_id IS ? AND id IN ({marks})",  # noqa: S608
            (mid, job, *batch))
        times.update((r[0], r[1]) for r in rows if r[1] >= 0)
    for item in items:
        evidence = [times[i] for i in item.pop("segment_ids") if i in times]
        item["t_ms"] = min(evidence, default=None)


def _actions(store: Store, row: SummaryRow, today: str) -> list[Item]:
    params = (row["meeting_id"], row["id"])
    revisions = store.core.q(
        "SELECT r.entity_id, r.before, r.after, r.created_at FROM revisions r JOIN action_items a ON a.id=r.entity_id "
        "WHERE a.meeting_id=? AND a.summary_id=? AND r.entity='action_item' AND r.field='due' AND r.author='usuario' "
        "ORDER BY r.id", params)
    dates: dict[int, list[Item]] = defaultdict(list)
    for aid, before, after, at in revisions:
        if (before or "") != (after or ""):
            dates[aid].append({"before": before or None, "after": after or None, "at": at})
    actions = store.core.q(
        "SELECT a.id, a.text, a.owner_person_id, COALESCE(p.name,a.owner_text,''), a.due, a.status, a.segment_id, a.t_ms "
        "FROM action_items a LEFT JOIN people p ON p.id=a.owner_person_id "
        "WHERE a.meeting_id=? AND a.summary_id=? AND a.status IN (?,?) ORDER BY a.t_ms, a.id",
        (*params, ActionStatus.OPEN, ActionStatus.DONE))
    return [{"kind": "action", "text": text, "action_id": aid, "owner_id": pid, "owner": owner, "due": due,
             "status": status, "overdue": status == ActionStatus.OPEN and _is_overdue(due, today),
             "due_history": dates[aid], "segment_ids": _ids([sid]), "fallback": ms if sid is None else None}
            for aid, text, pid, owner, due, status, sid, ms in actions if text and text.strip()]


def _items(store: Store, row: SummaryRow, today: str) -> list[Item]:
    data = minutes_review.points(store, row)
    items = _actions(store, row, today)
    points: dict[tuple[str, str], Item] = {}
    for group, kind in (("decisions", "decision"), ("open_points", "point")):
        entries = data.get(group)
        if not isinstance(entries, list):
            continue
        for raw in entries:
            if isinstance(raw, dict) and isinstance(raw.get("text"), str) and raw["text"].strip():
                text = raw["text"].strip()
                key = kind, " ".join(text.casefold().split())
                point = points.setdefault(key, {"kind": kind, "text": text, "segment_ids": []})
                point["segment_ids"].extend(_ids(raw.get("segment_ids")))
    items.extend(points.values())
    _evidence(store, row["meeting_id"], items)
    for item in items:
        fallback = item.pop("fallback", None)
        if item["t_ms"] is None and isinstance(fallback, int) and fallback >= 0:
            item["t_ms"] = fallback
        item["meeting_id"] = row["meeting_id"]
    return items


def _key(item: Item) -> tuple[str, str, int | str]:
    # Não funde ações homônimas. Uma chave única só permite colocar os trechos lado a lado.
    text = " ".join(item["text"].casefold().split())
    owner = item.get("owner_id") or " ".join(item.get("owner", "").casefold().split())
    return item["kind"], text, owner


def _compare(before: list[Item], after: list[Item]) -> list[Item]:
    left, right = Counter(map(_key, before)), Counter(map(_key, after))
    unique = {_key(i): i for i in before if left[_key(i)] == right[_key(i)] == 1}
    rows = []
    for current in after:
        prev = unique.get(_key(current))
        if not prev:
            relation = "only_latest"
        elif current["kind"] != "action":
            relation = "repeated"
        elif prev["due"] != current["due"]:
            relation = "possible_reschedule"
        else:
            relation = "possible_match"
        rows.append({"relation": relation, "before": prev, "after": current})
    rows.extend({"relation": "only_previous", "before": item, "after": None} for item in before if _key(item) not in unique)
    return rows


def _reviewed_actions(comparisons: list[Item], reviews: list[Item]) -> list[Item]:
    """Uma pergunta da F6.23 sobre os mesmos IDs deixa de ser hipótese após revisão explícita."""
    answers = {(r["before"]["key"], r["after"]["key"]): r["state"] for r in reviews if r["state"] in ("confirmed", "distinct")}
    result = []
    for row in comparisons:
        if row["relation"].startswith("possible_"):
            key = (f"actions:{row['before']['action_id']}", f"actions:{row['after']['action_id']}")
            if answers.get(key) == "confirmed":
                row["relation"] = "confirmed"
            elif answers.get(key) == "distinct":
                result.append({"relation": "only_previous", "before": row["before"], "after": None})
                result.append({"relation": "only_latest", "before": None, "after": row["after"]})
                continue
        result.append(row)
    return result


def project_memory(store: Store, series_id: int) -> Item:
    """Uma leitura consistente, sem geração, gravação nem busca por participantes de outras séries."""
    with store.core.snapshot():
        if not store.series.exists(series_id):
            raise KeyError("Série não encontrada.")
        history, pair = _pair(store, series_id)
        comparisons = _compare(pair[1], pair[0]) if len(pair) == 2 else []
        if comparisons:
            reviews = series_changes.list_changes(store, pair[0][0]["meeting_id"])
            comparisons = _reviewed_actions(comparisons, reviews)
        return {"series_id": series_id, "history": history, "comparisons": comparisons,
                "confirmed_changes": series_changes.confirmed(store, series_id)}
