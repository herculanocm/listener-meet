"""Rotas de reuniões do serviço local (F6, D-126): listagem, detalhe, transcrição, linha do tempo, resumos/ata/ações,
marcadores, sugestões, chat da reunião, exportação (.md/.docx) e áudio WAV/waveform."""
from __future__ import annotations

import json
import threading
from datetime import date, datetime, timedelta
from typing import Any

from ..config.language import meeting_language
from ..model import ActionStatus, JobStep, SummaryKind
from ..pipeline import llm_requests, review
from ..pipeline.reprocess import request_reprocess
from ..rag import export as rag_export
from ..store.meetings import effective_title
from .runtime import ServiceRuntime, compute_waveform, pcm_to_wav_bytes

PERIOD_DAYS = {"7d": 7, "30d": 30, "90d": 90}


def period_dates(period: str | None) -> tuple[str | None, str | None]:
    if not period or period == "all":
        return None, None
    days = PERIOD_DAYS.get(period)
    if days is None:
        return None, None
    today = datetime.now().astimezone().date()
    return (today - timedelta(days=days)).isoformat(), today.isoformat()


def list_meetings(rt: ServiceRuntime, params: dict[str, str]) -> dict[str, Any]:
    date_from, date_to = period_dates(params.get("period"))
    person_id = int(params["person_id"]) if params.get("person_id", "").isdigit() else None
    status_filter = params.get("status", "").strip()
    query = params.get("q", "").strip().lower()
    allowed_ids = set(rt.store.people.meetings_of(person_id)) if person_id is not None else None
    items: list[dict[str, Any]] = []
    for row in rt.store.meetings.overview(date_from, date_to):
        mid = int(row["id"])
        if allowed_ids is not None and mid not in allowed_ids:
            continue
        if status_filter and str(row.get("status") or "") != status_filter:
            continue
        title = effective_title(row) or f"Reunião {mid}"
        if query and query not in title.lower():
            continue
        full = rt.store.get_meeting(mid) or {}
        pending = len(review.pending(review.review_items(rt.store, mid)))
        people = review.participants(rt.store, mid)
        pre = rt.store.summaries.current(mid, SummaryKind.PRE_SUMMARY)
        items.append({
            "id": mid,
            "title": title,
            "title_user": full.get("title"),
            "title_llm": full.get("title_llm"),
            "started_at": row.get("started_at"),
            "duration_ms": row.get("duration_ms"),
            "status": row.get("status"),
            "platform": full.get("platform"),
            "language": meeting_language(rt.store, full),
            "cost_usd": float(row.get("cost_usd") or 0.0),
            "pending_voices": pending,
            "participants": people,
            "has_screen": bool(full.get("screen_file")),
            "pre_summary": rt.store.summaries.display_text(pre) if pre else "",
        })
    return {"meetings": items, "total": len(items)}


def get_meeting_detail(rt: ServiceRuntime, meeting_id: int) -> dict[str, Any]:
    m = rt.store.get_meeting(meeting_id)
    if m is None:
        raise KeyError(f"reunião {meeting_id} não encontrada")
    summaries_map = rt.store.summaries.current_all(meeting_id)
    summaries: dict[str, Any] = {}
    for kind, srow in summaries_map.items():
        summaries[kind] = {
            "id": int(srow["id"]),
            "kind": kind,
            "text": rt.store.summaries.display_text(srow),
            "text_llm": srow.get("text_llm") or "",
            "text_edited": srow.get("text_edited"),
            "provider": srow.get("provider"),
            "model": srow.get("model"),
            "created_at": srow.get("created_at"),
        }
    actions = [dict(a) for a in rt.store.actions.list_for_meeting(meeting_id)]
    markers = [dict(mk) for mk in rt.store.list_markers(meeting_id)]
    people = review.participants(rt.store, meeting_id)
    rev_items = review.review_items(rt.store, meeting_id)
    cost = sum(float(c.get("cost_usd") or 0.0) for c in rt.store.llm_calls.list_for_meeting(meeting_id))
    req_states = {str(sp): {"state": str(st.state), "when": st.when, "error": st.error, "reasons": list(st.reasons)}
                  for sp, st in llm_requests.request_states(rt.store, meeting_id).items()}
    return {
        "id": meeting_id,
        "title": effective_title(m) or f"Reunião {meeting_id}",
        "title_user": m.get("title"),
        "title_llm": m.get("title_llm"),
        "started_at": m.get("started_at"),
        "ended_at": m.get("ended_at"),
        "duration_ms": m.get("duration_ms"),
        "platform": m.get("platform"),
        "status": m.get("status"),
        "language": meeting_language(rt.store, m),
        "is_in_room": bool(m.get("is_in_room")),
        "goal": m.get("goal"),
        "glossary": m.get("glossary"),
        "has_screen": bool(m.get("screen_file")),
        "participants": people,
        "pending_voices": len(review.pending(rev_items)),
        "total_voices": len(rev_items),
        "cost_usd": round(cost, 6),
        "summaries": summaries,
        "actions": actions,
        "markers": markers,
        "request_states": req_states,
    }


