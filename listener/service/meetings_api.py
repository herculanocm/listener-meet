"""Rotas de reuniões do serviço local (F6, D-126): listagem, detalhe, transcrição, linha do tempo, resumos/ata/ações,
marcadores, chat da reunião, exportação (.md/.docx) e áudio WAV/waveform."""
from __future__ import annotations

import json
import threading
from datetime import date, datetime, timedelta
from itertools import batched
from typing import Any, cast

from ..config.language import PT, default_language, meeting_language, output_code
from ..model import PIPELINE_JOB_KINDS, ActionStatus, ClusterStatus, JobStatus, JobStep, MeetingStatus, SummaryKind, SummaryStatus
from ..store.jobs import ACTIVE
from ..store.meetings import effective_title
from ..store.segments import ClusterRow, resolve_person, role_of
from .runtime import ServiceRuntime

PERIOD_DAYS = {"7d": 7, "30d": 30, "90d": 90}
# Rótulo do cluster do canal L do usuário: o mesmo `pipeline.runner.USER_CLUSTER`, copiado para o serviço não importar
# o runner (que traz o scipy) ao subir; `test_user_cluster_label_matches_runner` prende os dois (0.22.1)
_USER_CLUSTER = "L"
_PENDING_STATUSES = frozenset({str(ClusterStatus.AMBIGUOUS), str(ClusterStatus.UNNAMED)})
_PROCESSED_STATUSES = frozenset({str(MeetingStatus.PROCESSED), str(MeetingStatus.REVIEWED)})


def period_dates(period: str | None) -> tuple[str | None, str | None]:
    if not period or period == "all":
        return None, None
    days = PERIOD_DAYS.get(period)
    if days is None:
        return None, None
    today = datetime.now().astimezone().date()
    return (today - timedelta(days=days)).isoformat(), today.isoformat()


def _query_in(rt: ServiceRuntime, sql_tpl: str, ids: list[int], prefix: tuple[Any, ...] = ()) -> list[Any]:
    rows: list[Any] = []
    for part in batched(ids, 500):
        marks = ",".join("?" * len(part))
        rows.extend(rt.store._q(sql_tpl.format(marks=marks), (*prefix, *part)))
    return rows


def _filter_overview(rt: ServiceRuntime, params: dict[str, str]) -> list[tuple[dict[str, Any], str]]:
    date_from, date_to = period_dates(params.get("period"))
    person_id = int(params["person_id"]) if params.get("person_id", "").isdigit() else None
    status_filter = params.get("status", "").strip()
    query = params.get("q", "").strip().lower()
    allowed_ids = set(rt.store.people.meetings_of(person_id)) if person_id is not None else None
    selected: list[tuple[dict[str, Any], str]] = []
    for row in rt.store.meetings.overview(date_from, date_to):
        mid = int(row["id"])
        if allowed_ids is not None and mid not in allowed_ids:
            continue
        if status_filter and str(row.get("status") or "") != status_filter:
            continue
        title = effective_title(row) or f"Reunião {mid}"
        if query and query not in title.lower():
            continue
        selected.append((row, title))
    return selected


def _batch_current_jobs(rt: ServiceRuntime, rows: list[dict[str, Any]]) -> dict[int, int | None]:
    done_s = str(JobStatus.DONE)
    done_max: dict[int, int] = {}
    active_min: dict[int, int] = {}
    j_sql = "SELECT meeting_id, status, id FROM processing_jobs WHERE kind IN (?, ?) AND status IN (?, ?, ?, ?) AND meeting_id IN ({marks})"
    for j in _query_in(rt, j_sql, [int(r["id"]) for r in rows], (*PIPELINE_JOB_KINDS, done_s, *ACTIVE)):
        jm, jid = int(j["meeting_id"]), int(j["id"])
        if str(j["status"]) == done_s:
            if jm not in done_max or jid > done_max[jm]:
                done_max[jm] = jid
        elif jm not in active_min or jid < active_min[jm]:
            active_min[jm] = jid
    out: dict[int, int | None] = {
        int(r["id"]): (done_max[int(r["id"])] if int(r["id"]) in done_max
                       else active_min[int(r["id"])] if int(r["id"]) in active_min
                       else (int(r["job_id"]) if r.get("job_id") is not None else None))
        for r in rows
    }
    missing = [mid for mid, jid in out.items() if jid is None]
    if missing:
        for sr in _query_in(rt, "SELECT meeting_id, MAX(job_id) AS jid FROM segments WHERE meeting_id IN ({marks}) GROUP BY meeting_id",
                            missing):
            if sr["jid"] is not None:
                out[int(sr["meeting_id"])] = int(sr["jid"])
    return out


