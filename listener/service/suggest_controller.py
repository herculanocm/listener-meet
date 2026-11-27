"""Sugestões ao vivo, captura de tela, avaliações, memorando e dossiê no serviço local (Lote W1.1, sem Qt)."""
from __future__ import annotations

import base64
import json
import threading
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from ..config.defaults import SPECS
from ..log import get_logger
from ..model import SuggestMode
from . import screen_capture

if TYPE_CHECKING:
    from ..capture.recorder import Recorder
    from ..platform.base import Platform
    from ..store import Store
    from .events import EventBus

log = get_logger("service.suggest")

LIVE_OK = frozenset({"starting", "restarting", "live", "degraded", "skipping"})
NO_LIVE = "A sugestão lê a legenda ao vivo: ela não está de pé nesta gravação."
IN_FLIGHT = "a sugestão anterior ainda está chegando"
NO_SUGGEST_KEY = "sem provedor de IA com chave: as sugestões ficam de fora (Configurações, Chaves de acesso)"
HINT_S = 20.0


class SuggestController:
    """Ciclo de vida das sugestões ao vivo e do dossiê de participantes para `LiveController`."""

    def __init__(self, store: Store, platform: Platform, bus: EventBus, *,
                 spawn_bg: Callable[[str, Callable[[], None]], threading.Thread],
                 on_budget: Callable[[int, str], None], monotonic: Callable[[], float] = time.monotonic) -> None:
        self.store, self.platform, self.bus = store, platform, bus
        self._spawn_bg, self._on_budget, self._monotonic = spawn_bg, on_budget, monotonic
        self._lock = threading.RLock()
        self.provider: Any = None
        self._closing = False
        self._meeting_id: int | None = None
        self._recorder: Recorder | None = None
        self._live_status = "off"
        self._active = False
        self._budget_stopped: str | None = None
        self._cancel: threading.Event | None = None
        self._thread: threading.Thread | None = None
        self._stream_opts: list[dict[str, Any]] = []
        self._screen_source: str | None = None
        self._dossier: str | None = None
        self._dossier_people: set[int] = set()
        self._dossier_running = False
        self._dossier_pending = False
        self._name_hint_until = 0.0
        self._me_id: int | None = None
        self._me_first = ""

    def reset(self, rec: Recorder, meeting_id: int, *, active: bool, me_id: int | None, me_first: str) -> None:
        with self._lock:
            self._meeting_id, self._recorder, self._active = meeting_id, rec, active
            self._me_id, self._me_first = me_id, me_first
            self._live_status, self._budget_stopped, self._screen_source = "off", None, None
            self._stream_opts.clear()
            self._dossier, self._dossier_pending, self._name_hint_until = None, False, 0.0
            self._dossier_people.clear()
        if active and bool(self.store.get(SPECS["suggest.dossier"])):
            self._start_dossier()

    def set_live_state(self, state: str) -> None:
        with self._lock:
            self._live_status = state

    def set_budget_stopped(self, text: str) -> None:
        with self._lock:
            self._budget_stopped = text

    def on_caption(self, mid: int | None, msg: dict[str, Any]) -> None:
        from ..llm.suggest_compact import mentions

        if self.store.get(SPECS["suggest.name_hint"]) and msg.get("channel") == "R" and mentions(str(msg.get("text") or ""),
                                                                                                self._me_first):
            self._name_hint_until = self._monotonic() + HINT_S
            self.bus.publish("suggest.hint", {"meeting_id": mid, "active": True})
        pid = msg.get("person_id")
        if isinstance(pid, int) and not isinstance(pid, bool) and pid > 0 and pid != self._me_id:
            with self._lock:
                is_new = pid not in self._dossier_people
                if is_new:
                    self._dossier_people.add(pid)
            if is_new:
                self._start_dossier()

    def on_stop(self, *, cancel: bool = False, detach: bool = False) -> None:
        if (cancel or detach) and self._cancel is not None:
            self._cancel.set()
        with self._lock:
            self._recorder = None
            if cancel:
                self._meeting_id = None
        if not cancel and not detach and bool(self.store.get(SPECS["suggest.learn"])):
            self._spawn_bg("service-suggest-memo", self._run_memo_if_due)

    def _run_memo_if_due(self) -> None:
        from ..llm.suggest_task import memo_due, run_memo

        if memo_due(self.store):
            run_memo(self.store, provider=self.provider)

    def mark_closing(self) -> None:
        self._closing = True
        if self._cancel is not None:
            self._cancel.set()
        with self._lock:
            self._recorder = None

    def _start_dossier(self) -> None:
        with self._lock:
            if self._closing or self._meeting_id is None or self._recorder is None or not self._active:
                return
            if not bool(self.store.get(SPECS["suggest.dossier"])):
                return
            if self._dossier_running:
                self._dossier_pending = True
                return
            self._dossier_running, self._dossier_pending = True, False
            mid, extra = self._meeting_id, tuple(sorted(self._dossier_people))
        self._spawn_bg("service-dossier", lambda: self._run_dossier_bg(mid, extra))

    def _run_dossier_bg(self, mid: int, extra: tuple[int, ...]) -> None:
        from ..llm.suggest_task import dossier_text

        try:
            text = dossier_text(self.store, mid, extra_person_ids=extra)
            with self._lock:
                if mid == self._meeting_id:
                    self._dossier = text or None
        except Exception as e:
            log.warning("reunião %s: dossiê falhou (%s)", mid, type(e).__name__)
        finally:
            again = False
            with self._lock:
                self._dossier_running = False
                if self._dossier_pending and not self._closing and self._meeting_id == mid and self._recorder is not None:
                    self._dossier_pending = False
                    again = True
            if again:
                self._start_dossier()

    def request(self, body: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            mid, rec = self._meeting_id, self._recorder
            if mid is None or rec is None:
                raise ValueError("nenhuma gravação ativa")
            if not self._active or not bool(self.store.get(SPECS["suggest.enabled"])):
                raise ValueError("as sugestões estão desligadas nesta gravação")
            if self._live_status not in LIVE_OK:
                raise ValueError(NO_LIVE)
            if self._budget_stopped:
                raise ValueError(self._budget_stopped)
            if self._thread is not None and self._thread.is_alive():
                raise ValueError(IN_FLIGHT)
        if self.provider is None and self.store.providers.active_with_key("llm") is None:
            raise ValueError(NO_SUGGEST_KEY)
        mode = SuggestMode(str(body.get("mode") or SuggestMode.SPEAK))
        if "goal" in body:
            self.store.meetings.set_goal(mid, str(body.get("goal") or ""))
        if body.get("screen_source"):
            self._screen_source = str(body["screen_source"])
        with_screen = bool(body.get("screen"))
        if with_screen:
            vis, en, tip = screen_capture.screen_availability(self.store, self.platform)
            if not vis or not en:
                raise ValueError(tip or screen_capture.ONLY_WINDOWS)
            if body.get("confirm_screen"):
                screen_capture.grant_screen_consent(self.store)
            else:
                needed, provider_label = screen_capture.needs_screen_consent(self.store)
                if needed:
                    return {"ok": False, "needs_consent": True, "provider": provider_label}
        chips = [str(c).strip() for c in (body.get("chips") or []) if str(c).strip()]
        free = str(body.get("nudge") or "").strip()
        nudge = "; ".join([*chips, *([free] if free else [])])
        cancel = threading.Event()
        with self._lock:
            self._cancel = cancel
            self._stream_opts.clear()
        self._thread = self._spawn_bg("service-suggest", lambda: self._run_bg(mid, rec, mode, nudge, with_screen, cancel))
        return {"ok": True, "in_flight": True, "meeting_id": mid, "mode": str(mode), "with_screen": with_screen}

    def _run_bg(self, mid: int, rec: Recorder, mode: SuggestMode, nudge: str, with_screen: bool,
                cancel: threading.Event) -> None:
        from ..llm import suggest_task

        clicked, t_ms = time.monotonic(), round(rec.elapsed() * 1000)
        options_n = int(self.store.get(SPECS["suggest.options"]))
        src = rec.source
        screen_src = self._screen_source or str(self.store.get(SPECS["suggest.screen_source"]))
        keep_copy = bool(self.store.get(SPECS["suggest.screen_keep"]))
        watched = self.platform.watched_apps()

        def on_screen(sent: Any) -> None:
            b64 = base64.b64encode(sent.shot.thumb).decode("ascii") if sent.shot.thumb else None
            self.bus.publish("suggest.screen", {"meeting_id": mid, "t_ms": sent.t_ms, "status": str(sent.shot.status),
                                                "source": str(sent.shot.source), "app": sent.shot.app, "note": sent.shot.note,
                                                "thumb_b64": b64})

        def on_opt(opt: Any) -> None:
            item = {"idx": opt.idx, "kind": opt.kind, "text": opt.text,
                    "facts": [{"caption_id": i, "t_ms": t} for i, t in opt.facts], "evidence": str(opt.evidence),
                    "screen": bool(opt.screen)}
            with self._lock:
                self._stream_opts.append(item)
            self.bus.publish("suggest.option", {"meeting_id": mid, **item})

        try:
            shot = (screen_capture.capture(self.platform, screen_src, src.pid, src.exe, watched, keep_copy, src.fallback_exe)
                    if with_screen else None)
            res = suggest_task.run_suggest(
                self.store, mid, mode=mode, t_ms=t_ms, nudge=nudge, options_n=options_n, dossier=self._dossier,
                on_option=on_opt, cancelled=cancel.is_set, provider=self.provider, screen=shot,
                on_screen=on_screen, clicked_at=clicked,
            )
            if res.outcome == suggest_task.Outcome.BUDGET:
                self._on_budget(mid, res.error or "sugestões paradas: limite de custo atingido")
            opts = self._load_options(res.suggestion_id)
            self.bus.publish("suggest.done", {"meeting_id": mid, "outcome": str(res.outcome),
                                              "suggestion_id": res.suggestion_id, "thread_summary": res.thread_summary,
                                              "error": res.error, "with_screen": res.with_screen, "options": opts})
        except Exception as e:
            self.bus.publish("suggest.done", {"meeting_id": mid, "outcome": "error", "error": type(e).__name__, "options": []})
        finally:
            with self._lock:
                self._stream_opts.clear()
                self._thread = None

    def _load_options(self, suggestion_id: int | None) -> list[dict[str, Any]]:
        if suggestion_id is None:
            return []
        return [{**dict(o), "screen": bool(o.get("screen")),
                 "facts": json.loads(str(o.get("facts_json") or "[]")) if o.get("facts_json") else []}
                for o in self.store.suggestions.options_for(suggestion_id)]

    def cancel(self) -> dict[str, Any]:
        ev = self._cancel
        in_flight = bool(self._thread is not None and self._thread.is_alive())
        if ev is not None:
            ev.set()
        return {"ok": True, "cancelled": in_flight}

    def rate(self, body: dict[str, Any]) -> dict[str, Any]:
        oid = int(body["option_id"])
        if self.store.suggestions.get_option(oid) is None:
            raise KeyError(f"opção {oid} não encontrada")
        if "rating" in body:
            self.store.suggestions.set_rating(oid, body["rating"], body.get("reason"))
        if "used" in body:
            self.store.suggestions.set_used(oid, bool(body["used"]))
        row = self.store.suggestions.get_option(oid) or {}
        self.bus.publish("suggest.rated", {"option_id": oid, "suggestion_id": row.get("suggestion_id"),
                                           "rating": row.get("rating"), "reason": row.get("reason"), "used": bool(row.get("used"))})
        return {"ok": True, "option": dict(row)}

    def set_goal(self, goal: str) -> dict[str, Any]:
        with self._lock:
            mid = self._meeting_id
        if mid is None:
            raise ValueError("nenhuma gravação ativa")
        self.store.meetings.set_goal(mid, goal)
        return {"ok": True, "meeting_id": mid, "goal": goal.strip() or None}

    def snapshot(self, meeting_id: int) -> dict[str, Any]:
        vis, en, tip = screen_capture.screen_availability(self.store, self.platform)
        consent_needed, provider_label = screen_capture.needs_screen_consent(self.store)
        screens = self.store.suggestions.screens_for_meeting(meeting_id)
        opts_by_sug = self.store.suggestions.options_for_meeting(meeting_id)
        items: list[dict[str, Any]] = []
        for s in self.store.suggestions.list_for_meeting(meeting_id)[-10:]:
            sid = int(s["id"])
            scr = screens.get(sid)
            thumb = scr.get("thumb") if scr else None
            scr_out = ({"status": scr.get("status"), "source": scr.get("source"), "app": scr.get("app"),
                        "thumb_b64": base64.b64encode(thumb).decode("ascii") if thumb else None}
                       if scr else None)
            opts = [{**dict(o), "screen": bool(o.get("screen")),
                     "facts": json.loads(str(o.get("facts_json") or "[]")) if o.get("facts_json") else []}
                    for o in opts_by_sug.get(sid, ())]
            items.append({"id": sid, "t_ms": s["t_ms"], "mode": s["mode"], "thread_summary": s.get("thread_summary"),
                          "status": s["status"], "error": s.get("error"), "screen_summary": s.get("screen_summary"),
                          "screen": scr_out, "options": opts})
        return {
            "active": self._active, "enabled": bool(self.store.get(SPECS["suggest.enabled"])),
            "in_flight": bool(self._thread is not None and self._thread.is_alive()),
            "budget_stopped": self._budget_stopped, "name_hint": self._monotonic() < self._name_hint_until,
            "screen_visible": vis, "screen_enabled": en, "screen_tip": tip,
            "screen_consent_needed": consent_needed, "screen_provider": provider_label,
            "screen_source": self._screen_source or str(self.store.get(SPECS["suggest.screen_source"])),
            "dossier_chars": len(self._dossier or ""), "streaming_options": list(self._stream_opts),
            "items": items,
        }
