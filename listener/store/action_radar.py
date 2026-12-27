"""F6.25. Radar local das atas vigentes e dos vínculos conferidos pelo usuário (D-181)."""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from datetime import UTC, date, datetime
from itertools import batched
from typing import TYPE_CHECKING, Any

from ..model import PIPELINE_JOB_KINDS, ActionStatus, JobStatus, SummaryKind, SummaryStatus
from . import series_changes
from .meetings import effective_title

if TYPE_CHECKING:
    from .db import Store

type Row = dict[str, Any]
FILTERS = ("mine", "waiting", "others", "unassigned", "decisions", "repeated", "renegotiated", "proposals", "overdue")


def valid_date(value: Any) -> str | None:
    if not isinstance(value, str) or len(value) != 10:
        return None
    try:
        return value if date.fromisoformat(value).isoformat() == value else None
    except ValueError:
        return None


def current_minutes(store: Store, series_id: int | None, *, details: bool = True) -> dict[int, Row]:
    """Lê em lote as mesmas revisões de texto e de itens da F6.21, sem carregar transcrições."""
    rows = store.core.q(
        "WITH edits AS (SELECT entity_id, MAX(CASE WHEN field='text_edited' THEN id END) AS edited, "
        "MAX(CASE WHEN field='minutes_items' THEN id END) AS reviewed, MAX(field='series_review') AS linked "
        "FROM revisions WHERE entity='summary' GROUP BY entity_id), "
        "jobs AS (SELECT meeting_id, MAX(id) AS jid FROM processing_jobs WHERE kind IN (?,?) AND status=? GROUP BY meeting_id) "
        "SELECT m.id, m.started_at, julianday(m.started_at) AS instant, date(m.started_at,'localtime') AS local_day, "
        "m.title, m.title_llm, m.series_id, sr.name AS series_name, "
        "s.id AS summary_id, s.job_id, CASE WHEN ? THEN s.data_json END AS data_json, "
        "CASE WHEN ? THEN r.after END AS reviewed_json, e.linked, e.reviewed "
        "FROM summaries s JOIN meetings m ON m.id=s.meeting_id LEFT JOIN series sr ON sr.id=m.series_id "
        "LEFT JOIN edits e ON e.entity_id=s.id LEFT JOIN revisions r ON r.id=e.reviewed LEFT JOIN jobs j ON j.meeting_id=m.id "
        "WHERE s.kind=? AND s.status=? AND (? IS NULL OR m.series_id=?) "
        "AND (s.job_id IS NULL OR j.jid IS NULL OR s.job_id=j.jid) "
        "AND (COALESCE(s.text_edited,'')='' OR e.reviewed>COALESCE(e.edited,0)) "
        "ORDER BY instant DESC, m.id DESC",
        (*PIPELINE_JOB_KINDS, JobStatus.DONE, details, details, SummaryKind.MINUTES, SummaryStatus.CURRENT, series_id, series_id))
    return {row["id"]: dict(row) for row in rows}


def _entries(raw: str | None, key: str) -> list[Any]:
    try:
        data = json.loads(raw or "{}")
    except ValueError:
        return []
    items = data.get(key) if isinstance(data, dict) else None
    return items if isinstance(items, list) else []


def _source(meeting: Row) -> Row:
    return {"meeting_id": meeting["id"], "meeting_title": effective_title(meeting) or f"Reunião {meeting['id']}",
            "started_at": meeting["started_at"], "series_name": meeting["series_name"], "series_id": meeting["series_id"]}


def _revisions(store: Store) -> tuple[dict[int, str], set[int]]:
    waiting: dict[int, str] = {}
    moved = set()
    for aid, field, before, after in store.core.q(
            "SELECT entity_id, field, before, after FROM revisions WHERE entity='action_item' AND author='usuario' "
            "AND field IN ('due','owner_text','awaiting') ORDER BY id"):
        if field == "awaiting":
            waiting[aid] = after or ""
        elif field == "owner_text":
            waiting.pop(aid, None)
        elif before != after and valid_date(before) and valid_date(after):
            moved.add(aid)
    return waiting, moved


