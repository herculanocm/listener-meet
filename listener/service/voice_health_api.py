"""Rotas HTTP de re-identificação retroativa e saúde das referências de voz (F6.12, U-222, U-223)."""
from __future__ import annotations

from typing import Any

from ..pipeline import review, voice_health, voice_reid
from .review_people_api import _release_deferred
from .runtime import ServiceRuntime


def _optional_person_id(query: dict[str, str], body: dict[str, Any] | None = None) -> int | None:
    raw = query.get("person_id")
    if (raw is None or raw == "") and body is not None:
        raw = body.get("person_id")
    if raw is None or raw == "":
        return None
    if isinstance(raw, int) and not isinstance(raw, bool):
        return raw
    s = str(raw).strip()
    if not s.isdigit():
        raise ValueError(f"person_id inválido: {s}")
    return int(s)


def get_retroactive_preview(rt: ServiceRuntime, query: dict[str, str]) -> dict[str, Any]:
    """GET /api/people/retroactive — prévia sem escrita das correspondências em reuniões antigas."""
    pid = _optional_person_id(query)
    matches, scanned = voice_reid.scan_retroactive_matches(rt.store, person_id=pid)
    return {
        "scanned": scanned,
        "total": len(matches),
        "above_threshold_count": sum(1 for m in matches if m.above_threshold),
        "matches": [m.to_dict() for m in matches],
    }


def post_retroactive_refresh(rt: ServiceRuntime, body: dict[str, Any]) -> dict[str, Any]:
    """POST /api/people/retroactive/refresh — recalcula sugestões pendentes sem alterar `status`/`llm_*`."""
    pid = _optional_person_id({}, body)
    res = voice_reid.refresh_pending_suggestions(rt.store, person_id=pid)
    if res["updated"] > 0:
        rt.bus.publish("people.changed", {"retroactive_updated": res["updated"]})
    return res


def post_retroactive_confirm(rt: ServiceRuntime, body: dict[str, Any]) -> dict[str, Any]:
    """POST /api/people/retroactive/confirm — confirma explicitamente os pares escolhidos pelo usuário."""
    raw_items = body.get("items")
    if not isinstance(raw_items, list) or not raw_items:
        raise ValueError("selecione ao menos uma voz para confirmar")
    pairs: list[tuple[int, int]] = []
    for item in raw_items:
        if not isinstance(item, dict) or "cluster_id" not in item or "person_id" not in item:
            raise ValueError("cada item precisa de cluster_id e person_id")
        pairs.append((int(item["cluster_id"]), int(item["person_id"])))
    learn = bool(body.get("learn", False))
    res = voice_reid.apply_retroactive_confirmations(rt.store, pairs, learn=learn)
    for mid in res["affected_meetings"]:
        done_all = review.auto_finish_if_complete(rt.store, mid)
        rt.enqueue_index(mid, "review", now=done_all)
        _release_deferred(rt, mid, origin="re-identificação retroativa")
        rt.bus.publish("meetings.changed", {"meeting_id": mid})
    if res["confirmed"] > 0:
        rt.bus.publish("people.changed", {"retroactive_confirmed": res["confirmed"]})
    return res


def get_voice_health(rt: ServiceRuntime, query: dict[str, str]) -> dict[str, Any]:
    """GET /api/people/voice-health — lista amostras suspeitas (separada de /api/people por F6.3)."""
    pid = _optional_person_id(query)
    alerts = voice_health.scan_voice_health(rt.store, person_id=pid)
    by_person: dict[int, int] = {}
    for a in alerts:
        by_person[a.person_id] = by_person.get(a.person_id, 0) + 1
    return {
        "total": len(alerts),
        "alerts": [a.to_dict() for a in alerts],
        "counts_by_person": {str(k): v for k, v in sorted(by_person.items())},
    }


def post_invalidate_sample(rt: ServiceRuntime, person_id: int, embedding_id: int) -> dict[str, Any]:
    """POST /api/people/{pid}/samples/{eid}/invalidate — invalida 1 amostra (CP3) e emite people.changed."""
    if rt.store.people.get_person(person_id) is None:
        raise KeyError(f"pessoa {person_id} não encontrada")
    res = voice_health.invalidate_voice_sample(rt.store, person_id, embedding_id)
    rt.bus.publish("people.changed", {"person_id": person_id, "invalidated_embedding_id": embedding_id})
    return res


__all__ = [
    "get_retroactive_preview",
    "get_voice_health",
    "post_invalidate_sample",
    "post_retroactive_confirm",
    "post_retroactive_refresh",
]