def _batch_clusters(rt: ServiceRuntime, jobs_by_mid: dict[int, int | None]) -> tuple[dict[int, dict[int, ClusterRow]], dict[int, int]]:
    c_sql = ("SELECT id, meeting_id, job_id, channel, cluster, person_id, status, merged_into "
             "FROM clusters WHERE meeting_id IN ({marks}) ORDER BY meeting_id, id")
    clusters_by_mid: dict[int, dict[int, ClusterRow]] = {}
    pending_by_mid: dict[int, int] = {}
    for r in _query_in(rt, c_sql, list(jobs_by_mid)):
        mid = int(r["meeting_id"])
        jid = jobs_by_mid[mid]
        if jid is not None and int(r["job_id"]) != jid:
            continue
        clusters_by_mid.setdefault(mid, {})[int(r["id"])] = cast(ClusterRow, dict(r))
        if (not (r["channel"] == "L" and r["cluster"] == _USER_CLUSTER)
                and str(r["status"]) in _PENDING_STATUSES and r["merged_into"] is None):
            pending_by_mid[mid] = pending_by_mid.get(mid, 0) + 1
    return clusters_by_mid, pending_by_mid


def _batch_participants(rt: ServiceRuntime, jobs_by_mid: dict[int, int | None],
                        clusters_by_mid: dict[int, dict[int, ClusterRow]]) -> dict[int, list[str]]:
    people = {int(p["id"]): dict(p) for p in rt.store.people.list_people()}
    # F6.3 (1A.2): `DISTINCT` + subconsulta `LIMIT 1` pelo índice `(meeting_id, t_start_ms)` evita B-tree de `GROUP BY` em 90k falas.
    s_sql = (
        "WITH spk AS (SELECT DISTINCT meeting_id, job_id, person_id, cluster_id, role_at_time FROM segments "
        "WHERE meeting_id IN ({marks}) AND (person_id IS NOT NULL OR cluster_id IS NOT NULL)) "
        "SELECT spk.meeting_id, spk.job_id, spk.person_id, spk.cluster_id, spk.role_at_time, "
        "(SELECT s.t_start_ms FROM segments s WHERE s.meeting_id = spk.meeting_id AND s.job_id IS spk.job_id "
        "AND s.person_id IS spk.person_id AND s.cluster_id IS spk.cluster_id AND s.role_at_time IS spk.role_at_time "
        "ORDER BY s.t_start_ms LIMIT 1) AS first FROM spk"
    )
    seg_rows = sorted(_query_in(rt, s_sql, list(jobs_by_mid)), key=lambda r: (int(r["meeting_id"]), int(r["first"] or 0)))
    seen: dict[int, dict[str, None]] = {}
    for s in seg_rows:
        mid = int(s["meeting_id"])
        jid = jobs_by_mid[mid]
        if jid is not None and s["job_id"] != jid:
            continue
        pid, cid = s["person_id"], s["cluster_id"]
        clusters = clusters_by_mid.get(mid, {})
        if pid is None and cid is not None and int(cid) in clusters:
            pid = resolve_person(clusters[int(cid)], clusters)
        person = people.get(int(pid)) if pid is not None else None
        if person is not None:
            role = role_of({"role_at_time": s["role_at_time"]}, person)
            name = str(person["name"])
            seen.setdefault(mid, {}).setdefault(f"{name} — {role}" if role else name, None)
    return {mid: list(names) for mid, names in seen.items()}