def _actions(store: Store, meetings: dict[int, Row], series_id: int | None) -> dict[int, Row]:
    waiting, moved = _revisions(store)
    result = {}
    for action in store.actions.list_open(series_id=series_id):
        meeting = meetings.get(action["meeting_id"])
        if not meeting or meeting["summary_id"] != action["summary_id"]:
            continue
        pid = action["owner_person_id"]
        aid = action["id"]
        due = valid_date(action["due"])
        snapshot = [action, meeting["reviewed"], waiting.get(aid)]
        version = hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()
        result[aid] = {**_source(meeting), "id": aid, "key": f"actions:{aid}", "text": action["text"],
                       "summary_id": action["summary_id"], "version": version,
                       "owner": action["owner_name"] or action["owner_text"] or "", "owner_person_id": pid,
                       "is_me": bool(action["is_me"]), "awaiting": bool(pid and not action["is_me"] and waiting.get(aid) == str(pid)),
                       "due": due, "uncertain": bool(action["due"] and not due), "renegotiated": aid in moved,
                       "t_ms": action["t_ms"] if action["segment_id"] is None else None,
                       "ids": [action["segment_id"]], "proposals": []}
    return result


def _decisions(meeting: Row) -> list[Row]:
    rows = []
    for index, item in enumerate(_entries(meeting["reviewed_json"] or meeting["data_json"], "decisions")):
        if not isinstance(item, dict) or item.get("owner_person_id") or item.get("owner_text") or item.get("owner"):
            continue
        if isinstance(item.get("text"), str) and item["text"].strip():
            rows.append({**_source(meeting), "id": None, "key": f"decisions:{meeting['summary_id']}:{index}",
                         "text": item["text"], "t_ms": None, "ids": item.get("segment_ids"), "proposals": []})
    return rows


def _proposals(meeting: Row, actions: dict[int, Row]) -> list[Row]:
    result: list[Row] = []
    seen: set[int] = set()
    for item in _entries(meeting["data_json"], "resolved_actions"):
        if not isinstance(item, dict) or item.get("ignored") or item.get("status") not in (ActionStatus.DONE, ActionStatus.DISCARDED):
            continue
        aid = item.get("action_id")
        if type(aid) is not int or aid not in actions or aid in seen:
            continue
        action = actions[aid]
        if action["meeting_id"] == meeting["id"] or action["series_id"] != meeting["series_id"]:
            continue
        # A proposta foi gravada depois da ação que recebeu como contexto. IDs de ações podem ser reutilizados.
        if action["summary_id"] >= meeting["summary_id"]:
            continue
        signature = [meeting["summary_id"], meeting["started_at"], meeting["reviewed"], item, action["version"]]
        proposal = {**_source(meeting), "status": item["status"], "reason": str(item.get("reason") or ""),
                    "version": hashlib.sha256(json.dumps(signature, sort_keys=True).encode()).hexdigest(),
                    "ids": item.get("segment_ids"), "t_ms": None}
        action["proposals"].append(proposal)
        result.append(proposal)
        seen.add(aid)
    return result


def _evidence(store: Store, meetings: dict[int, Row], sources: list[Row]) -> None:
    wanted: dict[int, list[Row]] = defaultdict(list)
    for source in sources:
        ids = source.pop("ids")
        if isinstance(ids, list):
            for sid in ids:
                if type(sid) is int and 0 < sid < 2**63:
                    wanted[sid].append(source)
    for batch in batched(wanted, 500):
        marks = ",".join("?" for _ in batch)
        for sid, mid, job, ms in store.core.q(
                f"SELECT id,meeting_id,job_id,t_start_ms FROM segments WHERE id IN ({marks})", batch):  # noqa: S608
            for source in wanted[sid]:
                if mid == source["meeting_id"] and meetings[mid]["job_id"] in (None, job) and ms >= 0:
                    source["t_ms"] = min(source["t_ms"], ms) if source["t_ms"] is not None else ms


def _key(item: Row) -> str:
    if item["key"].startswith("actions:"):
        return str(item["key"])
    return f"decisions:{item['summary_id']}:{item['key'].split(':')[1]}"


def _components(store: Store, meetings: dict[int, Row], sources: dict[str, Row]) -> list[list[Row]]:
    """Componente conexo por vínculo humano, inclusive cadeias e mais de uma origem na mesma reunião."""
    edges: dict[str, set[str]] = defaultdict(set)
    for mid, meeting in meetings.items():
        if not meeting["linked"]:
            continue
        for pair in series_changes.list_changes(store, mid):
            left, right = _key(pair["before"]), _key(pair["after"])
            if pair["state"] != "confirmed" or right not in sources:
                continue
            if pair["kind"] == "due":
                sources[right]["renegotiated"] = True
            if left in sources:
                edges[left].add(right)
                edges[right].add(left)
    groups = []
    seen: set[str] = set()
    for key in sources:
        if key in seen:
            continue
        pending = [key]
        group = []
        while pending:
            current = pending.pop()
            if current not in seen:
                seen.add(current)
                group.append(sources[current])
                pending.extend(edges[current] - seen)
        groups.append(group)
    return groups


