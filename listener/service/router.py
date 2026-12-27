"""Roteador da API REST local (`/api/*`, F6 / D-126): despacha chamadas HTTP para os módulos de domínio."""
from __future__ import annotations

import threading
from collections.abc import Callable
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote
from weakref import WeakKeyDictionary

from ..config.defaults import SPECS
from .router_sub import (
    dispatch_meeting_clip,
    dispatch_meeting_proposals,
    dispatch_meeting_screen,
    dispatch_minutes_templates,
    dispatch_people,
    dispatch_rag,
    dispatch_review,
    dispatch_series,
    parse_int as _parse_int,
)

if TYPE_CHECKING:
    from .runtime import ServiceRuntime

_UNHANDLED = object()
_DEVICES_LOCK = threading.Lock()
_DEVICES_REQUESTS: WeakKeyDictionary[ServiceRuntime, int] = WeakKeyDictionary()


def _inc_devices_requests(rt: ServiceRuntime) -> None:
    with _DEVICES_LOCK:
        _DEVICES_REQUESTS[rt] = _DEVICES_REQUESTS.get(rt, 0) + 1


def _debug_stats(rt: ServiceRuntime) -> dict[str, int | None]:
    """Contagens operacionais sem dados pessoais para diagnóstico e sondas (F6.3, Contrato 12)."""
    from ..platform.common.process import memory_rss as os_memory_rss

    rss = rt.platform.memory_rss()
    if rss is None:
        rss = os_memory_rss()
    with rt.store.core._lock:
        sqlite_conns = len(rt.store.core._conns)
    with _DEVICES_LOCK:
        devices_requests = _DEVICES_REQUESTS.get(rt, 0)
    return {"sse_subscribers": rt.bus.subscriber_count, "sqlite_conns": sqlite_conns,
            "threads": threading.active_count(), "rss_bytes": rss, "devices_requests": devices_requests}


def _status_payload(rt: ServiceRuntime) -> dict[str, Any]:
    from . import search_queue_api

    return {
        "ok": True, "first_run": rt.is_first_run(), "recording": rt.recording_snapshot(),
        "queue": search_queue_api.get_queue(rt), "theme": rt.store.get_setting("ui.theme", "system"),
        "playback_rate": rt.store.get_float("ui.playback_rate") or 1.0,
        # F6.3 (Contrato 15): preferências de layout do Workspace
        "meeting_split": rt.store.get(SPECS["ui.meeting_split"]),
        "sidebar_collapsed": bool(rt.store.get(SPECS["ui.sidebar_collapsed"])),
        "pending_call": rt.calls.snapshot(), "hotkey_errors": rt.hotkeys.errors,
    }


def _dispatch_root(rt: ServiceRuntime, method: str, path: str, head: str, parts: list[str],
                   query: dict[str, str], body: dict[str, Any]) -> Any:
    if head == "status" and method == "GET":
        return _status_payload(rt)
    if head == "debug" and method == "GET" and parts[1:] == ["stats"]:
        return _debug_stats(rt)
    if head == "toasts" and method == "GET" and parts[1:] == ["recent"]:  # 0.22.1, D-132: a janela `toast` nasce depois
        return {"toasts": rt.bus.recent_toasts()}
    if head == "about" and method == "GET":
        from . import settings_api
        return settings_api.get_about()
    if head == "onboarding" and method == "POST":
        from . import settings_api
        return settings_api.complete_onboarding(rt, body)
    if head == "devices" and method == "GET":
        from . import devices_api
        if len(parts) == 1:
            _inc_devices_requests(rt)
            return devices_api.list_devices(rt)
        if len(parts) >= 2 and parts[1] == "monitor-preview":
            return ("image/jpeg", devices_api.monitor_preview_jpeg(rt, query.get("key") or unquote("/".join(parts[2:]))))
        raise KeyError(f"rota não encontrada: {path}")
    if head == "search" and method == "GET":
        from . import search_queue_api
        return search_queue_api.search_meetings(rt, query)
    if head == "costs" and method == "GET":
        from . import search_queue_api
        return search_queue_api.get_costs(rt)
    if head == "storage":
        if len(parts) == 1 and method == "GET":
            return rt.storage_stats()
        if parts[1:] == ["backup"] and method in ("GET", "POST"):
            return rt.backup.snapshot() if method == "GET" else rt.backup.start(body.get("target_dir"))
        if parts[1:] == ["backup", "cancel"] and method == "POST":
            return rt.backup.cancel(body.get("id", ""))
    return _UNHANDLED


DISCONNECTED = object()


