"""Recursos de copiloto contínuo no serviço local (Lote W1.5, F6.1/F6.2): briefing pré-reunião (U-192),
reconciliação de ações abertas (U-193), aprendizado da ata e promoção ao glossário (U-195, CP3)."""
from __future__ import annotations

import sqlite3
from http import HTTPStatus
from typing import TYPE_CHECKING, Any

from ..log import get_logger
from ..model import ActionStatus, SummaryKind
from ..store import minutes_checks, series_changes
from .lifecycle import JsonReply

if TYPE_CHECKING:
    from .runtime import ServiceRuntime

log = get_logger("service.copilot")

MEMO_MAX = 600


def _resolve_person_ids(rt: ServiceRuntime, participants: str, raw_ids: Any) -> list[int]:
    from ..llm.glossary_task import match_people_locally, split_names

    resolved: list[int] = []
    seen: set[int] = set()
    names = split_names(participants)
    if names:
        people: list[dict[str, Any]] = [dict(p) for p in rt.store.people.list_people()]
        matched, _ = match_people_locally(names, people)
        for _raw, pid in matched:
            if pid not in seen:
                seen.add(pid)
                resolved.append(pid)
    if isinstance(raw_ids, list):
        for raw in raw_ids:
            if isinstance(raw, int) and not isinstance(raw, bool) and raw > 0 and raw not in seen:
                seen.add(raw)
                resolved.append(raw)
    return resolved


def _serialize_briefing_action(item: Any) -> dict[str, Any]:
    return {
        "action_id": int(item.action_id),
        "text": str(item.text),
        "owner": str(item.owner),
        "due": item.due,
        "overdue": bool(item.overdue),
        "meeting_title": str(item.meeting_title),
    }


def _serialize_briefing_point(item: Any) -> dict[str, Any]:
    return {"text": str(item.text), "meeting_title": str(item.meeting_title)}


def get_project_memory(rt: ServiceRuntime, body: dict[str, Any]) -> dict[str, Any]:
    from ..llm.project_memory import project_memory

    sid = body.get("series_id")
    if type(sid) is not int or not 0 < sid < 2**63:
        raise ValueError("Informe uma série válida.")
    return project_memory(rt.store, sid)


def get_preflight_briefing(rt: ServiceRuntime, body: dict[str, Any]) -> dict[str, Any]:
    """Briefing pré-reunião puramente local (U-192 + F6.11), nunca lê `email` ou `notes` (D-057)."""
    from ..llm.briefing import build_briefing
    from .series_api import parse_optional_series_id

    participants = str(body.get("participants") or "").strip()
    raw_ids = body.get("person_ids") or []
    series_id = parse_optional_series_id(body.get("series_id"))
    try:
        resolved_ids = _resolve_person_ids(rt, participants, raw_ids)
        briefing = build_briefing(rt.store, resolved_ids, series_id=series_id) if (resolved_ids or series_id is not None) else None
    except sqlite3.Error as e:
        log.debug("serviço: briefing pré-reunião indisponível (%s)", type(e).__name__)
        return {"resolved_person_ids": [], "briefing": None}
    if briefing is None:
        return {"resolved_person_ids": resolved_ids, "briefing": None}
    return {
        "resolved_person_ids": resolved_ids,
        "briefing": {
            "person_ids": list(briefing.person_ids),
            "overdue_actions": [_serialize_briefing_action(a) for a in briefing.overdue_actions],
            "open_actions": [_serialize_briefing_action(a) for a in briefing.open_actions],
            "open_points": [_serialize_briefing_point(p) for p in briefing.open_points],
            "decisions": [_serialize_briefing_point(d) for d in briefing.decisions],
            "recent_meetings": list(briefing.recent_meetings),
            "edited_minutes": [_serialize_briefing_point(p) for p in briefing.edited_minutes],
            "suggested_goal": str(briefing.suggested_goal),
            "confirmed_changes": list(briefing.confirmed_changes),
        },
    }


def _require_meeting(rt: ServiceRuntime, meeting_id: int) -> None:
    if rt.store.get_meeting(meeting_id) is None:
        raise KeyError(f"reunião {meeting_id} não encontrada")


def meeting_changes(rt: ServiceRuntime, mid: int) -> dict[str, Any]:
    _require_meeting(rt, mid)
    return {"changes": series_changes.list_changes(rt.store, mid)}