def list_meetings(rt: ServiceRuntime, params: dict[str, str]) -> dict[str, Any]:
    """F6.3 (1A.2): lista reuniões em lote sem N+1 (<= 20 instruções SQL para 200 reuniões)."""
    selected = _filter_overview(rt, params)
    if not selected:
        return {"meetings": [], "total": 0}
    rows = [row for row, _ in selected]
    mids = [int(r["id"]) for r in rows]
    default_lang = default_language(rt.store)
    meta_sql = "SELECT id, platform, language, screen_file FROM meetings WHERE id IN ({marks})"
    meta_by_mid = {int(r["id"]): r for r in _query_in(rt, meta_sql, mids)}
    jobs_by_mid = _batch_current_jobs(rt, rows)
    clusters_by_mid, pending_by_mid = _batch_clusters(rt, jobs_by_mid)
    participants_by_mid = _batch_participants(rt, jobs_by_mid, clusters_by_mid)
    pre_sql = ("SELECT meeting_id, text_edited, text_llm FROM summaries "
               "WHERE kind = ? AND status = ? AND meeting_id IN ({marks}) ORDER BY meeting_id, id")
    pre_by_mid = {int(r["meeting_id"]): str(r["text_edited"] or r["text_llm"] or "")
                  for r in _query_in(rt, pre_sql, mids, (str(SummaryKind.PRE_SUMMARY), str(SummaryStatus.CURRENT)))}
    items: list[dict[str, Any]] = []
    for row, title in selected:
        mid = int(row["id"])
        meta = meta_by_mid.get(mid)
        code = meta["language"] if meta else None
        lang = output_code(str(code)) if code else (PT if str(row.get("status")) in _PROCESSED_STATUSES else default_lang)
        items.append({
            "id": mid, "title": title, "title_user": row.get("title"), "title_llm": row.get("title_llm"),
            "started_at": row.get("started_at"), "duration_ms": row.get("duration_ms"), "status": row.get("status"),
            "platform": meta["platform"] if meta else None, "language": lang, "cost_usd": float(row.get("cost_usd") or 0.0),
            "pending_voices": pending_by_mid.get(mid, 0), "participants": participants_by_mid.get(mid, []),
            "has_screen": bool(meta["screen_file"]) if meta else False, "pre_summary": pre_by_mid.get(mid, ""),
        })
    return {"meetings": items, "total": len(items)}


def _serialize_meeting_actions(rt: ServiceRuntime, meeting_id: int) -> list[dict[str, Any]]:
    people_by_id = {int(p["id"]): str(p["name"]) for p in rt.store.people.list_people()}
    actions: list[dict[str, Any]] = []
    for a in rt.store.actions.list_for_meeting(meeting_id):
        row: dict[str, Any] = dict(a)
        pid = a.get("owner_person_id")
        row["owner"] = people_by_id.get(int(pid), "") if pid is not None else str(a.get("owner_text") or "")
        actions.append(row)
    return actions


def get_meeting_detail(rt: ServiceRuntime, meeting_id: int) -> dict[str, Any]:
    from ..llm.minutes_templates import template_from_data_json
    from ..pipeline import llm_requests, review
    from . import copilot_api

    m = rt.store.get_meeting(meeting_id)
    if m is None:
        raise KeyError(f"reunião {meeting_id} não encontrada")
    summaries_map = rt.store.summaries.current_all(meeting_id)
    summaries: dict[str, Any] = {
        kind: {
            "id": int(srow["id"]), "kind": kind, "text": rt.store.summaries.display_text(srow),
            "text_llm": srow.get("text_llm") or "", "text_edited": srow.get("text_edited"),
            "provider": srow.get("provider"), "model": srow.get("model"), "created_at": srow.get("created_at"),
            "template": template_from_data_json(srow.get("data_json")),
        }
        for kind, srow in summaries_map.items()
    }
    actions = _serialize_meeting_actions(rt, meeting_id)
    action_proposals = copilot_api.list_action_proposals(rt, meeting_id)
    markers = [dict(mk) for mk in rt.store.list_markers(meeting_id)]
    people = review.participants(rt.store, meeting_id)
    rev_items = review.review_items(rt.store, meeting_id)
    cost = sum(float(c.get("cost_usd") or 0.0) for c in rt.store.llm_calls.list_for_meeting(meeting_id))
    req_states = {str(sp): {"state": str(st.state), "when": st.when, "error": st.error, "reasons": list(st.reasons)}
                  for sp, st in llm_requests.request_states(rt.store, meeting_id).items()}
    return {
        "id": meeting_id, "title": effective_title(m) or f"Reunião {meeting_id}",
        "title_user": m.get("title"), "title_llm": m.get("title_llm"),
        "started_at": m.get("started_at"), "ended_at": m.get("ended_at"), "duration_ms": m.get("duration_ms"),
        "platform": m.get("platform"), "status": m.get("status"), "language": meeting_language(rt.store, m),
        "is_in_room": bool(m.get("is_in_room")), "goal": m.get("goal"), "glossary": m.get("glossary"),
        "minutes_template": str(m.get("minutes_template") or "padrao"),
        "has_screen": bool(m.get("screen_file")) and bool(rt.store.screen.list_chunks(meeting_id)), "participants": people,
        "pending_voices": len(review.pending(rev_items)), "total_voices": len(rev_items),
        "cost_usd": round(cost, 6), "summaries": summaries, "actions": actions,
        "action_proposals": action_proposals, "markers": markers, "request_states": req_states,
    }