def dispatch_api(rt: ServiceRuntime, method: str, path: str, query: dict[str, str], body: dict[str, Any],
                 is_alive: Callable[[], bool] = lambda: True) -> Any:
    parts = [p for p in path.removeprefix("/api/").split("/") if p]
    if not parts:
        raise KeyError("rota inválida")
    head, rest = parts[0], parts[1:]
    if head == "app" and method == "POST" and parts[1:] == ["shutdown"]:
        from . import lifecycle

        return lifecycle.request_shutdown(rt)
    if head == "costs" and rest == ["productivity"] and method == "GET":
        from .productivity_api import get_productivity

        report = get_productivity(rt.store, query, is_alive)
        return report if report is not None else DISCONNECTED
    root = _dispatch_root(rt, method, path, head, parts, query, body)
    if root is not _UNHANDLED:
        return root
    if head in ("settings", "providers", "prompts", "presets"):
        return _dispatch_config(rt, method, head, rest, body)
    routes: dict[str, Callable[[], Any]] = {
        "recording": lambda: _dispatch_recording(rt, method, rest, body),
        "calls": lambda: _dispatch_calls(rt, method, rest, body),
        "exports": lambda: _dispatch_exports(rt, method, rest),
        "models": lambda: _dispatch_models(rt, method, rest, body),
        "meetings": lambda: _dispatch_meetings(rt, method, rest, query, body, is_alive),
        "actions": lambda: _dispatch_actions(rt, method, rest, query, body),
        "ask": lambda: _dispatch_ask(rt, method, rest, body),
        "people": lambda: dispatch_people(rt, method, rest, query, body),
        "queue": lambda: _dispatch_queue(rt, method, rest),
        "learning": lambda: _dispatch_learning(rt, method, rest, body),
        "minutes-templates": lambda: dispatch_minutes_templates(rt, method, rest, body),
        "series": lambda: dispatch_series(rt, method, rest, body),
        "integrations": lambda: _dispatch_integrations(rt, method, rest, query, body),
        "rag": lambda: dispatch_rag(rt, method, rest),
    }
    if handler := routes.get(head):
        return handler()
    raise KeyError(f"rota não encontrada: {path}")


def _set_recording_goal(rt: ServiceRuntime, body: dict[str, Any]) -> dict[str, Any]:
    return rt.set_session_goal(str(body.get("goal") or ""))


def _dispatch_recording(rt: ServiceRuntime, method: str, rest: list[str], body: dict[str, Any]) -> Any:
    from . import copilot_api, devices_api

    action = "/".join(rest) if rest else "state"
    if method == "GET" and action == "state":
        return rt.recording_snapshot()
    if method != "POST":
        raise KeyError("método não permitido")
    routes = {
        "start": lambda: rt.start_recording(body),
        "pause": rt.toggle_pause,
        "mute": rt.toggle_mute,
        "mark": lambda: rt.add_marker(str(body.get("note") or "")),
        "stop": rt.stop_recording,
        "cancel": rt.cancel_recording,
        "test-mic": lambda: devices_api.test_mic_and_echo(rt, body),
        "screen": lambda: devices_api.control_recording_screen(rt, body),
        "devices": lambda: devices_api.switch_recording_devices(rt, body),
        "glossary": lambda: copilot_api.request_preflight_glossary(rt, body),
        "project-memory": lambda: copilot_api.get_project_memory(rt, body),
        "briefing": lambda: copilot_api.get_preflight_briefing(rt, body),
        "goal": lambda: _set_recording_goal(rt, body),
    }
    if action not in routes:
        raise KeyError(f"ação de gravação desconhecida: {action}")
    return routes[action]()


def _dispatch_calls(rt: ServiceRuntime, method: str, rest: list[str], body: dict[str, Any]) -> Any:
    action = "/".join(rest) if rest else "state"
    if method == "GET" and action == "state":
        return {"active": rt.calls.snapshot(), "pending": rt.calls.pending_list()}
    if method != "POST":
        raise KeyError("método não permitido")
    if action == "dismiss":
        return rt.calls.dismiss(body.get("exe"))
    if action == "ignore-app":
        return rt.calls.ignore_app(body.get("exe"))
    if action == "record":
        return rt.calls.record_call(body.get("exe"), via=str(body.get("via") or "aviso"))
    raise KeyError(f"ação de chamada desconhecida: {action}")


def _dispatch_exports(rt: ServiceRuntime, method: str, rest: list[str]) -> Any:
    if rest == ["active"] and method == "GET":
        return {"active": rt.exports.active_snapshot()}
    if len(rest) == 2 and rest[1] == "cancel" and method == "POST":
        return rt.exports.cancel(rest[0])
    if len(rest) == 2 and rest[1] == "download" and method == "GET":
        return rt.exports.download(rest[0])
    raise KeyError("rota de exportação inválida")


