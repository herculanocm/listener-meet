"""Rotas de Busca Híbrida, Ações Abertas, Perguntar à Base, Fila de Processamento e Custos (F6, D-126)."""
from __future__ import annotations

import json
import threading
from typing import TYPE_CHECKING, Any

from ..config.defaults import SPECS
from ..model import JOB_KIND_LABELS, JOB_STEP_LABELS, JobKind, JobStatus
from ..store.meetings import effective_title

if TYPE_CHECKING:
    from .runtime import ServiceRuntime

INDEX_KINDS = (str(JobKind.INDEX),)


def search_meetings(rt: ServiceRuntime, params: dict[str, str]) -> dict[str, Any]:
    from ..rag import index as rag_index
    from ..rag import search as rag_search
    from ..store.rag import SearchFilters
    from .meetings_api import period_dates

    query = params.get("q", "").strip()
    if not query:
        return {"query": "", "hybrid": False, "reason": "", "groups": [], "total_hits": 0}
    person_id = int(params["person_id"]) if params.get("person_id", "").isdigit() else None
    series_id = int(params["series_id"]) if params.get("series_id", "").isdigit() else None
    date_from, date_to = period_dates(params.get("period"))
    filters = SearchFilters(person_ids=(person_id,) if person_id is not None else (),
                            date_from=date_from, date_to=date_to, series_id=series_id)
    status = rag_index.embedder_status(rt.store)
    qvec = rag_search.embed_query(rt.store, query, status=status) if (params.get("semantic", "1") != "0" and status.ready) else None
    cache = rag_search.signature_cache(rt.store, status.model_key) if status.model_key else None
    res = rag_search.search(rt.store, query, filters=filters, query_vector=qvec,
                            cache=cache, status=status, per_meeting=rag_search.HISTORY_PER_MEETING)
    groups = [{
        "meeting_id": grp.meeting_id,
        "meeting_title": grp.title or f"Reunião {grp.meeting_id}",
        "meeting_date": grp.date,
        "hits": [{
            "chunk_id": h.chunk_id,
            "kind": h.kind,
            "kind_label": h.kind_label,
            "t_start_ms": h.t_start_ms,
            "t_end_ms": h.t_end_ms,
            "speakers": h.speakers,
            "text": h.text,
            "snippet_html": h.snippet_html,
            "score": round(float(h.score), 4),
        } for h in grp.hits],
    } for grp in rag_search.group_by_meeting(res.hits)]
    return {
        "query": query,
        "hybrid": res.hybrid,
        "label": res.label,
        "reason": res.reason,
        "total_hits": len(res.hits),
        "groups": groups,
        "coverage": _index_coverage(rt),
    }


def _index_coverage(rt: ServiceRuntime) -> dict[str, Any]:
    from ..rag import index as rag_index

    st = rag_index.embedder_status(rt.store)
    cov = rt.store.rag.coverage(st.model_key)
    total_meetings = len(rt.store.list_meetings())
    return {
        "indexed_meetings": int(cov.get("meetings", 0)),
        "total_meetings": total_meetings,
        "chunks": int(cov.get("chunks", 0)),
        "vectors": int(cov.get("vectors", 0)),
        "model_key": st.model_key,
        "ready": st.ready,
    }


def action_radar(rt: ServiceRuntime, params: dict[str, str]) -> dict[str, Any]:
    from ..store.action_radar import radar
    from .meetings_list import PERIOD_DAYS, period_dates

    def identifier(name: str) -> int | None:
        raw = params.get(name)
        if raw is None:
            return None
        if not raw.isdecimal() or not 0 < int(raw) < 2**63:
            raise ValueError("Filtro do radar inválido.")
        return int(raw)

    if params.get("period", "all") not in (*PERIOD_DAYS, "all"):
        raise ValueError("Período inválido.")
    start, end = period_dates(params.get("period"))
    return radar(rt.store, series_id=identifier("series_id"), person_id=identifier("person_id"), date_from=start, date_to=end)