def update_meeting(rt: ServiceRuntime, meeting_id: int, body: dict[str, Any]) -> dict[str, Any]:
    from ..pipeline.reprocess import request_reprocess

    if rt.store.get_meeting(meeting_id) is None:
        raise KeyError(f"reunião {meeting_id} não encontrada")
    changed = False
    if "title" in body:
        rt.store.update_title(meeting_id, str(body["title"]).strip())
        rt.enqueue_index(meeting_id, "edit")
        changed = True
    if "goal" in body:
        rt.store.meetings.set_goal(meeting_id, str(body["goal"]))
        changed = True
    if "minutes_template" in body:
        rt.store.meetings.set_minutes_template(meeting_id, str(body.get("minutes_template") or ""))
        changed = True
    if body.get("language") and rt.store.meetings.change_language(meeting_id, str(body["language"])):
        request_reprocess(rt.store, meeting_id)
        rt.launch_worker(light=False)
        changed = True
    if changed:
        rt.bus.publish("meetings.changed", {"meeting_id": meeting_id})
    return get_meeting_detail(rt, meeting_id)


def delete_meeting(rt: ServiceRuntime, meeting_id: int) -> dict[str, Any]:
    if rt.store.get_meeting(meeting_id) is None:
        raise KeyError(f"reunião {meeting_id} não encontrada")
    rt.store.delete_meeting(meeting_id)
    rt.bus.publish("meetings.changed", {"deleted_id": meeting_id})
    return {"deleted": True, "id": meeting_id}


def delete_meeting_screen(rt: ServiceRuntime, meeting_id: int) -> dict[str, Any]:
    if rt.store.get_meeting(meeting_id) is None:
        raise KeyError(f"reunião {meeting_id} não encontrada")
    res = rt.store.screen.delete_for_meeting(meeting_id)
    rt.bus.publish("meetings.changed", {"meeting_id": meeting_id})
    return {"deleted": True, "chunks": res.chunks, "bytes": res.data_bytes}


def get_transcript(rt: ServiceRuntime, meeting_id: int, params: dict[str, str]) -> dict[str, Any]:
    from ..pipeline import review

    prefer_llm = params.get("mode", "revised") != "original"
    rows = review.transcript_rows(rt.store, meeting_id, prefer_llm=prefer_llm)
    has_revised = any(r.text_llm for r in rows)
    return {
        "meeting_id": meeting_id,
        "has_revised": has_revised,
        "rows": [{
            "segment_id": r.segment_id, "channel": r.channel, "t_start_ms": r.t_start_ms, "t_end_ms": r.t_end_ms,
            "stamp": r.stamp, "name": r.name, "role": r.role, "person_id": r.person_id, "text": r.shown_text,
            "text_original": r.text, "text_llm": r.text_llm, "play_from_ms": r.play_from_ms,
        } for r in rows],
    }


def get_timeline(rt: ServiceRuntime, meeting_id: int) -> dict[str, Any]:
    from ..pipeline import review

    m = rt.store.get_meeting(meeting_id)
    if m is None:
        raise KeyError(f"reunião {meeting_id} não encontrada")
    rows = review.transcript_rows(rt.store, meeting_id, prefer_llm=True)
    lanes_map: dict[str, dict[str, Any]] = {}
    for r in rows:
        key = r.name
        if key not in lanes_map:
            lanes_map[key] = {"label": r.name, "role": r.role, "person_id": r.person_id, "bars": []}
        lanes_map[key]["bars"].append({"t_start_ms": r.t_start_ms, "t_end_ms": r.t_end_ms, "segment_id": r.segment_id,
                                       "text": r.shown_text[:120]})
    markers = [{"id": int(mk["id"]), "t_ms": int(mk["t_ms"]), "note": str(mk.get("note") or "")}
               for mk in rt.store.list_markers(meeting_id)]
    dur = int(m.get("duration_ms") or max((r.t_end_ms for r in rows), default=0))
    return {"meeting_id": meeting_id, "duration_ms": dur, "lanes": list(lanes_map.values()), "markers": markers}