def _dispatch_models(rt: ServiceRuntime, method: str, rest: list[str], body: dict[str, Any]) -> Any:
    if rest == ["status"] and method == "GET":
        return rt.models.status()
    if rest == ["prepare"] and method == "POST":
        return rt.models.start_prepare(str(body.get("what") or "rag"))
    if rest == ["cancel"] and method == "POST":
        return rt.models.cancel_prepare()
    raise KeyError("rota de modelos inválida")


def _dispatch_meetings(rt: ServiceRuntime, method: str, rest: list[str], query: dict[str, str], body: dict[str, Any],
                       is_alive: Callable[[], bool]) -> Any:
    from . import meetings_api

    if not rest:
        if method == "GET":
            return meetings_api.list_meetings(rt, query)
        raise KeyError("método não permitido")
    if rest == ["bulk"]:
        if method == "POST":
            from . import meetings_bulk_api

            return meetings_bulk_api.bulk_meetings_action(rt, body)
        raise KeyError("método não permitido")
    mid = _parse_int(rest[0])
    if len(rest) == 1:
        if method == "GET":
            return meetings_api.get_meeting_detail(rt, mid)
        if method == "PATCH":
            return meetings_api.update_meeting(rt, mid, body)
        if method == "DELETE":
            return meetings_api.delete_meeting(rt, mid)
        raise KeyError("método não permitido")
    if rest[1:] == ["generate-preview"] and method == "GET":
        from .generation_preview import preview

        result = preview(rt.store, mid, query, is_alive)
        return result if is_alive() else DISCONNECTED
    return _dispatch_meeting_sub(rt, method, mid, rest, query, body)


def _dispatch_meeting_sub(rt: ServiceRuntime, method: str, mid: int, rest: list[str],
                          query: dict[str, str], body: dict[str, Any]) -> Any:
    from . import copilot_api, media_stream, meetings_api, search_queue_api

    sub = rest[1]
    if sub == "audio" and method == "GET":
        return media_stream.stream_meeting_audio(rt, mid, query)
    if sub == "waveform" and method == "GET":
        return media_stream.get_meeting_waveform(rt, mid, query)
    if sub == "screen":
        return dispatch_meeting_screen(rt, method, mid, rest[2:], query)
    if sub == "clip":
        return dispatch_meeting_clip(rt, method, mid, rest[2:], query, body)
    if sub == "review":
        return dispatch_review(rt, method, mid, rest[2:], body)
    if sub == "proposals":
        return dispatch_meeting_proposals(rt, method, mid, rest[2:], body)
    if sub == "summaries" and len(rest) == 3 and method == "PUT":
        return meetings_api.edit_summary(rt, mid, rest[2], body)
    table: dict[tuple[str, str], Callable[[], Any]] = {
        ("GET", "minutes-checks"): lambda: copilot_api.get_minutes_checks(rt, mid),
        ("POST", "minutes-checks"): lambda: copilot_api.confirm_minutes_check(rt, mid, body),
        ("GET", "series-changes"): lambda: copilot_api.meeting_changes(rt, mid),
        ("POST", "series-changes"): lambda: copilot_api.review_change(rt, mid, body),
        ("GET", "transcript"): lambda: meetings_api.get_transcript(rt, mid, query),
        ("GET", "timeline"): lambda: meetings_api.get_timeline(rt, mid),
        ("POST", "generate"): lambda: meetings_api.request_generation(rt, mid, body),
        ("POST", "markers"): lambda: meetings_api.add_meeting_marker(rt, mid, body),
        ("GET", "chat"): lambda: meetings_api.get_meeting_chat(rt, mid),
        ("POST", "chat"): lambda: meetings_api.post_meeting_chat(rt, mid, body),
        ("GET", "export-options"): lambda: rt.exports.options(mid),
        ("POST", "export"): lambda: rt.exports.export_document(mid, body),
        ("POST", "export-media"): lambda: rt.exports.start_media_export(mid, body),
        ("POST", "reprocess"): lambda: search_queue_api.reprocess_meeting(rt, mid),
    }
    if handler := table.get((method, sub)):
        return handler()
    raise KeyError(f"sub-rota de reunião desconhecida: {sub}")