def review_change(rt: ServiceRuntime, mid: int, body: dict[str, Any]) -> dict[str, Any] | JsonReply:
    _require_meeting(rt, mid)
    rid, version, state = body.get("id"), body.get("version"), body.get("state")
    if type(rid) is not int or rid <= 0 or not isinstance(version, str) or not version or not isinstance(state, str):
        raise ValueError("Informe a proposta, a versão e a resposta.")
    try:
        series_changes.review_change(rt.store, mid, rid, version, state)
    except series_changes.ReviewConflictError as e:
        return JsonReply(HTTPStatus.CONFLICT, {"error": str(e)})
    rt.bus.publish("meetings.changed", {"meeting_id": mid})
    return {"ok": True}


def get_minutes_checks(rt: ServiceRuntime, mid: int) -> dict[str, Any]:
    _require_meeting(rt, mid)
    return minutes_checks.inspect_minutes(rt.store, mid)


def confirm_minutes_check(rt: ServiceRuntime, mid: int, body: dict[str, Any]) -> dict[str, Any] | JsonReply:
    _require_meeting(rt, mid)
    token = body.get("token")
    if not isinstance(token, str) or not token:
        raise ValueError("Informe o alerta a confirmar.")
    try:
        minutes_checks.confirm(rt.store, mid, token)
    except minutes_checks.CheckConflictError as e:
        return JsonReply(HTTPStatus.CONFLICT, {"error": str(e)})
    rt.bus.publish("meetings.changed", {"meeting_id": mid})
    return {"ok": True}


def list_action_proposals(rt: ServiceRuntime, meeting_id: int) -> list[dict[str, Any]]:
    from ..pipeline.action_reconcile import pending_proposals

    _require_meeting(rt, meeting_id)
    with rt.store.core.snapshot():
        proposals = pending_proposals(rt.store, meeting_id)
        if not proposals:
            return []
        row = rt.store.summaries.current(meeting_id, SummaryKind.MINUTES)
        if not row:
            return []
        job = rt.store.segments.current_job_id(meeting_id)
        speech = minutes_checks.sources(rt.store, row, job, proposals)
        for prop in proposals:
            prop["segments"] = [{"segment_id": i, "t_start_ms": speech[i]["t_ms"]}
                                for i in minutes_checks.segment_ids(prop) if i in speech]
        return proposals


def accept_action_proposal(rt: ServiceRuntime, meeting_id: int, action_id: int, body: dict[str, Any]) -> dict[str, Any]:
    """Confirma reconciliação de uma ação anterior após clique explícito do usuário (CP3)."""
    from ..pipeline.action_reconcile import RESOLVED_STATUSES, pending_proposals

    _require_meeting(rt, meeting_id)
    with rt.store.transaction():
        if "radar_version" in body:
            from ..store.action_radar import check_proposal

            check_proposal(rt.store, meeting_id, action_id, body["radar_version"], body.get("status", ""))
        proposals = pending_proposals(rt.store, meeting_id)
        proposal = next((p for p in proposals if int(p["action_id"]) == action_id), None)
        if proposal is None:
            raise KeyError(f"proposta para ação {action_id} não encontrada")
        raw_status = str(body.get("status") or proposal.get("status") or ActionStatus.DONE).strip()
        if raw_status not in RESOLVED_STATUSES:
            raise ValueError("estado inválido para reconciliação")
        action = rt.store.actions.get(action_id)
        written = rt.store.actions.set_status(action_id, ActionStatus(raw_status))
        if written:
            summary = rt.store.summaries.current(meeting_id, SummaryKind.MINUTES)
            if not summary:
                raise ValueError("Ata indisponível.")
            rt.store.add_revision("summary", summary["id"], "proposal_accepted", None, action_id, "usuario")
    if written and action is not None:
        origin_mid = int(action["meeting_id"])
        rt.enqueue_index(origin_mid, "edit")
        rt.bus.publish("meetings.changed", {"meeting_id": origin_mid, "reconciled_from": meeting_id})
        if origin_mid != meeting_id:
            rt.bus.publish("meetings.changed", {"meeting_id": meeting_id})
    log.info("serviço: proposta de ação %d aceita na reunião %d", action_id, meeting_id)
    return {
        "ok": True,
        "written": written,
        "action_id": action_id,
        "status": raw_status,
        "action_proposals": list_action_proposals(rt, meeting_id),
    }


def ignore_action_proposal(rt: ServiceRuntime, meeting_id: int, action_id: int) -> dict[str, Any]:
    """Marca proposta de reconciliação como ignorada sem tocar em `action_items` (CP3)."""
    from ..pipeline.action_reconcile import ignore_proposal

    _require_meeting(rt, meeting_id)
    ignored = ignore_proposal(rt.store, meeting_id, action_id)
    if ignored:
        rt.bus.publish("meetings.changed", {"meeting_id": meeting_id})
        log.info("serviço: proposta de ação %d ignorada na reunião %d", action_id, meeting_id)
    return {"ok": True, "ignored": ignored, "action_id": action_id, "action_proposals": list_action_proposals(rt, meeting_id)}


