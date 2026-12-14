"""Sub-despachantes de domínio da API REST local (extraídos de `router.py`, <= 400 L)."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .runtime import ServiceRuntime


def parse_int(value: str) -> int:
    if not value.isdigit():
        raise ValueError(f"identificador inválido: {value}")
    return int(value)


def dispatch_meeting_proposals(rt: ServiceRuntime, method: str, mid: int, rest: list[str], body: dict[str, Any]) -> Any:
    from . import copilot_api

    if not rest and method == "GET":
        return {"meeting_id": mid, "proposals": copilot_api.list_action_proposals(rt, mid)}
    if len(rest) == 2 and rest[1] == "accept" and method == "POST":
        return copilot_api.accept_action_proposal(rt, mid, parse_int(rest[0]), body)
    if len(rest) == 2 and rest[1] == "ignore" and method == "POST":
        return copilot_api.ignore_action_proposal(rt, mid, parse_int(rest[0]))
    raise KeyError("sub-rota de propostas desconhecida")


def dispatch_meeting_screen(rt: ServiceRuntime, method: str, mid: int, rest: list[str],
                            query: dict[str, str] | None = None) -> Any:
    from . import clip_api, media_stream, meetings_api, screen_chapters_api

    if not rest and method == "DELETE":
        return meetings_api.delete_meeting_screen(rt, mid)
    if rest == ["chunks"] and method == "GET":
        return media_stream.list_meeting_screen_chunks(rt, mid)
    if len(rest) == 2 and rest[0] == "chunks" and method == "GET":
        return media_stream.stream_meeting_screen_chunk(rt, mid, parse_int(rest[1]))
    if rest == ["chapters"] and method == "GET":
        return screen_chapters_api.list_meeting_screen_chapters(rt, mid)
    if len(rest) == 3 and rest[0] == "chapters" and rest[2] == "thumb" and method == "GET":
        return screen_chapters_api.get_meeting_screen_chapter_thumb(rt, mid, parse_int(rest[1]))
    if rest == ["frame"] and method == "GET":
        return clip_api.get_meeting_screen_frame(rt, mid, query or {})
    raise KeyError("sub-rota de tela desconhecida")


def dispatch_meeting_clip(rt: ServiceRuntime, method: str, mid: int, rest: list[str],
                          query: dict[str, str], body: dict[str, Any]) -> Any:
    from . import clip_api

    if rest == ["quote"] and method == "GET":
        return clip_api.get_meeting_clip_quote(rt, mid, query)
    if rest == ["export"] and method == "POST":
        return clip_api.post_meeting_clip_export(rt, mid, body)
    raise KeyError("sub-rota de recorte desconhecida")


def dispatch_review(rt: ServiceRuntime, method: str, mid: int, rest: list[str], body: dict[str, Any]) -> Any:
    from . import review_people_api

    if not rest and method == "GET":
        return review_people_api.get_meeting_review(rt, mid)
    if len(rest) == 2 and rest[0] == "sample" and method == "GET":
        return ("audio/wav", review_people_api.get_review_sample_wav(rt, mid, parse_int(rest[1])))
    if len(rest) == 1 and method == "POST":
        actions = {
            "confirm": lambda: review_people_api.confirm_voice(rt, mid, body),
            "merge": lambda: review_people_api.merge_voice(rt, mid, body),
            "ignore": lambda: review_people_api.ignore_voice(rt, mid, body),
            "finish": lambda: review_people_api.finish_review(rt, mid),
        }
        if handler := actions.get(rest[0]):
            return handler()
    raise KeyError("ação de revisão desconhecida")


def _dispatch_people_collection(rt: ServiceRuntime, method: str, rest: list[str],
                                query: dict[str, str], body: dict[str, Any]) -> Any:
    from . import review_people_api, voice_health_api

    if not rest:
        return review_people_api.list_people(rt) if method == "GET" else review_people_api.create_person(rt, body)
    if rest == ["unknown"] and method == "GET":
        return review_people_api.list_unknown_voices(rt)
    if rest == ["merge"] and method == "POST":
        return review_people_api.merge_people(rt, body)
    if rest == ["retroactive"] and method == "GET":
        return voice_health_api.get_retroactive_preview(rt, query)
    if rest == ["retroactive", "refresh"] and method == "POST":
        return voice_health_api.post_retroactive_refresh(rt, body)
    if rest == ["retroactive", "confirm"] and method == "POST":
        return voice_health_api.post_retroactive_confirm(rt, body)
    if rest == ["voice-health"] and method == "GET":
        return voice_health_api.get_voice_health(rt, query)
    return None


def dispatch_people(rt: ServiceRuntime, method: str, rest: list[str], query: dict[str, str], body: dict[str, Any]) -> Any:
    from . import review_people_api, voice_health_api

    col = _dispatch_people_collection(rt, method, rest, query, body)
    if col is not None:
        return col
    pid = parse_int(rest[0])
    if len(rest) == 4 and rest[1] == "samples" and rest[3] == "invalidate" and method == "POST":
        return voice_health_api.post_invalidate_sample(rt, pid, parse_int(rest[2]))
    if len(rest) == 2 and rest[1] == "samples" and method == "GET":
        return review_people_api.get_person_samples(rt, pid)
    if len(rest) == 2 and rest[1] == "split" and method == "POST":
        return review_people_api.split_person_profile(rt, pid, body)
    if len(rest) == 2 and rest[1] == "enroll-range" and method == "POST":
        return review_people_api.enroll_voice_range(rt, pid, body)
    if len(rest) == 1 and method == "PATCH":
        return review_people_api.update_person(rt, pid, body)
    if len(rest) == 1 and method == "DELETE":
        keep = query.get("keep_names") in ("1", "true", "True") or bool(body.get("keep_names"))
        return review_people_api.delete_person(rt, pid, keep_names=keep)
    raise KeyError("rota de pessoas inválida")


def dispatch_minutes_templates(rt: ServiceRuntime, method: str, rest: list[str], body: dict[str, Any]) -> Any:
    from . import minutes_templates_api

    if not rest and method == "GET":
        return minutes_templates_api.list_minutes_templates(rt)
    if len(rest) == 1 and method == "PUT":
        return minutes_templates_api.save_minutes_template(rt, rest[0], body)
    if len(rest) == 2 and rest[1] == "reset" and method == "POST":
        return minutes_templates_api.reset_minutes_template(rt, rest[0])
    raise KeyError("rota de modelos de ata inválida")


def dispatch_series(rt: ServiceRuntime, method: str, rest: list[str], body: dict[str, Any]) -> Any:
    from . import series_api

    if not rest and method == "GET":
        return series_api.list_series(rt)
    if not rest and method == "POST":
        return series_api.create_series(rt, body)
    if len(rest) == 1 and method == "PATCH":
        return series_api.update_series(rt, parse_int(rest[0]), body)
    if len(rest) == 1 and method == "DELETE":
        return series_api.delete_series(rt, parse_int(rest[0]))
    raise KeyError("rota de séries inválida")


def dispatch_rag(rt: ServiceRuntime, method: str, rest: list[str]) -> Any:
    from . import rag_api

    if rest == ["status"] and method == "GET":
        return rag_api.get_rag_status(rt)
    if rest == ["complete"] and method == "POST":
        return rag_api.post_rag_complete(rt)
    if rest == ["reindex"] and method == "POST":
        return rag_api.post_rag_reindex(rt)
    raise KeyError("rota de índice da busca inválida")


__all__ = [
    "dispatch_meeting_clip",
    "dispatch_meeting_proposals",
    "dispatch_meeting_screen",
    "dispatch_minutes_templates",
    "dispatch_people",
    "dispatch_rag",
    "dispatch_review",
    "dispatch_series",
    "parse_int",
]