def update_radar(rt: ServiceRuntime, aid: int, body: dict[str, Any]) -> dict[str, Any]:
    from ..store.action_radar import update

    version = body.get("radar_version")
    if not isinstance(version, str) or not version:
        raise ValueError("Informe a versão da ação.")
    if set(body) == {"radar_version", "awaiting"} and type(body["awaiting"]) is bool:
        mid = update(rt.store, aid, version, body["awaiting"])
    elif set(body) == {"radar_version", "status"} and body["status"] == "feita":
        mid = update(rt.store, aid, version, None)
        rt.enqueue_index(mid, "edit")
    else:
        raise ValueError("Escolha aguardar uma entrega ou concluir a ação.")
    rt.bus.publish("meetings.changed", {"meeting_id": mid})
    return {"id": aid, "ok": True}


def list_open_actions(rt: ServiceRuntime, params: dict[str, str]) -> dict[str, Any]:
    from .meetings_api import is_overdue, period_dates

    if params.get("radar_count") == "1":
        from ..store.action_radar import overdue_count as radar_overdue

        return {"overdue_count": radar_overdue(rt.store)}

    person_id = int(params["person_id"]) if params.get("person_id", "").isdigit() else None
    series_id = int(params["series_id"]) if params.get("series_id", "").isdigit() else None
    date_from, date_to = period_dates(params.get("period"))
    rows = rt.store.actions.list_open(person_id=person_id, date_from=date_from, date_to=date_to, series_id=series_id)
    items: list[dict[str, Any]] = []
    overdue_count = 0
    for r in rows:
        overdue = is_overdue(r.get("due"))
        if overdue:
            overdue_count += 1
        title = str(r.get("meeting_title") or r.get("meeting_title_llm") or f"Reunião {r['meeting_id']}")
        items.append({
            "id": int(r["id"]),
            "meeting_id": int(r["meeting_id"]),
            "meeting_title": title,
            "started_at": r.get("started_at"),
            "text": str(r.get("text") or ""),
            "owner_person_id": r.get("owner_person_id"),
            "owner": str(r.get("owner_name") or r.get("owner_text") or "Sem dono"),
            "due": r.get("due"),
            "overdue": overdue,
            "t_ms": r.get("t_ms"),
            "status": str(r.get("status") or "aberta"),
            "series_id": r.get("series_id"),
            "series_name": r.get("series_name"),
        })
    return {"actions": items, "total": len(items), "overdue_count": overdue_count}


# ---------------------------------------------------------------- perguntar à base (F5.10)
def list_ask_threads(rt: ServiceRuntime) -> dict[str, Any]:
    threads = [dict(t) for t in rt.store.chat.list_threads(limit=100)]
    return {"threads": threads}


def create_ask_thread(rt: ServiceRuntime, body: dict[str, Any]) -> dict[str, Any]:
    title = str(body.get("title") or "Nova conversa").strip()[:120]
    tid = rt.store.chat.create_thread(title)
    return {"id": tid, "thread": dict(rt.store.chat.get_thread(tid) or {})}


def get_ask_thread(rt: ServiceRuntime, thread_id: int) -> dict[str, Any]:
    thread = rt.store.chat.get_thread(thread_id)
    if thread is None:
        raise KeyError(f"conversa {thread_id} não encontrada")
    msgs = rt.store.chat.list_for_thread(thread_id)
    return {
        "thread": dict(thread),
        "messages": [_serialize_ask_msg(dict(m)) for m in msgs],
    }


