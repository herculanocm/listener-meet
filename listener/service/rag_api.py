"""Rotas de cobertura, estimativa e manutenção do índice da busca RAG (`/api/rag/*`, F6.19 / U-241)."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..model import JobKind

if TYPE_CHECKING:
    from .runtime import ServiceRuntime


def get_rag_status(rt: ServiceRuntime) -> dict[str, Any]:
    from ..rag import index as rag_index

    st = rag_index.embedder_status(rt.store)
    cov = rt.store.rag.coverage(st.model_key)
    est = rag_index.reindex_estimate(rt.store)
    jobs = rt.store.jobs.index_summary()
    eligible = len(rt.store.rag.processed_meetings())
    deferred = len(rt.store.jobs.deferred_index_meetings())
    return {
        "ready": st.ready,
        "model_key": st.model_key,
        "provider_id": st.provider_id,
        "reason": st.reason,
        "auto_index": rag_index.auto_index_enabled(rt.store),
        "eligible_meetings": eligible,
        "indexed_meetings": int(cov.get("meetings", 0)),
        "without_chunks": est.without_chunks,
        "chunks": int(cov.get("chunks", 0)),
        "vectors": int(cov.get("vectors", 0)),
        "missing_chunks": est.chunks,
        "missing_meetings": est.meetings,
        "deferred_meetings": deferred,
        "jobs": jobs,
        "estimate": {
            "local": est.local,
            "chunks": est.chunks,
            "meetings": est.meetings,
            "without_chunks": est.without_chunks,
            "tokens": est.tokens,
            "cost_usd": est.cost_usd,
            "batches": est.batches,
            "seconds": round(est.seconds, 1),
            "measured": est.measured,
            "text": est.text(),
        },
    }


def post_rag_complete(rt: ServiceRuntime) -> dict[str, Any]:
    from ..rag import index as rag_index

    enqueued = rag_index.complete_index(rt.store)
    if enqueued > 0 or rt.store.jobs.active(kinds=(JobKind.INDEX,), due_only=True):
        rt.launch_worker(light=True, force=True)
    rt.bus.publish("queue.changed", {"index_enqueued": enqueued})
    return {"enqueued": enqueued, "status": get_rag_status(rt)}


def post_rag_reindex(rt: ServiceRuntime) -> dict[str, Any]:
    from ..rag import index as rag_index

    enqueued = rag_index.reindex_all(rt.store)
    if enqueued > 0 or rt.store.jobs.active(kinds=(JobKind.INDEX,), due_only=True):
        rt.launch_worker(light=True, force=True)
    rt.bus.publish("queue.changed", {"index_enqueued": enqueued})
    return {"enqueued": enqueued, "status": get_rag_status(rt)}


__all__ = ["get_rag_status", "post_rag_complete", "post_rag_reindex"]
