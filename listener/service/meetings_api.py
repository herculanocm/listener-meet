"""Rotas de reuniões do serviço local (F6, D-126): detalhe, transcrição, linha do tempo, resumos/ata/ações,
marcadores, chat da reunião, exportação (.md/.docx) e áudio WAV/waveform (listagem em `meetings_list.py`)."""
from __future__ import annotations

import json
import threading
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from ..config.language import meeting_language, output_code
from ..model import ActionStatus, MeetingStatus
from ..store import minutes_review
from ..store.meetings import effective_title
from .meetings_list import PERIOD_DAYS, _USER_CLUSTER, list_meetings, period_dates
from .runtime import ServiceRuntime
from .series_api import parse_optional_series_id

if TYPE_CHECKING:
    from ..pipeline.review import Reading

__all__ = ["PERIOD_DAYS", "_USER_CLUSTER", "list_meetings", "period_dates"]


def _meeting_short_names(rt: ServiceRuntime, rows: Iterable[Any], extra_pids: Iterable[int] = ()) -> dict[int, str]:
    from ..pipeline import voices

    people = {int(p["id"]): dict(p) for p in rt.store.people.list_people()}
    roles_at_time: dict[int, str] = {}
    pids: list[int] = []
    for r in rows:
        pid = r.person_id
        if pid is not None:
            pids.append(pid)
            if r.role and pid not in roles_at_time:
                roles_at_time[pid] = r.role
    pids.extend(int(p) for p in extra_pids)
    return voices.meeting_display_names(people, dict.fromkeys(pids), roles_at_time=roles_at_time)


def _serialize_meeting_actions(rt: ServiceRuntime, meeting_id: int, read: Reading | None = None) -> list[dict[str, Any]]:
    from ..pipeline import review, voices
    from ..store.segments import role_of

    raw_actions = rt.store.actions.list_for_meeting(meeting_id)
    if not raw_actions:
        return []
    people, _job, clusters, speakers = read if read is not None else review.reading(rt.store, meeting_id)
    pids: list[int] = []
    roles_at_time: dict[int, str] = {}
    for s in speakers:
        person, _name = voices.speaker_of(s, clusters, people)
        if person is None:
            continue
        spid = int(person["id"])
        pids.append(spid)
        role = role_of(s, person)
        if role and spid not in roles_at_time:
            roles_at_time[spid] = role
    pids.extend(int(pid) for a in raw_actions if (pid := a.get("owner_person_id")) is not None)
    short_names = voices.meeting_display_names(people, dict.fromkeys(pids), roles_at_time=roles_at_time)
    actions: list[dict[str, Any]] = []
    for a in raw_actions:
        row: dict[str, Any] = dict(a)
        pid = a.get("owner_person_id")
        if pid is not None:
            full = str(people.get(int(pid), {}).get("name") or a.get("owner_text") or "")
            row["owner"] = full
            row["owner_display_name"] = short_names.get(int(pid), full)
        else:
            owner_text = str(a.get("owner_text") or "")
            row["owner"] = owner_text
            row["owner_display_name"] = owner_text
        actions.append(row)
    return actions


def _serialize_summaries(rt: ServiceRuntime, meeting_id: int) -> dict[str, Any]:
    from ..llm.minutes_templates import template_from_data_json

    return {
        kind: {
            "id": int(srow["id"]), "kind": kind, "text": rt.store.summaries.display_text(srow),
            "text_llm": srow.get("text_llm") or "", "text_edited": srow.get("text_edited"),
            "provider": srow.get("provider"), "model": srow.get("model"), "created_at": srow.get("created_at"),
            **({"version": minutes_review.version(srow), "pending_review": srow["pending_review"],
                "items": minutes_review.items(rt.store, srow)} if kind == "minutes" else {}),
            "template": template_from_data_json(srow.get("data_json")),
        }
        for kind, srow in rt.store.summaries.current_all(meeting_id).items()
    }


