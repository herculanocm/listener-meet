"""F6.28. Indicadores locais sobre IDs únicos e uma única fotografia do banco."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any

from ..llm.evidence import normalize
from ..model import ActionStatus, ClusterStatus, DecisionSource, SummaryKind, SummaryStatus
from .action_radar import current_minutes
from .current_clusters import current_clusters
from .meetings import effective_title

if TYPE_CHECKING:
    from .db import Store

type Row = dict[str, Any]
type Model = tuple[str, str]


@dataclass(frozen=True)
class Selection:
    series: int | None
    start: str | None
    end: str | None
    model: Model | None

    def includes(self, day: str | None) -> bool:
        return (not self.start or bool(day and day >= self.start)) and (not self.end or bool(day and day <= self.end))


def _meetings(store: Store, selection: Selection) -> dict[int, Row]:
    meetings = {}
    for row in store.core.q(
        "SELECT m.id,m.title,m.title_llm,m.started_at,m.duration_ms,m.series_id,s.name AS series_name,"
        "date(m.started_at,'localtime') AS day FROM meetings m LEFT JOIN series s ON s.id=m.series_id "
        "WHERE (? IS NULL OR m.series_id=?) ORDER BY julianday(m.started_at) DESC,m.id DESC",
        (selection.series, selection.series),
    ):
        if selection.includes(row["day"]):
            item = dict(row)
            item["title"] = effective_title(item) or f"Reunião {row['id']}"
            del item["title_llm"]
            item["minutes"] = "missing"
            meetings[item["id"]] = item
    return meetings


def _edited(store: Store) -> set[int]:
    return {
        r[0]
        for r in store.core.q(
            "SELECT entity_id FROM revisions WHERE entity='summary' AND author='usuario' AND field='text_edited' "
            "AND before IS NOT after UNION SELECT a.summary_id FROM revisions r JOIN action_items a ON a.id=r.entity_id "
            "WHERE r.entity='action_item' AND r.author='usuario' AND r.field IN ('text','owner_text','due') AND r.before IS NOT r.after"
        )
    }


def _models(store: Store, selection: Selection, meetings: dict[int, Row]) -> list[Row]:
    groups: dict[Model, Row] = {}
    edited = _edited(store)

    def group(mid: int | None, provider: str, model: str) -> Row:
        data = groups.setdefault(
            (provider, model),
            {"provider": provider, "model": model, "meetings": set(), "calls": 0, "unpriced": 0,
             "cost_usd": None, "unlinked": 0, "summaries": 0, "edited": 0},
        )
        if mid is not None:
            data["meetings"].add(mid)
        return data

    for mid, sid, kind, provider, model in store.core.q(
        "SELECT meeting_id,id,kind,provider,model FROM summaries WHERE status=?", (SummaryStatus.CURRENT,)
    ):
        if mid not in meetings:
            continue
        if kind == SummaryKind.MINUTES:
            meetings[mid]["minutes"] = "unavailable"
        key = (provider or "", model or "")
        if not selection.model or key == selection.model:
            row = group(mid, *key)
            row["summaries"] += 1
            row["edited"] += int(sid in edited)
    _calls(store, selection, meetings, group)
    for row in groups.values():
        row["meetings"] = sorted(row["meetings"])
    return [groups[k] for k in sorted(groups)]


def _calls(store: Store, selection: Selection, meetings: dict[int, Row], group: Callable[[int | None, str, str], Row]) -> None:
    for mid, provider, model, cost, day in store.core.q(
        "SELECT meeting_id,provider,model,cost_usd,date(created_at,'localtime') FROM llm_calls"
    ):
        if selection.model and selection.model != (provider, model):
            continue
        if mid is None:
            if selection.series is not None or not selection.includes(day):
                continue
        elif mid not in meetings:
            continue
        row = group(mid, provider, model)
        row["calls"] += 1
        row["unlinked"] += int(mid is None)
        if cost is None:
            row["unpriced"] += 1
        else:
            row["cost_usd"] = (row["cost_usd"] or 0) + cost


def _object(raw: str | None) -> Row:
    try:
        data = json.loads(raw or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _texts(data: Row, key: str) -> list[str]:
    items = data.get(key)
    return (
        [item["text"].strip() for item in items if isinstance(item, dict) and isinstance(item.get("text"), str) and item["text"].strip()]
        if isinstance(items, list)
        else []
    )


def _topics(meetings: dict[int, Row], minutes: dict[int, Row], check: Callable[[], None]) -> list[Row]:
    repeated: dict[tuple[int, str], Row] = {}
    for mid, row in minutes.items():
        check()
        meeting = meetings[mid]
        data = _object(row["reviewed_json"] or row["data_json"])
        if _texts(data, "decisions"):
            meeting["minutes"] = "decided"
        elif data.get("decisions") == []:
            meeting["minutes"] = "empty"
        series = row["series_id"]
        if series is None:
            continue
        for field in ("decisions", "open_points", "next_steps"):
            for text in _texts(data, field):
                if key := normalize(text):
                    topic = repeated.setdefault((series, key), {"text": text, "series_name": row["series_name"], "meetings": []})
                    if not topic["meetings"] or topic["meetings"][-1] != mid:
                        topic["meetings"].append(mid)
    return sorted((t for t in repeated.values() if len(t["meetings"]) > 1), key=lambda t: -len(t["meetings"]))


def _proposals(store: Store, minutes: dict[int, Row]) -> Row:
    accepted: set[tuple[int, int]] = set()
    ignored: set[tuple[int, int]] = set()
    ids = {m["summary_id"] for m in minutes.values()}
    for sid, aid in store.core.q(
        "SELECT entity_id,after FROM revisions WHERE entity='summary' AND field='proposal_accepted' AND author='usuario'"
    ):
        if sid in ids and aid and aid.isdecimal():
            accepted.add((sid, int(aid)))
    for row in minutes.values():
        items = _object(row["data_json"]).get("resolved_actions")
        if isinstance(items, list):
            for item in items:
                if isinstance(item, dict) and item.get("ignored") and type(item.get("action_id")) is int:
                    ignored.add((row["summary_id"], item["action_id"]))
    return {"accepted": len(accepted - ignored), "decided": len(accepted | ignored)}


def _elapsed_days(start: str | None, end: str | None) -> float | None:
    if not start or not end:
        return None
    try:
        elapsed = datetime.fromisoformat(end) - datetime.fromisoformat(start)
    except (TypeError, ValueError):
        # Data impossível ou mistura de instantes com e sem fuso.
        return None
    return elapsed.total_seconds() / 86400


def _actions(store: Store, minutes: dict[int, Row]) -> Row:
    pending = done = 0
    times = []
    for mid, sid, status, created, closed in store.core.q(
        "WITH closed AS (SELECT entity_id,MAX(id) AS rid FROM revisions WHERE entity='action_item' AND field='status' "
        "AND after=? GROUP BY entity_id) SELECT a.meeting_id,a.summary_id,a.status,"
        "a.created_at,r.created_at FROM action_items a LEFT JOIN closed c ON c.entity_id=a.id "
        "LEFT JOIN revisions r ON r.id=c.rid WHERE a.status IN (?,?)",
        (ActionStatus.DONE, ActionStatus.OPEN, ActionStatus.DONE),
    ):
        if mid not in minutes or minutes[mid]["summary_id"] != sid:
            continue
        if status == ActionStatus.OPEN:
            pending += 1
        else:
            done += 1
            elapsed = _elapsed_days(created, closed)
            if elapsed is not None and elapsed >= 0:
                times.append(elapsed)
    return {"pending": pending, "done": done, "measured": len(times), "mean_days": sum(times) / len(times) if times else None}


def _voices(store: Store, meetings: dict[int, Row], user_cluster: str) -> Row:
    originals: dict[int, str | None] = {}
    for cid, before in store.core.q(
        "SELECT entity_id,before FROM revisions WHERE entity='cluster' AND field='person_id' AND author='usuario' ORDER BY id"
    ):
        originals.setdefault(cid, before)
    total = reviewed = verified = matched = suggested = accepted = 0
    cols = "c.id,c.meeting_id,c.status,c.person_id,c.decision_source,c.llm_person_id,TRIM(COALESCE(c.llm_name,''))!='' AS named"
    for row in current_clusters(store, cols, user_cluster):
        if row["meeting_id"] not in meetings:
            continue
        total += 1
        if row["status"] != ClusterStatus.CONFIRMED or row["person_id"] is None:
            continue
        reviewed += 1
        original = originals.get(row["id"])
        if original and original.isdecimal():
            verified += 1
            matched += int(original == str(row["person_id"]))
        source = row["decision_source"]
        if source in (DecisionSource.USER_LLM, DecisionSource.USER_OTHER, DecisionSource.USER_PYANNOTE) and (
            row["llm_person_id"] is not None or row["named"] or source == DecisionSource.USER_LLM
        ):
            suggested += 1
            accepted += int(source == DecisionSource.USER_LLM)
    return {"total": total, "reviewed": reviewed, "verified": verified, "matched": matched, "suggested": suggested, "accepted": accepted}


def _projects(meetings: dict[int, Row]) -> list[Row]:
    projects: dict[int | None, Row] = {}
    for mid, row in meetings.items():
        project = projects.setdefault(
            row["series_id"], {"series_name": row["series_name"], "meetings": [], "measured": 0, "duration_ms": None}
        )
        project["meetings"].append(mid)
        if row["duration_ms"] is not None and row["duration_ms"] >= 0:
            project["measured"] += 1
            project["duration_ms"] = (project["duration_ms"] or 0) + row["duration_ms"]
    return list(projects.values())


def report(store: Store, selection: Selection, user_cluster: str, check: Callable[[], None]) -> Row:
    meetings = _meetings(store, selection)
    models = _models(store, selection, meetings)
    if selection.model:
        selected = {mid for row in models for mid in row["meetings"]}
        meetings = {mid: m for mid, m in meetings.items() if mid in selected}
    check()
    minutes = {mid: m for mid, m in current_minutes(store, selection.series).items() if mid in meetings}
    topics = _topics(meetings, minutes, check)
    options = store.core.q(
        "SELECT provider,model FROM llm_calls UNION SELECT provider,model FROM summaries WHERE status=? ORDER BY provider,model",
        (SummaryStatus.CURRENT,),
    )
    series = store.core.q("SELECT id,name FROM series ORDER BY name,id")
    return {
        "series": [dict(r) for r in series],
        "options": [dict(r) for r in options if r["provider"] and r["model"]],
        "meetings": list(meetings.values()),
        "projects": _projects(meetings),
        "models": models,
        "topics": topics,
        "actions": _actions(store, minutes),
        "proposals": _proposals(store, minutes),
        "voices": _voices(store, meetings, user_cluster),
    }
