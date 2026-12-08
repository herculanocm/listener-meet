"""Rotas de reuniões do serviço local (F6, D-126): detalhe, transcrição, linha do tempo, resumos/ata/ações,
marcadores, chat da reunião, exportação (.md/.docx) e áudio WAV/waveform (listagem em `meetings_list.py`)."""
from __future__ import annotations

import json
import threading
from datetime import date, datetime
from typing import Any

from ..config.language import meeting_language
from ..model import ActionStatus, JobStep
from ..store.meetings import effective_title
from .meetings_list import PERIOD_DAYS, _USER_CLUSTER, list_meetings, period_dates
from .runtime import ServiceRuntime
from .series_api import parse_optional_series_id

__all__ = ["PERIOD_DAYS", "_USER_CLUSTER", "list_meetings", "period_dates"]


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
    from ..config.defaults import SPECS
    from ..llm.jobconfig import image_capable
    from ..llm.minutes_templates import template_from_data_json
    from ..llm.types import ModelClass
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
    raw_sid = m.get("series_id")
    sid = int(raw_sid) if raw_sid is not None else None
    srow = rt.store.series.get(sid) if sid is not None else None
    return {
        "id": meeting_id, "title": effective_title(m) or f"Reunião {meeting_id}",
        "title_user": m.get("title"), "title_llm": m.get("title_llm"),
        "started_at": m.get("started_at"), "ended_at": m.get("ended_at"), "duration_ms": m.get("duration_ms"),
        "platform": m.get("platform"), "status": m.get("status"), "language": meeting_language(rt.store, m),
        "is_in_room": bool(m.get("is_in_room")), "goal": m.get("goal"), "glossary": m.get("glossary"),
        "minutes_template": str(m.get("minutes_template") or "padrao"),
        "series_id": sid, "series_name": str(srow["name"]) if srow else None,
        "has_screen": bool(m.get("screen_file")) and bool(rt.store.screen.list_chunks(meeting_id)),
        "strong_image_capable": image_capable(rt.store, model_class=ModelClass.STRONG),
        "minutes_visual_default": bool(rt.store.get(SPECS["llm.minutes_visual"])),
        "minutes_max_images": int(rt.store.get(SPECS["llm.minutes_max_images"])),
        "participants": people,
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
    if "series_id" in body:
        sid = parse_optional_series_id(body.get("series_id"))
        if rt.store.meetings.set_series(meeting_id, sid):
            rt.bus.publish("series.changed", {"meeting_id": meeting_id, "series_id": sid})
            changed = True
    if body.get("language") and rt.store.meetings.change_language(meeting_id, str(body["language"])):
        request_reprocess(rt.store, meeting_id)
        rt.launch_worker(light=False)
        changed = True
    if changed:
        rt.bus.publish("meetings.changed", {"meeting_id": meeting_id})
    return get_meeting_detail(rt, meeting_id)


def delete_meeting(rt: ServiceRuntime, meeting_id: int) -> dict[str, Any]:
    from ..media.screen_chapters import meeting_lock

    if rt.store.get_meeting(meeting_id) is None:
        raise KeyError(f"reunião {meeting_id} não encontrada")
    with meeting_lock(rt.store, meeting_id):
        rt.store.delete_meeting(meeting_id)
    rt.bus.publish("meetings.changed", {"deleted_id": meeting_id})
    return {"deleted": True, "id": meeting_id}


def delete_meeting_screen(rt: ServiceRuntime, meeting_id: int) -> dict[str, Any]:
    from ..media.screen_chapters import meeting_lock

    if rt.store.get_meeting(meeting_id) is None:
        raise KeyError(f"reunião {meeting_id} não encontrada")
    with meeting_lock(rt.store, meeting_id):
        res = rt.store.screen.delete_for_meeting(meeting_id)
        rt.store.screen_chapters.delete_for_meeting(meeting_id)
    rt.bus.publish("meetings.changed", {"meeting_id": meeting_id})
    return {"deleted": True, "chunks": res.chunks, "bytes": res.data_bytes}


def get_transcript(rt: ServiceRuntime, meeting_id: int, params: dict[str, str]) -> dict[str, Any]:
    from ..pipeline import review, voices

    prefer_llm = params.get("mode", "revised") != "original"
    rows = review.transcript_rows(rt.store, meeting_id, prefer_llm=prefer_llm)
    has_revised = any(r.text_llm for r in rows)
    identified = {r.person_id: r.name for r in rows if r.person_id is not None}
    short_names = voices.short_display_names(identified)
    return {
        "meeting_id": meeting_id,
        "has_revised": has_revised,
        "rows": [{
            "segment_id": r.segment_id, "channel": r.channel, "t_start_ms": r.t_start_ms, "t_end_ms": r.t_end_ms,
            "stamp": r.stamp, "name": r.name,
            "display_name": short_names.get(r.person_id, r.name) if r.person_id is not None else r.name,
            "role": r.role, "person_id": r.person_id, "cluster_id": r.cluster_id,
            "text": r.shown_text,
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
    raw_inc = body.get("include_screen")
    if raw_inc is not None and not isinstance(raw_inc, bool):
        raise TypeError("include_screen deve ser booleano")
    if species == "minutes" and body.get("template") is not None:
        rt.store.meetings.set_minutes_template(meeting_id, str(body.get("template") or ""))
    tasks = (JobStep.MINUTES,) if species == "minutes" else (JobStep.EXECUTIVE, JobStep.PRE_SUMMARY)
    res = llm_requests.request(rt.store, meeting_id, tasks, mode, origin="workspace",
                               include_screen=raw_inc if species == "minutes" else None)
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