def update_meeting(rt: ServiceRuntime, meeting_id: int, body: dict[str, Any]) -> dict[str, Any]:
    if rt.store.get_meeting(meeting_id) is None:
        raise KeyError(f"reunião {meeting_id} não encontrada")
    if "title" in body:
        rt.store.update_title(meeting_id, str(body["title"]).strip())
        rt.enqueue_index(meeting_id, "edit")
    if "goal" in body:
        rt.store.meetings.set_goal(meeting_id, str(body["goal"]))
    if body.get("language") and rt.store.meetings.change_language(meeting_id, str(body["language"])):
        request_reprocess(rt.store, meeting_id)
        rt.launch_worker(light=False)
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
    prefer_llm = params.get("mode", "revised") != "original"
    rows = review.transcript_rows(rt.store, meeting_id, prefer_llm=prefer_llm)
    has_revised = any(r.text_llm for r in rows)
    return {
        "meeting_id": meeting_id,
        "has_revised": has_revised,
        "rows": [{
            "segment_id": r.segment_id,
            "channel": r.channel,
            "t_start_ms": r.t_start_ms,
            "t_end_ms": r.t_end_ms,
            "stamp": r.stamp,
            "name": r.name,
            "role": r.role,
            "person_id": r.person_id,
            "text": r.shown_text,
            "text_original": r.text,
            "text_llm": r.text_llm,
            "play_from_ms": r.play_from_ms,
        } for r in rows],
    }


def get_timeline(rt: ServiceRuntime, meeting_id: int) -> dict[str, Any]:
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
    return get_meeting_detail(rt, meeting_id)


def request_generation(rt: ServiceRuntime, meeting_id: int, body: dict[str, Any]) -> dict[str, Any]:
    species = str(body.get("species") or "minutes")
    mode = str(body.get("mode") or llm_requests.Mode.NAMES)
    tasks = (JobStep.MINUTES,) if species == "minutes" else (JobStep.EXECUTIVE, JobStep.PRE_SUMMARY)
    res = llm_requests.request(rt.store, meeting_id, tasks, mode, origin="workspace")
    if res.job_id is not None:
        rt.launch_worker(light=True)
    return {"request_id": res.request_id, "job_id": res.job_id, "waiting": res.waiting,
            "outcome": str(res.outcome), "refused": res.refused}


def add_meeting_marker(rt: ServiceRuntime, meeting_id: int, body: dict[str, Any]) -> dict[str, Any]:
    t_ms = int(body.get("t_ms") or 0)
    note = str(body.get("note") or "").strip()
    mid = rt.store.add_marker(meeting_id, t_ms, note)
    return {"id": mid, "meeting_id": meeting_id, "t_ms": t_ms, "note": note}


def get_suggestions(rt: ServiceRuntime, meeting_id: int) -> dict[str, Any]:
    rows = rt.store.suggestions.list_for_meeting(meeting_id)
    out: list[dict[str, Any]] = []
    for s in rows:
        opts = rt.store.suggestions.options_for(int(s["id"]))
        out.append({
            **dict(s),
            "options": [{**dict(o), "facts": _parse_json(o.get("facts_json"), [])} for o in opts],
        })
    return {"meeting_id": meeting_id, "suggestions": out}


