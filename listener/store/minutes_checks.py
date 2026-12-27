"""F6.27. Alertas locais da ata. O aceite manual vale só para a fonte conferida."""
from __future__ import annotations

import hashlib
import json
from typing import TYPE_CHECKING, Any

from ..model import ClusterStatus, SummaryKind
from . import minutes_review, series_changes

if TYPE_CHECKING:
    from .db import Store
    from .summaries import SummaryRow

type Row = dict[str, Any]
CONFLICT = "A revisão mudou. Confira a ata atual antes de continuar."


class CheckConflictError(ValueError):
    """O alerta ou a versão da ata mudou."""


def _stamp(*values: Any) -> str:
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


def segment_ids(item: Row) -> list[int]:
    raw = item.get("segment_ids")
    if not isinstance(raw, list):
        return []
    return list(dict.fromkeys(i for i in raw if type(i) is int and 0 < i < 2**63))


def sources(store: Store, row: SummaryRow, job: int | None, items: list[Row]) -> dict[int, Row]:
    """Só referências diretas. Uma ação pode ter sido religada por proximidade no reprocessamento."""
    if job is None or row.get("job_id") != job:
        return {}
    ids = {i for item in items for i in segment_ids(item)}
    if not ids:
        return {}
    mid = row["meeting_id"]
    rows = store.core.q(
        "SELECT s.id,s.t_start_ms,s.t_end_ms,COALESCE(NULLIF(s.text_llm,''),s.text),c.id,c.status,s.person_id,c.person_id "
        "FROM segments s LEFT JOIN clusters c ON c.id=s.cluster_id AND c.meeting_id=s.meeting_id AND c.job_id=s.job_id "
        "AND c.merged_into IS NULL WHERE s.meeting_id=? AND s.job_id=? AND s.id IN (SELECT value FROM json_each(?))",
        (mid, job, json.dumps(list(ids))))
    result = {}
    for sid, ms, end, text, cid, status, person, profile in rows:
        if ms < 0 or end <= ms or not (quote := (text or "").strip()):
            continue
        pending = status in (ClusterStatus.AMBIGUOUS, ClusterStatus.UNNAMED)
        result[sid] = {"meeting_id": mid, "segment_id": sid, "t_ms": ms, "quote": quote[:400],
                       "cluster_id": cid if pending else None, "source": _stamp(quote, end, cid, status, person, profile)}
    return result


def _alerts(store: Store, row: SummaryRow, job: int | None, items: list[Row]) -> list[Row]:
    mid = row["meeting_id"]
    speech = sources(store, row, job, items)
    actions = {f"actions:{a['id']}": a for a in store.actions.list_for_meeting(mid, row["id"])}
    pairs = series_changes.list_changes(store, mid)
    result: list[Row] = []
    for item in items:
        key = item["key"]
        refs = [speech[i] for i in segment_ids(item) if i in speech]
        action = actions.get(key)
        common = {"key": key, "text": item["text"], "owner": item.get("owner"), "due": item.get("due"),
                  "speech": refs[0] if refs else None}
        if not refs:
            result.append({**common, "kind": "evidence"})
        voices = {r["cluster_id"]: r for r in refs if r["cluster_id"] is not None}
        result.extend({**common, "kind": "identity", "speech": voice} for voice in voices.values())
        if action:
            if action.get("owner_person_id") is None:
                result.append({**common, "kind": "owner"})
            if not minutes_review.valid_date(item["due"]):
                result.append({**common, "kind": "date"})
        result.extend({**common, "kind": "contradiction", "before": pair["before"], "speech": pair["after"],
                       "comparison": pair["version"]} for pair in pairs
                      if pair["after"]["key"] == key and pair["state"] in ("pending", "later"))
    return result


def inspect_minutes(store: Store, mid: int) -> Row:
    with store.core.snapshot():
        row = store.summaries.current(mid, SummaryKind.MINUTES)
        version = minutes_review.version(row)
        pending = bool(row and row.get("pending_review"))
        alerts: list[Row] = []
        if row and not pending:
            job = store.segments.current_job_id(mid)
            items = minutes_review.items(store, row)
            alerts = _alerts(store, row, job, items)
            accepted = {r[0] for r in store.core.q(
                "SELECT json_extract(after,'$.token') FROM revisions WHERE entity='summary' AND entity_id=? AND field='minutes_check'",
                (row["id"],))}
            for alert in alerts:
                token = _stamp(version, job, alert)
                alert.update(token=token, confirmed=token in accepted)
        return {"minutes_version": version, "pending_review": pending, "alerts": alerts,
                "version": _stamp(version, pending, alerts)}


def confirm(store: Store, mid: int, token: str) -> None:
    with store.transaction():
        report = inspect_minutes(store, mid)
        alert = next((a for a in report["alerts"] if a["token"] == token and not a["confirmed"]), None)
        if not alert:
            raise CheckConflictError(CONFLICT)
        row = minutes_review.check_version(store, mid, report["minutes_version"])
        if not row:
            raise CheckConflictError(CONFLICT)
        data = {"token": token, "key": alert["key"], "kind": alert["kind"], "version": report["minutes_version"], "manual": True}
        store.add_revision("summary", row["id"], "minutes_check", None, json.dumps(data), "usuario")