def _dispatch_actions(rt: ServiceRuntime, method: str, rest: list[str], query: dict[str, str], body: dict[str, Any]) -> Any:
    from . import meetings_api, search_queue_api

    if not rest and method == "GET":
        return search_queue_api.list_open_actions(rt, query)
    if rest == ["radar"] and method == "GET":
        return search_queue_api.action_radar(rt, query)
    if len(rest) == 1 and method == "PATCH":
        update = search_queue_api.update_radar if "awaiting" in body or "radar_version" in body else meetings_api.update_action
        return update(rt, _parse_int(rest[0]), body)
    raise KeyError("rota de ações inválida")


def _dispatch_ask(rt: ServiceRuntime, method: str, rest: list[str], body: dict[str, Any]) -> Any:
    from . import search_queue_api

    if rest == ["threads"] and method == "GET":
        return search_queue_api.list_ask_threads(rt)
    if rest == ["threads"] and method == "POST":
        return search_queue_api.create_ask_thread(rt, body)
    if len(rest) == 2 and rest[0] == "threads" and method == "GET":
        return search_queue_api.get_ask_thread(rt, _parse_int(rest[1]))
    if len(rest) == 3 and rest[0] == "threads" and rest[2] == "messages" and method == "POST":
        return search_queue_api.post_ask_message(rt, _parse_int(rest[1]), body)
    if len(rest) == 3 and rest[0] == "messages" and rest[2] == "rating" and method == "PATCH":
        return search_queue_api.rate_ask_message(rt, _parse_int(rest[1]), body)
    if rest == ["query"] and method == "POST":
        return search_queue_api.replay_ask_query(rt, body)
    raise KeyError("rota de perguntas à base inválida")


def _dispatch_queue(rt: ServiceRuntime, method: str, rest: list[str]) -> Any:
    from . import search_queue_api

    if not rest and method == "GET":
        return search_queue_api.get_queue(rt)
    if rest == ["pause"] and method == "POST":
        return search_queue_api.pause_queue(rt, True)
    if rest == ["resume"] and method == "POST":
        return search_queue_api.pause_queue(rt, False)
    if rest == ["kick"] and method == "POST":
        return search_queue_api.kick_queue(rt)
    if len(rest) == 2 and method == "POST":
        jid = _parse_int(rest[0])
        if rest[1] == "cancel":
            return search_queue_api.cancel_job(rt, jid)
        if rest[1] == "retry":
            return search_queue_api.retry_job(rt, jid)
    raise KeyError("rota de fila inválida")


def _dispatch_config(rt: ServiceRuntime, method: str, head: str, rest: list[str], body: dict[str, Any]) -> Any:
    from . import settings_api

    if head == "settings":
        if not rest and method == "GET":
            return settings_api.get_settings_bundle(rt)
        if not rest and method == "PATCH":
            return settings_api.update_settings(rt, body)
        if rest == ["reset"] and method == "POST":
            return settings_api.reset_settings(rt, body)
    if head == "providers" and len(rest) >= 1:
        if len(rest) == 1 and method == "PUT":
            return settings_api.update_provider(rt, rest[0], body)
        if len(rest) == 2 and rest[1] == "test" and method == "POST":
            if rest[0] == "huggingface":
                return rt.models.test_huggingface(body.get("token"))
            return settings_api.test_provider_connection(rt, rest[0], body)
        if len(rest) == 2 and rest[1] == "models" and method == "POST":
            return settings_api.refresh_provider_models(rt, rest[0], body)
    if head == "prompts" and len(rest) >= 1:
        if len(rest) == 1 and method == "PUT":
            return settings_api.save_prompt(rt, rest[0], body)
        if len(rest) == 2 and rest[1] == "reset" and method == "POST":
            return settings_api.reset_prompt(rt, rest[0])
    if head == "presets":
        if not rest and method == "POST":
            return settings_api.upsert_preset(rt, body)
        if len(rest) == 1 and method == "DELETE":
            return settings_api.delete_preset(rt, _parse_int(rest[0]))
    raise KeyError("rota de configuração inválida")


def _dispatch_integrations(rt: ServiceRuntime, method: str, rest: list[str], query: dict[str, str], body: dict[str, Any]) -> Any:
    from . import integrations_api

    return integrations_api.dispatch_integrations(rt, method, rest, query, body)


def _dispatch_learning(rt: ServiceRuntime, method: str, rest: list[str], body: dict[str, Any]) -> Any:
    from . import copilot_api

    if not rest and method == "GET":
        return copilot_api.get_learning_state(rt)
    if len(rest) == 2 and rest[0] == "memo" and method == "PUT":
        return copilot_api.update_learning_memo(rt, rest[1], body)
    if rest == ["glossary", "promote"] and method == "POST":
        return copilot_api.promote_term(rt, body)
    raise KeyError("rota de aprendizado inválida")