def _bucket(item: Row) -> str:
    if item["id"] is None:
        return "decisions"
    if not item["owner_person_id"]:
        return "unassigned"
    if item["is_me"]:
        return "mine"
    return "waiting" if item["awaiting"] else "others"


def _group(items: list[Row], today: str) -> Row:
    current = items[0]
    tags = [_bucket(current)]
    meetings = len({i["meeting_id"] for i in items})
    if meetings > 1:
        tags.append("repeated")
    if any(i.get("renegotiated") for i in items):
        tags.append("renegotiated")
    if any(i["proposals"] for i in items):
        tags.append("proposals")
    if current.get("due") and current["due"] < today:
        tags.append("overdue")
    return {"origins": items, "meetings": meetings, "tags": tags}


def _order(meetings: dict[int, Row], item: Row) -> tuple[float, int, str]:
    mid = item["meeting_id"]
    return meetings[mid]["instant"] or 0, mid, item["key"]


def overdue_count(store: Store) -> int:
    """A barra lateral segue os mesmos vínculos do radar, sem buscar falas nem enviar as atas."""
    with store.core.snapshot():
        meetings = current_minutes(store, None, details=False)
        sources = {}
        for action in store.actions.list_open():
            mid = action["meeting_id"]
            if mid in meetings and meetings[mid]["summary_id"] == action["summary_id"]:
                key = f"actions:{action['id']}"
                sources[key] = {"key": key, "meeting_id": mid, "due": valid_date(action["due"])}
        today = datetime.now(UTC).astimezone().date().isoformat()
        total = 0
        for component in _components(store, meetings, sources):
            current = max(component, key=lambda i: _order(meetings, i))
            if current["due"] and current["due"] < today:
                total += 1
        return total


def radar(store: Store, *, series_id: int | None = None, person_id: int | None = None,
          date_from: str | None = None, date_to: str | None = None) -> Row:
    with store.core.snapshot():
        meetings = current_minutes(store, series_id)
        actions = _actions(store, meetings, series_id)
        sources = {item["key"]: item for item in actions.values()}
        evidence = list(sources.values())
        for meeting in meetings.values():
            for decision in _decisions(meeting):
                sources[decision["key"]] = decision
                evidence.append(decision)
            evidence.extend(_proposals(meeting, actions))
        _evidence(store, meetings, evidence)
        groups = []
        today = datetime.now(UTC).astimezone().date().isoformat()
        for component in _components(store, meetings, sources):
            items = [i for i in component
                     if (date_from or "") <= (meetings[i["meeting_id"]]["local_day"] or "") <= (date_to or "9999-12-31")]
            items.sort(key=lambda i: _order(meetings, i), reverse=True)
            if items and (person_id is None or items[0].get("owner_person_id") == person_id):
                groups.append(_group(items, today))
        groups.sort(key=lambda g: (g["origins"][0].get("due") or "9999-99-99", g["origins"][0]["key"]))
        counts = {tag: sum(tag in group["tags"] for group in groups) for tag in FILTERS}
        return {"groups": groups, "counts": {"all": len(groups), **counts}}


def _origin(store: Store, meetings: dict[int, Row], aid: int) -> Row | None:
    row = store.actions.get(aid)
    if not row or row["meeting_id"] not in meetings:
        return None
    mid = row["meeting_id"]
    return _actions(store, {mid: meetings[mid]}, meetings[mid]["series_id"]).get(aid)


def update(store: Store, aid: int, version: str, awaiting: bool | None) -> int:
    """A espera e a conclusão valem só para a origem exibida. O SQLite pode reutilizar IDs após exclusão."""
    with store.transaction():
        action = _origin(store, current_minutes(store, None), aid)
        if not action or action["version"] != version:
            raise ValueError("A ação mudou. Confira o radar.")
        if awaiting is None:
            store.actions.set_status(aid, ActionStatus.DONE)
        else:
            if not action["owner_person_id"] or action["is_me"]:
                raise ValueError("Selecione uma entrega de outra pessoa.")
            if action["awaiting"] != awaiting:
                owner = str(action["owner_person_id"])
                store.add_revision("action_item", aid, "awaiting", None if awaiting else owner, owner if awaiting else None, "usuario")
        return int(action["meeting_id"])


def check_proposal(store: Store, mid: int, aid: int, version: str, status: str) -> None:
    meetings = current_minutes(store, None)
    if mid in meetings and (action := _origin(store, meetings, aid)):
        for item in _proposals(meetings[mid], {aid: action}):
            if item["version"] == version and item["status"] == status:
                return
    raise ValueError("A proposta mudou. Confira o radar antes de responder.")