def get_learning_state(rt: ServiceRuntime) -> dict[str, Any]:
    """Retorna estado do memorando de estilo da ata, termos corrigidos sugeridos e glossário vigente (U-195)."""
    from ..config.defaults import SPECS
    from ..llm.feedback_learn import MINUTES_MEMO_MIN_EDITS, count_edits_since, extract_corrected_terms

    minutes_at = str(rt.store.get(SPECS["minutes.memo_at"]))
    pending_edits = count_edits_since(rt.store, minutes_at)
    return {
        "minutes": {
            "key": "minutes.memo",
            "memo": str(rt.store.get(SPECS["minutes.memo"])),
            "updated_at": minutes_at,
            "count": int(rt.store.get(SPECS["minutes.memo_edits"])),
            "pending_edits": pending_edits,
            "min_edits": MINUTES_MEMO_MIN_EDITS,
            "learn": bool(rt.store.get(SPECS["minutes.learn"])),
            "max_chars": MEMO_MAX,
        },
        "corrected_terms": [
            {"term": s.term, "replaced": s.replaced, "count": s.count}
            for s in extract_corrected_terms(rt.store)
        ],
        "glossary": str(rt.store.get(SPECS["pipeline.glossary"])),
    }


def update_learning_memo(rt: ServiceRuntime, kind: str, body: dict[str, Any]) -> dict[str, Any]:
    """Atualiza texto e/ou toggle `learn` de `minutes.memo`."""
    if kind != "minutes":
        raise KeyError("memorando desconhecido")
    changed: list[str] = []
    if "memo" in body:
        text = str(body["memo"] or "").strip()
        if len(text) > MEMO_MAX:
            raise ValueError(f"o memorando tem {len(text)} caracteres; o limite é {MEMO_MAX}.")
        rt.store.set_setting(f"{kind}.memo", text)
        changed.append(f"{kind}.memo")
        log.info("serviço: memorando %s editado (%d caracteres)", kind, len(text))
    if "learn" in body:
        val = bool(body["learn"])
        rt.store.set_setting(f"{kind}.learn", "True" if val else "False")
        changed.append(f"{kind}.learn")
        log.info("serviço: %s.learn = %s", kind, val)
    if changed:
        rt.bus.publish("settings.changed", {"keys": changed})
    return get_learning_state(rt)


def promote_term(rt: ServiceRuntime, body: dict[str, Any]) -> dict[str, Any]:
    """Promove explicitamente um termo sugerido para `pipeline.glossary` após clique do usuário (CP3)."""
    from ..llm.feedback_learn import promote_glossary_term

    term = str(body.get("term") or "").strip()
    if not term:
        raise ValueError("informe o termo para adicionar ao glossário")
    promoted = promote_glossary_term(rt.store, term)
    if promoted:
        rt.bus.publish("settings.changed", {"keys": ["pipeline.glossary"]})
    return {"promoted": promoted, "term": term.strip(",;"), **get_learning_state(rt)}


def request_preflight_glossary(rt: ServiceRuntime, body: dict[str, Any]) -> dict[str, Any]:
    """Sugere termos de glossário e participantes resolvidos para o Pré-voo (Lote W2.2, F6 + F6.11)."""
    from ..llm.glossary_task import merge_glossary, request_glossary
    from .series_api import parse_optional_series_id

    title = str(body.get("title") or "").strip() or None
    participants = str(body.get("participants") or "").strip() or None
    language = str(body.get("language") or "").strip() or None
    current = str(body.get("glossary") or "")
    series_id = parse_optional_series_id(body.get("series_id"))
    if not title and not participants and series_id is None:
        return {
            "terms": [],
            "merged_glossary": current.strip(),
            "people": [],
            "expected_people_ids": [],
            "call_id": None,
            "error": None,
            "cost_usd": None,
        }
    res = request_glossary(rt.store, title, participants, language=language, series_id=series_id)
    merged = merge_glossary(res.terms, current) if res.terms else current.strip()
    expected_ids = sorted({int(pid) for _name, pid in res.people})
    return {
        "terms": list(res.terms),
        "merged_glossary": merged,
        "people": [{"name": name, "person_id": int(pid)} for name, pid in res.people],
        "expected_people_ids": expected_ids,
        "call_id": res.call_id,
        "error": res.error,
        "cost_usd": res.cost_usd,
    }