def get_meeting_detail(rt: ServiceRuntime, meeting_id: int) -> dict[str, Any]:
    from ..config.defaults import SPECS
    from ..llm.jobconfig import image_capable
    from ..llm.types import ModelClass
    from ..pipeline import llm_requests, reprocess, review
    from . import copilot_api

    m = rt.store.get_meeting(meeting_id)
    if m is None:
        raise KeyError(f"reunião {meeting_id} não encontrada")
    with rt.store.core.snapshot():
        summaries = _serialize_summaries(rt, meeting_id)
    read = review.reading(rt.store, meeting_id)
    actions = _serialize_meeting_actions(rt, meeting_id, read=read)
    action_proposals = copilot_api.list_action_proposals(rt, meeting_id)
    markers = [dict(mk) for mk in rt.store.list_markers(meeting_id)]
    people = review.participants(rt.store, meeting_id, read=read)
    rev_items = review.review_items(rt.store, meeting_id)
    cost = sum(float(c.get("cost_usd") or 0.0) for c in rt.store.llm_calls.list_for_meeting(meeting_id))
    req_states = {str(sp): {"state": str(st.state), "when": st.when, "error": st.error,
                            "reasons": list(st.reasons), "custom": list(st.custom)}
                  for sp, st in llm_requests.request_states(rt.store, meeting_id).items()}
    pend_lang = reprocess.pending_language(rt.store, meeting_id)
    sid = int(raw_sid) if (raw_sid := m.get("series_id")) is not None else None
    srow = rt.store.series.get(sid) if sid is not None else None
    return {
        "id": meeting_id, "title": effective_title(m) or f"Reunião {meeting_id}",
        "title_user": m.get("title"), "title_llm": m.get("title_llm"),
        "started_at": m.get("started_at"), "ended_at": m.get("ended_at"), "duration_ms": m.get("duration_ms"),
        "platform": m.get("platform"), "status": m.get("status"), "language": meeting_language(rt.store, m),
        "pending_language": output_code(pend_lang[1]) if pend_lang is not None else None,
        "pending_language_job_id": pend_lang[0] if pend_lang is not None else None,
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


def _apply_language_patch(rt: ServiceRuntime, meeting_id: int, language: str) -> bool:
    from ..pipeline.reprocess import request_reprocess

    res = request_reprocess(rt.store, meeting_id, language=language)
    if res.job_id is not None:
        rt.launch_worker(light=False)
    if res.job_id is not None or res.cancelled is not None or "desfeita" in res.message:
        rt.bus.publish("queue.changed", {"meeting_id": meeting_id, "job_id": res.job_id})
        return True
    return False


def update_meeting(rt: ServiceRuntime, meeting_id: int, body: dict[str, Any]) -> dict[str, Any]:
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
    if body.get("language") and _apply_language_patch(rt, meeting_id, str(body["language"])):
        changed = True
    if changed:
        rt.bus.publish("meetings.changed", {"meeting_id": meeting_id})
    return get_meeting_detail(rt, meeting_id)


def delete_meeting(rt: ServiceRuntime, meeting_id: int) -> Any:
    from . import meetings_bulk_api

    return meetings_bulk_api.delete_single_meeting(rt, meeting_id)


def delete_meeting_screen(rt: ServiceRuntime, meeting_id: int) -> Any:
    from . import meetings_bulk_api

    return meetings_bulk_api.delete_single_screen(rt, meeting_id)


def get_transcript(rt: ServiceRuntime, meeting_id: int, params: dict[str, str]) -> dict[str, Any]:
    from ..pipeline import review

    prefer_llm = params.get("mode", "revised") != "original"
    rows = review.transcript_rows(rt.store, meeting_id, prefer_llm=prefer_llm)
    has_revised = any(r.text_llm for r in rows)
    short_names = _meeting_short_names(rt, rows)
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
    short_names = _meeting_short_names(rt, rows)
    lanes_map: dict[tuple[str, int | str], dict[str, Any]] = {}
    for r in rows:
        key: tuple[str, int | str] = ("p", r.person_id) if r.person_id is not None else ("v", r.name)
        if key not in lanes_map:
            display_name = short_names.get(r.person_id, r.name) if r.person_id is not None else r.name
            lanes_map[key] = {"label": r.name, "display_name": display_name, "role": r.role,
                              "person_id": r.person_id, "bars": []}
        elif not lanes_map[key]["role"] and r.role:
            lanes_map[key]["role"] = r.role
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
    if kind == "minutes":
        minutes_review.save(rt.store, meeting_id, body.get("version", ""), body.get("text", ""), body.get("items"))
    else:
        rt.store.summaries.set_text_edited(int(row["id"]), str(body.get("text") or ""))
    rt.enqueue_index(meeting_id, "edit")
    rt.bus.publish("meetings.changed", {"meeting_id": meeting_id})
    return get_meeting_detail(rt, meeting_id)


def preview_generation(rt: ServiceRuntime, meeting_id: int, query: dict[str, str]) -> dict[str, Any]:
    from .generation_preview import preview

    return preview(rt.store, meeting_id, query)


def request_generation(rt: ServiceRuntime, meeting_id: int, body: dict[str, Any]) -> dict[str, Any]:
    from ..pipeline import llm_requests
    from .generation_preview import tasks_for, validate

    species = str(body.get("species") or "minutes")
    m_row = rt.store.get_meeting(meeting_id)
    default_mode = llm_requests.Mode.NOW if (m_row and str(m_row.get("status")) == str(MeetingStatus.REVIEWED)) else llm_requests.Mode.NAMES
    mode = str(body.get("mode") or default_mode)
    raw_inc = body.get("include_screen")
    if raw_inc is not None and not isinstance(raw_inc, bool):
        raise TypeError("include_screen deve ser booleano")
    tasks = tasks_for(species)
    selection = validate(rt.store, meeting_id, body)
    if species == "minutes" and body.get("template") is not None:
        rt.store.meetings.set_minutes_template(meeting_id, str(body.get("template") or ""))
    res = llm_requests.request(rt.store, meeting_id, tasks, mode, origin="workspace",
                               include_screen=raw_inc, screen_selection=selection)
    if res.job_id is not None:
        rt.launch_worker(light=True)
        rt.bus.publish("queue.changed", {"meeting_id": meeting_id, "job_id": res.job_id})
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
    from ..store.action_radar import valid_date

    day = valid_date(due)
    return bool(day and day < datetime.now(UTC).astimezone().date().isoformat())


def _parse_json(raw: Any, fallback: Any) -> Any:
    if not raw:
        return fallback
    try:
        return json.loads(str(raw))
    except ValueError:
        return fallback
