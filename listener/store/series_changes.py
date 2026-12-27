"""F6.24. Pares de evidências em revisões da ata mais recente. Nenhuma resposta altera as atas."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING, Any

from ..model import ActionStatus, SummaryKind, SummaryStatus
from . import minutes_review
from .meetings import effective_title

if TYPE_CHECKING:
    from .db import Store

type Row = dict[str, Any]
CONFLICT = "A comparação mudou. Confira as duas falas de novo."
KINDS = {"decision": "text", "owner": "owner", "due": "due"}


@dataclass(frozen=True)
class Candidates:
    series_id: int | None = None
    items: tuple[Row, ...] = ()
    prompt: str = ""


def _speech(store: Store, mid: int, job: int, ids: list[int]) -> Row | None:
    for sid in ids:
        if type(sid) is not int or not 0 < sid < 2**63:
            continue
        rows = store.core.q("SELECT t_start_ms, COALESCE(NULLIF(text_llm,''),text) FROM segments "
                            "WHERE id=? AND meeting_id=? AND job_id=? AND t_end_ms>t_start_ms", (sid, mid, job))
        if rows and rows[0][0] >= 0 and (quote := (rows[0][1] or "").strip()):
            return {"segment_id": sid, "t_ms": rows[0][0], "quote": quote[:400]}
    return None


def _items(store: Store, mid: int, series_id: int) -> list[Row]:
    meeting = store.meetings.get_meeting(mid)
    if not meeting or meeting.get("series_id") != series_id:
        return []
    row = store.summaries.current(mid, SummaryKind.MINUTES)
    job = store.segments.current_job_id(mid)
    if not row or row.get("pending_review") or job is None or row.get("job_id") != job:
        return []
    if not store.summaries.display_text(row).strip():
        return []
    common = {"meeting_id": mid, "summary_id": row["id"], "version": minutes_review.version(row),
              "title": effective_title(dict(meeting)) or f"Reunião {mid}", "started_at": meeting["started_at"]}
    actions = {f"actions:{a['id']}" for a in store.actions.list_for_meeting(mid, row["id"])
               if a.get("status") in (ActionStatus.OPEN, ActionStatus.DONE)}
    result = []
    for item in minutes_review.items(store, row):
        if not item["key"].startswith("decisions:") and item["key"] not in actions:
            continue
        ids = item.pop("segment_ids")
        if not isinstance(ids, list) or not isinstance(item["text"], str) or not item["text"].strip():
            continue
        if speech := _speech(store, mid, job, ids):
            result.append({**common, **item, **speech})
    return result


def _previous(store: Store, mid: int, series_id: int, prior: int | None = None) -> list[int]:
    rows = store.core.q(
        "SELECT p.id FROM meetings p JOIN meetings m ON m.id=? AND p.series_id=m.series_id WHERE m.series_id=? "
        "AND (julianday(p.started_at),p.id)<(julianday(m.started_at),m.id) AND (? IS NULL OR p.id=?) "
        "ORDER BY julianday(p.started_at) DESC, p.id DESC LIMIT 3", (mid, series_id, prior, prior))
    return [r[0] for r in rows]


def candidates(store: Store, mid: int) -> Candidates:
    with store.core.snapshot():
        series_id = (store.meetings.get_meeting(mid) or {}).get("series_id")
        if not series_id:
            return Candidates()
        items: list[Row] = []
        lines: list[str] = []
        for prev in _previous(store, mid, series_id):
            for item in _items(store, prev, series_id):
                line = json.dumps({"candidate_id": len(items) + 1, "date": item["started_at"][:10],
                                   "group": item["key"].split(":")[0], "text": item["text"][:240],
                                   "owner": item.get("owner", "")[:80], "due": item.get("due", ""), "quote": item["quote"][:160]},
                                  ensure_ascii=False)
                if len("\n".join([*lines, line])) <= 4000:
                    items.append(item)
                    lines.append(line)
                if len(items) == 8:
                    return Candidates(series_id, tuple(items), "\n".join(lines))
        return Candidates(series_id, tuple(items), "\n".join(lines))


def _valid(kind: str, before: Row, after: Row) -> bool:
    field = KINDS.get(kind)
    if not field:
        return False
    values = set()
    for item in (before, after):
        if item["key"].startswith("decisions:") != (kind == "decision"):
            return False
        value = " ".join(item.get(field, "").casefold().split())
        if not value:
            return False
        if kind == "due":
            try:
                if date.fromisoformat(value).isoformat() != value:
                    return False
            except ValueError:
                return False
        values.add(value)
    return len(values) == 2


def _digest(*values: Any) -> str:
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


def _ref(item: Row) -> Row:
    return {k: item[k] for k in ("meeting_id", "summary_id", "key", "segment_id")}


def _signature(before: Row, after: Row) -> str:
    return _digest(*({k: v for k, v in item.items() if k != "title"} for item in (before, after)))


def _match(items: list[Row], ref: Row) -> Row | None:
    return next((i for i in items if _ref(i) == ref), None)


def record(store: Store, mid: int, sent: Candidates, proposals: list[Row], action_ids: dict[int, int]) -> None:
    """Na mesma transação da ata, após inserir as ações. Índices se referem à saída original da IA."""
    if not sent.series_id or not proposals:
        return
    current = {i["key"]: i for i in _items(store, mid, sent.series_id)}
    seen: set[tuple[int, str, str]] = set()
    previous: dict[int, list[Row]] = {}
    for proposal in proposals:
        kind = proposal.get("kind")
        cid, index, sid = (proposal.get(k) for k in ("candidate_id", "current_index", "segment_id"))
        if not isinstance(kind, str) or type(cid) is not int or type(index) is not int or type(sid) is not int:
            continue
        if not 1 <= cid <= len(sent.items) or index < 0:
            continue
        prior = sent.items[cid - 1]
        key = f"decisions:{index}" if kind == "decision" else f"actions:{action_ids.get(index)}"
        after = current.get(key)
        if not after or after["segment_id"] != sid or not _valid(kind, prior, after):
            continue
        if (cid, key, kind) in seen or not _previous(store, mid, sent.series_id, prior["meeting_id"]):
            continue
        pid = prior["meeting_id"]
        if pid not in previous:
            previous[pid] = _items(store, pid, sent.series_id)
        if prior not in previous[pid]:
            continue
        link = {"series_id": sent.series_id, "kind": kind, "before": _ref(prior), "after": _ref(after),
                "versions": [prior["version"], after["version"]], "signature": _signature(prior, after)}
        store.add_revision("summary", after["summary_id"], "series_change", None, json.dumps(link), "llm")
        seen.add((cid, key, kind))
        if len(seen) == 8:
            break


def _resolve(store: Store, mid: int, link: Row, current: list[Row], review: Row, rid: int) -> Row | None:
    series = link["series_id"]
    prev = link["before"]["meeting_id"]
    if not _previous(store, mid, series, prev):
        return None
    before = _match(_items(store, prev, series), link["before"])
    after = _match(current, link["after"])
    if not before or not after or not _valid(link["kind"], before, after):
        return None
    signature = _signature(before, after)
    changed = signature != review.get("signature", link["signature"])
    return {"id": rid, "kind": link["kind"], "before": before, "after": after,
            "state": "pending" if changed else review.get("state", "pending"), "changed": changed,
            "version": _digest(rid, signature, review.get("id"))}


def list_changes(store: Store, mid: int) -> list[Row]:
    with store.core.snapshot():
        row = store.summaries.current(mid, SummaryKind.MINUTES)
        if not row:
            return []
        rows = store.core.q("SELECT id,field,after FROM revisions WHERE entity='summary' AND entity_id=? "
                            "AND field IN ('series_change','series_review') ORDER BY id", (row["id"],))
        if not rows:
            return []
        reviews: dict[int, Row] = {}
        links = {}
        for rid, field, payload in rows:
            data = json.loads(payload)
            if field == "series_change":
                links[rid] = data
            else:
                reviews[data["link"]] = {**data, "id": rid}
        current = _items(store, mid, next(iter(links.values()))["series_id"]) if links else []
        return [pair for rid, link in links.items()
                if (pair := _resolve(store, mid, link, current, reviews.get(rid, {}), rid))]


class ReviewConflictError(ValueError):
    """A origem, o destino ou a resposta mudou em outra janela."""


def review_change(store: Store, mid: int, rid: int, version: str, state: str) -> None:
    if state not in ("confirmed", "distinct", "later"):
        raise ValueError("Resposta inválida.")
    with store.transaction():
        pair = next((p for p in list_changes(store, mid) if p["id"] == rid), None)
        if not pair or pair["version"] != version:
            raise ReviewConflictError(CONFLICT)
        before, after = pair["before"], pair["after"]
        response = {"link": rid, "state": state, "signature": _signature(before, after),
                    "versions": [before["version"], after["version"]]}
        store.add_revision("summary", after["summary_id"], "series_review", pair["state"], json.dumps(response), "usuario")


def confirmed(store: Store, series_id: int) -> list[Row]:
    """A memória reúne as oito confirmações válidas mais recentes pela data da reunião."""
    with store.core.snapshot():
        rows = store.core.q(
            "SELECT m.id FROM meetings m JOIN summaries s ON s.meeting_id=m.id WHERE m.series_id=? AND s.kind=? "
            "AND s.status=? AND EXISTS (SELECT 1 FROM revisions r WHERE r.entity='summary' AND r.entity_id=s.id "
            "AND r.field='series_review' AND json_extract(r.after,'$.state')='confirmed') "
            "ORDER BY julianday(m.started_at) DESC, m.id DESC",
            (series_id, SummaryKind.MINUTES, SummaryStatus.CURRENT))
        result: list[Row] = []
        for row in rows:
            result.extend(pair for pair in list_changes(store, row[0]) if pair["state"] == "confirmed")
            if len(result) >= 8:
                break
        return result[:8]
