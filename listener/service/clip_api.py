"""F6.13: rotas HTTP de print da tela e recorte de trecho (`/screen/frame`, `/clip/quote`, `/clip/export`).

Todas as rotas exigem autenticação (`server.py`), devolvem `Cache-Control: no-store` (`CP9`), validam limites
`500 ms..10 min` e traduzem ausência de reunião/tela/áudio para HTTP `404` (`KeyError`).
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .runtime import ServiceRuntime


def _parse_int_query(raw: str | None, name: str) -> int:
    text = (raw or "").strip()
    if not text:
        raise ValueError(f"parâmetro obrigatório ausente: {name}")
    try:
        return int(text)
    except ValueError as exc:
        raise ValueError(f"parâmetro inválido: {name}") from exc


def _parse_int_body(raw: Any, name: str) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise TypeError(f"campo {name} deve ser um número inteiro em ms")
    return int(raw)


def get_meeting_screen_frame(rt: ServiceRuntime, meeting_id: int, query: dict[str, str]) -> tuple[str, bytes]:
    """`GET /api/meetings/{id}/screen/frame?t_ms=&format=png|jpeg` -> imagem direta com `Cache-Control: no-store`."""
    from ..media.clip import extract_screen_frame

    t_ms = _parse_int_query(query.get("t_ms"), "t_ms")
    fmt = str(query["format"]).strip().lower() if "format" in query else "png"
    try:
        data, mime, _w, _h = extract_screen_frame(rt.store, meeting_id, t_ms, fmt=fmt)
    except LookupError as exc:
        raise KeyError(str(exc)) from exc
    return (mime, data)


def get_meeting_clip_quote(rt: ServiceRuntime, meeting_id: int, query: dict[str, str]) -> dict[str, Any]:
    """`GET /api/meetings/{id}/clip/quote?t0_ms=&t1_ms=` -> texto/HTML citado + disponibilidade de print."""
    from ..media.clip import format_clip_quote

    t0_ms = _parse_int_query(query.get("t0_ms"), "t0_ms")
    t1_ms = _parse_int_query(query.get("t1_ms"), "t1_ms")
    try:
        return format_clip_quote(rt.store, meeting_id, t0_ms, t1_ms)
    except LookupError as exc:
        raise KeyError(str(exc)) from exc


def post_meeting_clip_export(rt: ServiceRuntime, meeting_id: int, body: dict[str, Any]) -> tuple[str, bytes, str]:
    """`POST /api/meetings/{id}/clip/export` -> download binário `(mime, bytes, filename)` com `no-store`."""
    from ..media.clip import export_clip_bytes

    t0_ms = _parse_int_body(body.get("t0_ms"), "t0_ms")
    t1_ms = _parse_int_body(body.get("t1_ms"), "t1_ms")
    raw_fmt = body.get("format", "mp3")
    if not isinstance(raw_fmt, str):
        raise TypeError("campo format deve ser texto (mp3, wav ou mp4)")
    try:
        data, mime, filename = export_clip_bytes(rt.store, meeting_id, t0_ms, t1_ms, fmt=raw_fmt)
    except LookupError as exc:
        raise KeyError(str(exc)) from exc
    return (mime, data, filename)


__all__ = ["get_meeting_clip_quote", "get_meeting_screen_frame", "post_meeting_clip_export"]