def edit_summary(rt: ServiceRuntime, meeting_id: int, kind: str, body: dict[str, Any]) -> dict[str, Any]:
    row = rt.store.summaries.current(meeting_id, kind)
    if row is None:
        raise KeyError(f"resumo {kind} ainda não existe para a reunião {meeting_id}")
    rt.store.summaries.set_text_edited(int(row["id"]), str(body.get("text") or ""))
    rt.enqueue_index(meeting_id, "edit")
    rt.bus.publish("meetings.changed", {"meeting_id": meeting_id})
    return get_meeting_detail(rt, meeting_id)


def request_generation(rt: ServiceRuntime, meeting_id: int, body: dict[str, Any]) -> dict[str, Any]:
    from ..pipeline import llm_requests

    species = str(body.get("species") or "minutes")
    mode = str(body.get("mode") or llm_requests.Mode.NAMES)
    if species == "minutes" and body.get("template") is not None:
        rt.store.meetings.set_minutes_template(meeting_id, str(body.get("template") or ""))
    tasks = (JobStep.MINUTES,) if species == "minutes" else (JobStep.EXECUTIVE, JobStep.PRE_SUMMARY)
    res = llm_requests.request(rt.store, meeting_id, tasks, mode, origin="workspace")
    if res.job_id is not None:
        rt.launch_worker(light=True)
    if not res.refused:
        rt.bus.publish("meetings.changed", {"meeting_id": meeting_id})
    return {"request_id": res.request_id, "job_id": res.job_id, "waiting": res.waiting,
            "outcome": str(res.outcome), "refused": res.refused}


def add_meeting_marker(rt: ServiceRuntime, meeting_id: int, body: dict[str, Any]) -> dict[str, Any]:
    t_ms = int(body.get("t_ms") or 0)
    note = str(body.get("note") or "").strip()
    mid = rt.store.add_marker(meeting_id, t_ms, note)
    rt.bus.publish("meetings.changed", {"meeting_id": meeting_id})
    return {"id": mid, "meeting_id": meeting_id, "t_ms": t_ms, "note": note}


def get_meeting_chat(rt: ServiceRuntime, meeting_id: int) -> dict[str, Any]:
    return {
        "meeting_id": meeting_id,
        "messages": [{
            "id": int(c["id"]), "role": c["role"], "text": c["text"], "provider": c.get("provider"),
            "model": c.get("model"), "citations": _parse_json(c.get("citations_json"), []),
            "cost_usd": c.get("cost_usd"), "created_at": c.get("created_at"),
        } for c in rt.store.chat.list_for_meeting(meeting_id)],
    }


def post_meeting_chat(rt: ServiceRuntime, meeting_id: int, body: dict[str, Any]) -> dict[str, Any]:
    from ..llm import chat_task

    question = str(body.get("question") or "").strip()
    if not question:
        raise ValueError("escreva uma pergunta")
    stop = threading.Event()
    res = chat_task.run_chat(rt.store, meeting_id, question, emit=lambda _c: None, cancelled=stop.is_set)
    if res.error is None:
        rt.bus.publish("meetings.changed", {"meeting_id": meeting_id})
    return {
        "ok": res.error is None, "error": res.error, "text": res.text,
        "citations": [{"t_ms": c.t_ms, "segment_id": c.segment_id} for c in res.citations],
        "cost_usd": res.cost_usd, "messages": get_meeting_chat(rt, meeting_id)["messages"],
    }


def export_meeting(rt: ServiceRuntime, meeting_id: int, body: dict[str, Any]) -> dict[str, Any]:
    return rt.exports.export_document(meeting_id, body)


def update_action(rt: ServiceRuntime, action_id: int, body: dict[str, Any]) -> dict[str, Any]:
    row = rt.store.actions.get(action_id)
    if row is None:
        raise KeyError(f"ação {action_id} não encontrada")
    meeting_id = int(row["meeting_id"])
    if "status" in body:
        rt.store.actions.set_status(action_id, ActionStatus(str(body["status"])))
    if "text" in body:
        rt.store.actions.set_text(action_id, str(body["text"]).strip())
    rt.enqueue_index(meeting_id, "edit")
    rt.bus.publish("meetings.changed", {"meeting_id": meeting_id})
    updated = rt.store.actions.get(action_id)
    return dict(updated) if updated else {}


def is_overdue(due: str | None) -> bool:
    if not due:
        return False
    try:
        return date.fromisoformat(due[:10]) < datetime.now().astimezone().date()
    except ValueError:
        return False


def _parse_json(raw: Any, fallback: Any) -> Any:
    if not raw:
        return fallback
    try:
        return json.loads(str(raw))
    except ValueError:
        return fallback
