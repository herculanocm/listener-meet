"""Rotas HTTP de Séries / Projetos (F6.11): CRUD com conflito 409 e eventos SSE `series.changed` / `meetings.changed`."""
from __future__ import annotations

from http import HTTPStatus
from typing import TYPE_CHECKING, Any

from ..store.series import SeriesNameConflictError
from .lifecycle import JsonReply

if TYPE_CHECKING:
    from .runtime import ServiceRuntime


def parse_optional_series_id(raw: Any) -> int | None:
    """Converte `series_id` opcional de JSON ou querystring; vazio/None vira None, inválido levanta ValueError (HTTP 400)."""
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool):
        raise TypeError("series_id inválido")
    try:
        sid = int(raw)
    except (TypeError, ValueError) as e:
        raise ValueError("series_id inválido") from e
    if sid <= 0:
        raise ValueError("series_id inválido")
    return sid


def list_series(rt: ServiceRuntime) -> dict[str, Any]:
    return {"series": rt.store.series.list_all()}


def create_series(rt: ServiceRuntime, body: dict[str, Any]) -> Any:
    try:
        sid = rt.store.series.create(
            str(body.get("name") or ""),
            description=body.get("description"),
            glossary=body.get("glossary"),
            default_participants=body.get("default_participants"),
            minutes_template=body.get("minutes_template"),
        )
    except SeriesNameConflictError as e:
        return JsonReply(HTTPStatus.CONFLICT, {"error": str(e)})
    rt.bus.publish("series.changed", {"series_id": sid})
    return {"series": rt.store.series.get(sid)}


def update_series(rt: ServiceRuntime, series_id: int, body: dict[str, Any]) -> Any:
    kwargs: dict[str, Any] = {}
    for key in ("name", "description", "glossary", "default_participants", "minutes_template"):
        if key in body:
            kwargs[key] = body.get(key)
    try:
        changed = rt.store.series.update(series_id, **kwargs)
    except SeriesNameConflictError as e:
        return JsonReply(HTTPStatus.CONFLICT, {"error": str(e)})
    if changed:
        rt.bus.publish("series.changed", {"series_id": series_id})
    return {"series": rt.store.series.get(series_id)}


def delete_series(rt: ServiceRuntime, series_id: int) -> dict[str, Any]:
    deleted, unlinked = rt.store.series.delete(series_id)
    if not deleted:
        raise KeyError(f"série {series_id} não encontrada")
    rt.bus.publish("series.changed", {"deleted_id": series_id})
    if unlinked:
        rt.bus.publish("meetings.changed", {"series_deleted_id": series_id, "unlinked_count": len(unlinked)})
    return {"deleted": True, "id": series_id, "unlinked_meetings": len(unlinked)}


__all__ = ["create_series", "delete_series", "list_series", "parse_optional_series_id", "update_series"]