def _parse_int_tuple(raw: Any, field: str) -> tuple[int, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise TypeError(f"{field} inválido")
    out: list[int] = []
    for item in raw:
        if isinstance(item, bool):
            raise TypeError(f"{field} inválido")
        val = int(item)
        if val <= 0:
            raise ValueError(f"{field} inválido")
        out.append(val)
    return tuple(out)


def _ask_filters(body: dict[str, Any]) -> Any:
    from ..store.rag import SearchFilters
    from .meetings_api import period_dates
    from .series_api import parse_optional_series_id

    person_id = parse_optional_series_id(body.get("person_id"))
    person_ids = _parse_int_tuple(body.get("person_ids"), "person_ids") or ((person_id,) if person_id is not None else ())
    meeting_ids = _parse_int_tuple(body.get("meeting_ids"), "meeting_ids")
    series_id = parse_optional_series_id(body.get("series_id"))
    date_from, date_to = period_dates(body.get("period"))
    if body.get("date_from"):
        date_from = str(body["date_from"])
    if body.get("date_to"):
        date_to = str(body["date_to"])
    return SearchFilters(person_ids=person_ids, date_from=date_from, date_to=date_to,
                         meeting_ids=meeting_ids, series_id=series_id,
                         exclude_meeting_ids=_parse_int_tuple(body.get("exclude_meeting_ids"), "exclude_meeting_ids"))


def post_ask_message(rt: ServiceRuntime, thread_id: int, body: dict[str, Any]) -> dict[str, Any]:
    from ..rag import agent as rag_agent

    question = str(body.get("question") or "").strip()
    if not question:
        raise ValueError("escreva uma pergunta")
    filters = _ask_filters(body)
    stop = threading.Event()
    ans = rag_agent.run_agent(rt.store, thread_id, question, filters=filters, emit=lambda _c: None,
                              cancelled=stop.is_set, memory_rss=rt.platform.memory_rss)
    return {
        "ok": ans.error is None,
        "error": ans.error,
        "text": ans.text,
        "cost_usd": ans.cost_usd,
        "thread": get_ask_thread(rt, thread_id),
    }


def rate_ask_message(rt: ServiceRuntime, message_id: int, body: dict[str, Any]) -> dict[str, Any]:
    raw = body.get("rating")
    rating = None if raw is None else int(raw)
    ok = rt.store.chat.set_rating(message_id, rating)
    return {"updated": ok, "message_id": message_id, "rating": rating}


def replay_ask_query(rt: ServiceRuntime, body: dict[str, Any]) -> dict[str, Any]:
    """U-097: reexecuta uma consulta SQL somente leitura do trace na sandbox para mostrar 'Ver dados' inline."""
    from ..rag import semantic as rag_semantic

    sql = str(body.get("sql") or "").strip()
    params = body.get("params") or []
    if not sql:
        raise ValueError("consulta vazia")
    filters = _ask_filters(body)
    with rag_semantic.open_sandbox(rt.store, filters=filters if filters.active else None,
                                   memory_rss=rt.platform.memory_rss) as box:
        res = box.run(sql, params, max_rows=200, timeout_s=3.0)
    return {"columns": list(res.columns), "rows": [list(r) for r in res.rows],
            "truncated": res.total > len(res.rows), "error": res.message if res.error else None}


def _serialize_ask_msg(m: dict[str, Any]) -> dict[str, Any]:
    def _j(raw: Any, default: Any) -> Any:
        if not raw:
            return default
        try:
            return json.loads(str(raw))
        except ValueError:
            return default

    return {
        "id": int(m["id"]),
        "role": m["role"],
        "text": m["text"],
        "provider": m.get("provider"),
        "model": m.get("model"),
        "citations": _j(m.get("citations_json"), []),
        "trace": _j(m.get("trace_json"), None),
        "cost_usd": m.get("cost_usd"),
        "rating": m.get("rating"),
        "created_at": m.get("created_at"),
    }


# ---------------------------------------------------------------- fila & custos
def get_queue(rt: ServiceRuntime) -> dict[str, Any]:
    jobs = rt.store.jobs.list_jobs(limit=60, exclude_kinds=INDEX_KINDS)
    titles = rt.store.meetings.titles_for(int(j["meeting_id"]) for j in jobs)
    paused = bool(rt.store.get(SPECS["pipeline.paused_manual"]))
    active_index = rt.store.jobs.active(kinds=INDEX_KINDS)
    items: list[dict[str, Any]] = []
    for j in jobs:
        mid = int(j["meeting_id"])
        meta = titles.get(mid, {})
        kind = str(j.get("kind") or "")
        step = str(j.get("step") or "")
        items.append({
            "id": int(j["id"]),
            "meeting_id": mid,
            "meeting_title": effective_title(meta) or f"Reunião {mid}",
            "kind": kind,
            "kind_label": JOB_KIND_LABELS.get(kind, kind),
            "status": str(j.get("status") or ""),
            "step": step,
            "step_label": JOB_STEP_LABELS.get(step, step),
            "progress": round(float(j.get("progress") or 0.0), 3),
            "cancel_requested": bool(j.get("cancel_requested")),
            "error": j.get("error"),
            "attempts": int(j.get("attempts") or 0),
            "created_at": j.get("created_at"),
            "started_at": j.get("started_at"),
            "finished_at": j.get("finished_at"),
        })
    active_count = sum(1 for i in items if i["status"] in (JobStatus.PENDING, JobStatus.RUNNING, JobStatus.PAUSED))
    return {
        "paused_manual": paused,
        "active_count": active_count,
        "index_active_count": len(active_index),
        "jobs": items,
    }


def pause_queue(rt: ServiceRuntime, paused: bool) -> dict[str, Any]:
    rt.store.set_setting("pipeline.paused_manual", "1" if paused else "0")
    if not paused:
        rt.launch_worker(light=False, force=True)
        rt.launch_worker(light=True, force=True)
    snap = get_queue(rt)
    rt.bus.publish("queue.changed", {"paused_manual": paused, "active_count": snap["active_count"]})
    return snap


def kick_queue(rt: ServiceRuntime) -> dict[str, Any]:
    from . import queue_ops

    queue_ops.enqueue_leftovers(rt)
    launched = queue_ops.kick_workers(rt, force=True)
    snap = get_queue(rt)
    rt.bus.publish("queue.changed", {"active_count": snap["active_count"]})
    return {"launched": launched, **snap}


def cancel_job(rt: ServiceRuntime, job_id: int) -> dict[str, Any]:
    job = rt.store.jobs.get(job_id)
    rt.store.jobs.request_cancel(job_id)
    snap = get_queue(rt)
    rt.bus.publish("queue.changed", {"active_count": snap["active_count"], "job_id": job_id})
    if job is not None:
        rt.bus.publish("meetings.changed", {"meeting_id": int(job["meeting_id"]), "job_id": job_id})
    return snap


def retry_job(rt: ServiceRuntime, job_id: int) -> dict[str, Any]:
    job = rt.store.jobs.get(job_id)
    if job is None:
        raise KeyError(f"job {job_id} não encontrado")
    rt.store.jobs.retry(job_id, reset_config=True)
    rt.launch_worker(light=str(job.get("kind")) in (JobKind.LLM, JobKind.INDEX))
    snap = get_queue(rt)
    rt.bus.publish("queue.changed", {"active_count": snap["active_count"], "job_id": job_id})
    rt.bus.publish("meetings.changed", {"meeting_id": int(job["meeting_id"]), "job_id": job_id})
    return snap


def reprocess_meeting(rt: ServiceRuntime, meeting_id: int) -> dict[str, Any]:
    from ..pipeline.reprocess import request_reprocess

    res = request_reprocess(rt.store, meeting_id)
    if res.job_id is not None:
        rt.launch_worker(light=False)
    return {"job_id": res.job_id, "message": res.message, "queue": get_queue(rt)}


def get_costs(rt: ServiceRuntime) -> dict[str, Any]:
    by_month = [dict(r) for r in rt.store._q(
        "SELECT substr(created_at, 1, 7) AS month, COUNT(*) AS calls, "
        "SUM(COALESCE(cost_usd, 0)) AS cost_usd, SUM(input_tokens) AS input_tokens, SUM(output_tokens) AS output_tokens "
        "FROM llm_calls GROUP BY substr(created_at, 1, 7) ORDER BY month DESC LIMIT 12"
    )]
    by_provider = [dict(r) for r in rt.store._q(
        "SELECT provider, COUNT(*) AS calls, SUM(COALESCE(cost_usd, 0)) AS cost_usd, "
        "ROUND(AVG(latency_ms)) AS avg_latency_ms FROM llm_calls GROUP BY provider ORDER BY cost_usd DESC"
    )]
    total_usd = sum(float(r.get("cost_usd") or 0.0) for r in by_provider)
    return {"total_usd": round(total_usd, 6), "by_month": by_month, "by_provider": by_provider}