def get_meeting_chat(rt: ServiceRuntime, meeting_id: int) -> dict[str, Any]:
    msgs = rt.store.chat.list_for_meeting(meeting_id)
    return {
        "meeting_id": meeting_id,
        "messages": [{
            "id": int(c["id"]),
            "role": c["role"],
            "text": c["text"],
            "provider": c.get("provider"),
            "model": c.get("model"),
            "citations": _parse_json(c.get("citations_json"), []),
            "cost_usd": c.get("cost_usd"),
            "created_at": c.get("created_at"),
        } for c in msgs],
    }


def post_meeting_chat(rt: ServiceRuntime, meeting_id: int, body: dict[str, Any]) -> dict[str, Any]:
    from ..llm import chat_task

    question = str(body.get("question") or "").strip()
    if not question:
        raise ValueError("escreva uma pergunta")
    stop = threading.Event()
    res = chat_task.run_chat(rt.store, meeting_id, question, emit=lambda _c: None, cancelled=stop.is_set)
    return {
        "ok": res.error is None,
        "error": res.error,
        "text": res.text,
        "citations": [{"t_ms": c.t_ms, "segment_id": c.segment_id} for c in res.citations],
        "cost_usd": res.cost_usd,
        "messages": get_meeting_chat(rt, meeting_id)["messages"],
    }


def export_meeting(rt: ServiceRuntime, meeting_id: int, body: dict[str, Any]) -> dict[str, Any]:
    fmt = str(body.get("format") or "md").lower()
    data = rag_export.gather(rt.store, meeting_id)
    if data is None:
        raise KeyError(f"reunião {meeting_id} não encontrada")
    if fmt == "md":
        return {"filename": rag_export.default_filename(data, ".md"), "mime": "text/markdown; charset=utf-8",
                "content": rag_export.meeting_markdown(data)}
    if fmt == "minutes_md":
        return {"filename": rag_export.default_filename(data, ".md"), "mime": "text/markdown; charset=utf-8",
                "content": data.minutes_md}
    if fmt == "transcript_txt":
        lines = [f"[{r.t_ms // 60000:02d}:{(r.t_ms // 1000) % 60:02d}] {r.speaker}: {r.text}" for r in data.transcript]
        return {"filename": rag_export.default_filename(data, ".txt"), "mime": "text/plain; charset=utf-8",
                "content": "\n".join(lines)}
    raise ValueError(f"formato de exportação não suportado: {fmt}")


def get_audio_wav(rt: ServiceRuntime, meeting_id: int, params: dict[str, str]) -> bytes:
    t0 = int(params["t0_ms"]) if params.get("t0_ms", "").isdigit() else 0
    t1 = int(params["t1_ms"]) if params.get("t1_ms", "").isdigit() else None
    samples, sr = rt.mix_meeting_audio(meeting_id, t0, t1)
    return pcm_to_wav_bytes(samples, sr)


def get_waveform(rt: ServiceRuntime, meeting_id: int, params: dict[str, str]) -> dict[str, Any]:
    bars = max(32, min(400, int(params.get("bars", "160")))) if params.get("bars", "160").isdigit() else 160
    samples, sr = rt.mix_meeting_audio(meeting_id)
    duration_ms = round(len(samples) * 1000 / sr) if sr else 0
    return {"meeting_id": meeting_id, "duration_ms": duration_ms, "peaks": compute_waveform(samples, bars)}


def update_action(rt: ServiceRuntime, action_id: int, body: dict[str, Any]) -> dict[str, Any]:
    row = rt.store.actions.get(action_id)
    if row is None:
        raise KeyError(f"ação {action_id} não encontrada")
    if "status" in body:
        rt.store.actions.set_status(action_id, ActionStatus(str(body["status"])))
    if "text" in body:
        rt.store.actions.set_text(action_id, str(body["text"]).strip())
    rt.enqueue_index(int(row["meeting_id"]), "edit")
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
