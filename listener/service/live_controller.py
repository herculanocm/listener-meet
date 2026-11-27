"""Orquestração do ao vivo (`--live`) e do resumo parcial periódico no serviço local (Lote W1.1, sem Qt)."""
from __future__ import annotations

import functools
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from typing import TYPE_CHECKING, Any

from ..capture.clock import SessionClock
from ..config.defaults import SPECS
from ..log import get_logger
from ..model import EventType
from ..platform.common import process
from .suggest_controller import SuggestController

if TYPE_CHECKING:
    from ..capture.recorder import Recorder
    from ..platform.base import Platform
    from ..store import Store
    from .events import EventBus

log = get_logger("service.live")

LIVE_RETRIES = 1
LIVE_CLOSE_GRACE_S = 10.0
LIVE_EOF_GRACE_S = 8.0
PARTIAL_TICK_S = 15.0
PARTIAL_QUIT_WAIT_S = 2.5
LIVE_MODELS_MISSING = "modelos do ao vivo ausentes: prepare nas Configurações (Ao vivo)"
LIVE_STOPPED_TEXT = "A legenda ao vivo parou; a gravação continua normalmente."


class LiveController:
    """Ciclo de vida do filho `--live`, resumo parcial e coordenação com `SuggestController`."""

    def __init__(self, store: Store, platform: Platform, bus: EventBus, *,
                 monotonic: Callable[[], float] = time.monotonic) -> None:
        self.store, self.platform, self.bus, self._monotonic = store, platform, bus, monotonic
        self._lock = threading.RLock()
        self.partial_provider: Any = None
        self._closing = False
        self._bg_threads: set[threading.Thread] = set()
        self._meeting_id: int | None = None
        self._recorder: Recorder | None = None
        self._live: Any = None
        self._live_hello: Any = None
        self._live_status = "off"
        self._live_names_status = ""
        self._live_retries = 0
        self._live_error: dict[str, Any] | None = None
        self._live_models_warned = False
        self._partial_auto = False
        self._partial_last_at = 0.0
        self._partial_tick_at = 0.0
        self._partial_last_caption = 0
        self._partial_backlog = False
        self._partial_status: dict[str, Any] = {"state": "idle", "meeting_id": None}
        self._partial_cancel: threading.Event | None = None
        self._partial_thread: threading.Thread | None = None
        self._budget_stopped: str | None = None
        self.suggest = SuggestController(store, platform, bus, spawn_bg=self._spawn_bg,
                                         on_budget=self._trip_shared_budget, monotonic=monotonic)

    def has_live_child(self) -> bool:
        with self._lock:
            return self._live is not None

    def _spawn_bg(self, name: str, fn: Callable[[], None]) -> threading.Thread:
        holder: list[threading.Thread] = []

        def target() -> None:
            try:
                fn()
            finally:
                with suppress(Exception):
                    self.store.close_thread()
                with self._lock:
                    if holder:
                        self._bg_threads.discard(holder[0])

        t = threading.Thread(target=target, name=name, daemon=True)
        holder.append(t)
        with self._lock:
            self._bg_threads.add(t)
        t.start()
        return t

    def start_for_session(self, rec: Recorder, meeting_id: int, *, live_enabled: bool, live_names: bool,
                          partial_enabled: bool, suggest_enabled: bool) -> None:
        from ..live.client import live_models_dir, models_ready
        from ..live.protocol import Hello
        from ..llm import partial_task
        from ..llm.suggest_compact import first_name

        with self._lock:
            old, self._live = self._live, None
            if old is not None:
                old.on_message = lambda _msg: None
            self._meeting_id, self._recorder = meeting_id, rec
            self._live_status, self._live_names_status, self._live_retries, self._live_error = "off", "", 0, None
            self._live_hello = None
            self._partial_auto, self._partial_backlog, self._budget_stopped = partial_enabled, False, None
            self._partial_last_at = self._partial_tick_at = self._monotonic()
            self._partial_status = {"state": "idle", "meeting_id": meeting_id}
        me = self.store.get_me()
        me_id = int(me["id"]) if me else None
        me_first = first_name(str(me["name"])) if me else ""
        self.suggest.reset(rec, meeting_id, active=suggest_enabled, me_id=me_id, me_first=me_first)
        try:
            self._partial_last_caption = partial_task.partial_state(self.store, meeting_id)[1]
        except Exception:
            self._partial_last_caption = 0
        if live_enabled:
            model = self.store.get(SPECS["live.model"])
            models_dir = live_models_dir(self.store.get_setting("pipeline.models_dir"))
            if not models_ready(models_dir, model):
                log.warning("gravação %s sem ao vivo: modelos ausentes", meeting_id)
                if not self._live_models_warned:
                    self._live_models_warned = True
                    self.bus.publish("toast", {"kind": "warning", "text": LIVE_MODELS_MISSING})
                self._set_live_status("unavailable", reason="models")
            else:
                t0 = rec.clock.t0_perf if isinstance(rec.clock, SessionClock) else time.perf_counter() - rec.clock.rel()
                self._live_hello = Hello(t0, names=bool(live_names), model=model, threads=self.store.get(SPECS["live.threads"]),
                                         eof_grace_s=LIVE_EOF_GRACE_S, partial=partial_enabled)
                self._spawn_live(rec)
        else:
            self._set_live_status("off")

    def _spawn_live(self, rec: Recorder) -> bool:
        from ..live.client import LiveClient

        hello = self._live_hello
        if hello is None:
            return False
        argv = process.live_command(self.store.base_dir, rec.meeting_id)
        client = LiveClient(self.platform.spawn_child, argv, process.live_env(hello.threads), hello, lambda _m: None,
                            meeting_id=rec.meeting_id)
        client.on_message = functools.partial(self._on_live_message, client)
        self._live_error = None
        with self._lock:
            self._live = client
        try:
            client.start()
        except Exception as e:
            with self._lock:
                if self._live is client:
                    self._live = None
            log.warning("ao vivo da gravação %s não iniciou (%s)", rec.meeting_id, type(e).__name__)
            self.bus.publish("toast", {"kind": "error", "text": f"A legenda ao vivo não iniciou: {type(e).__name__}"})
            self._set_live_status("unavailable", reason=type(e).__name__)
            return False
        rec.set_live_tap(client.tap)
        self._set_live_status("starting")
        return True

    def _set_live_status(self, state: str, **details: Any) -> None:
        with self._lock:
            self._live_status = state
            mid = self._meeting_id
        self.suggest.set_live_state(state)
        self.bus.publish("live.state", {"meeting_id": mid, "state": state, **details})

    def _on_live_message(self, client: object, msg: object) -> None:
        from ..live.client import EXIT
        from ..live.protocol import BYE, CAPTION, CPU, ERROR, READY, STATE

        if not isinstance(msg, dict):
            return
        with self._lock:
            if client is not self._live:
                return
            mid = self._meeting_id
        kind = msg.get("type")
        if kind == READY:
            self._set_live_status("live", model=msg.get("model"), names=msg.get("names"))
        elif kind == CAPTION:
            self.bus.publish("live.caption", {"meeting_id": mid, **{k: v for k, v in msg.items() if k != "type"}})
            self.suggest.on_caption(mid, msg)
        elif kind == STATE:
            self._handle_state_msg(mid, msg)
        elif kind == CPU:
            self._record_live_cpu(msg)
        elif kind == ERROR:
            self._live_error = msg
        elif kind == BYE:
            log.info("ao vivo encerrado: %s", {k: v for k, v in msg.items() if k != "type"})
        elif kind == EXIT:
            self._on_live_exit(msg)

    def _handle_state_msg(self, mid: int | None, msg: dict[str, Any]) -> None:
        state = str(msg.get("state") or "")
        details = {k: v for k, v in msg.items() if k not in ("type", "state")}
        if state in ("names_ready", "names_unavailable"):
            self._live_names_status = "ok" if state == "names_ready" else str(msg.get("reason") or "indisponível")
            self.bus.publish("live.state", {"meeting_id": mid, "state": state, **details})
        else:
            self._set_live_status(state, **details)

    def _record_live_cpu(self, msg: dict[str, Any]) -> None:
        with self._lock:
            rec, client = self._recorder, self._live
        if rec is None or client is None or client.meeting_id != rec.meeting_id:
            return
        with suppress(Exception):
            self.store.add_event(rec.meeting_id, round(rec.elapsed() * 1000), EventType.LIVE_CPU,
                                 {"app_pct": msg.get("app_pct"), "live_pct": msg.get("live_pct")})

    def _on_live_exit(self, msg: dict[str, Any]) -> None:
        with self._lock:
            client, self._live = self._live, None
            rec = self._recorder
        try:
            if msg.get("expected"):
                self._set_live_status("stopped")
                return
            if rec is not None:
                rec.set_live_tap(None)
            perm = self._live_error is not None and self._live_error.get("retry") is False
            recording = rec is not None and client is not None and rec.meeting_id == client.meeting_id
            log.warning("ao vivo caiu (código %s)", msg.get("code"))
            if recording and rec is not None and not perm and self._live_retries < LIVE_RETRIES:
                self._live_retries += 1
                self._set_live_status("restarting", code=msg.get("code"))
                if self._spawn_live(rec):
                    return
            reason = str((self._live_error or {}).get("message") or "")
            self._set_live_status("crashed", code=msg.get("code"), reason=reason)
            if recording:
                self.bus.publish("toast", {"kind": "error", "text": LIVE_STOPPED_TEXT + (f"\n{reason}" if reason else "")})
        finally:
            with suppress(Exception):
                self.store.close_thread()

    def stop(self, rec: Recorder, *, cancel: bool = False, detach: bool = False) -> None:
        rec.set_live_tap(None)
        if (cancel or detach) and self._partial_cancel is not None:
            self._partial_cancel.set()
        self.suggest.on_stop(cancel=cancel, detach=detach)
        with self._lock:
            client = self._live
            if cancel or detach:
                self._live = None
            self._recorder = None
            if cancel:
                self._meeting_id = None
        if client is not None:
            if detach:
                client.on_message = lambda _m: None
            if cancel:
                client.terminate()
                self._set_live_status("stopped")
            else:
                client.close(LIVE_CLOSE_GRACE_S)
                self._set_live_status("stopping")

    # ---------------------------------------------------------------- resumo parcial
    def tick_partial(self, meeting_id: int) -> None:
        with self._lock:
            if (self._closing or self._meeting_id != meeting_id or self._recorder is None
                    or not self._partial_auto or self._budget_stopped
                    or (self._partial_thread is not None and self._partial_thread.is_alive())):
                return
            now = self._monotonic()
            if now - self._partial_tick_at < PARTIAL_TICK_S:
                return
            self._partial_tick_at = now
        try:
            interval = int(self.store.get(SPECS["live.summary_interval_min"]))
        except Exception:
            return
        if self._partial_backlog:
            self._partial_last_at = now
        elif interval <= 0 or now - self._partial_last_at < interval * 60:
            return
        else:
            due = self._partial_last_at + interval * 60
            self._partial_last_at = due if now - due < interval * 60 else now
        with suppress(Exception):
            self.request_partial(manual=False)

    def _set_partial(self, meeting_id: int | None, state: str, **extra: Any) -> None:
        st = {"meeting_id": meeting_id, "state": state, **extra}
        self._partial_status = st
        self.bus.publish("partial.state", st)

    def request_partial(self, *, manual: bool = True) -> dict[str, Any]:
        from ..llm import partial_task

        with self._lock:
            mid, rec = self._meeting_id, self._recorder
            if mid is None or rec is None:
                raise ValueError("o resumo parcial só roda durante a gravação")
            if self._budget_stopped:
                return {"ok": False, "state": "stopped", "message": self._budget_stopped}
            if self._partial_thread is not None and self._partial_thread.is_alive():
                return {"ok": False, "state": "running", "message": "o resumo parcial já está sendo atualizado"}
            if manual:
                self._partial_last_at = self._monotonic()
            self._partial_backlog = False
        if self.store.captions.last_id(mid) <= self._partial_last_caption:
            msg = "nada novo desde o último resumo parcial"
            if manual:
                self._set_partial(mid, "idle", message=msg)
            return {"ok": False, "state": "idle", "message": msg}
        if self.partial_provider is None and self.store.providers.active_with_key("llm") is None:
            self._set_partial(mid, "error", message=partial_task.NO_PROVIDER)
            return {"ok": False, "state": "error", "message": partial_task.NO_PROVIDER}
        cancel = threading.Event()
        self._partial_cancel = cancel
        self._set_partial(mid, "running")
        self._partial_thread = self._spawn_bg("service-partial", lambda: self._run_partial_bg(mid, cancel, manual))
        return {"ok": True, "state": "running", "meeting_id": mid, "message": "atualizando o resumo parcial…"}

    def _run_partial_bg(self, mid: int, cancel: threading.Event, manual: bool) -> None:
        from ..llm import partial_task

        try:
            res = partial_task.run_partial(self.store, mid, provider=self.partial_provider, cancelled=cancel.is_set, manual=manual)
        except Exception as e:
            self._set_partial(mid, "error", message=type(e).__name__)
            return
        finally:
            with self._lock:
                self._partial_thread = None
        self._handle_partial_result(mid, res)

    def _handle_partial_result(self, mid: int, res: Any) -> None:
        from ..llm import partial_task

        if res.outcome == partial_task.Outcome.DONE:
            if mid == self._meeting_id:
                self._partial_last_caption = max(self._partial_last_caption, res.last_caption_id)
                self._partial_backlog = res.left > 0
            row = self.store.summaries.get(res.summary_id) if res.summary_id is not None else None
            text = self.store.summaries.display_text(row) if row else ""
            self._set_partial(mid, "stopped" if self._budget_stopped else "done", summary_id=res.summary_id,
                              t_until_ms=res.t_until_ms, left=res.left, message=self._budget_stopped)
            self.bus.publish("partial.updated", {"meeting_id": mid, "summary_id": res.summary_id,
                                                 "t_until_ms": res.t_until_ms, "text": text, "left": res.left})
        elif res.outcome == partial_task.Outcome.BUDGET:
            self._trip_shared_budget(mid, res.error or partial_task.budget_text(res.spent_usd, res.limit_usd))
        elif res.outcome == partial_task.Outcome.NOTHING:
            self._set_partial(mid, "idle", message="nada novo desde o último resumo parcial")
        else:
            self._set_partial(mid, "error", message=res.error or str(res.outcome))

    def _trip_shared_budget(self, mid: int, text: str) -> None:
        with self._lock:
            self._budget_stopped = text
        self.suggest.set_budget_stopped(text)
        self._set_partial(mid, "stopped", message=text)
        self.bus.publish("suggest.state", {"meeting_id": mid, "budget_stopped": text})
        self.bus.publish("toast", {"kind": "warning", "text": text[:1].upper() + text[1:] + "."})

    def snapshot(self, meeting_id: int) -> dict[str, Any]:
        m = self.store.get_meeting(meeting_id) or {}
        return {
            "live_status": self._live_status,
            "live_names_status": self._live_names_status,
            "goal": m.get("goal") or "",
            "partial_status": dict(self._partial_status),
            "suggest": self.suggest.snapshot(meeting_id),
        }

    def shutdown(self) -> None:
        self._closing = True
        if self._partial_cancel is not None:
            self._partial_cancel.set()
        self.suggest.mark_closing()
        with self._lock:
            client, self._live, self._recorder = self._live, None, None
            threads = list(self._bg_threads)
        if client is not None:
            client.on_message = lambda _m: None
            client.close(LIVE_CLOSE_GRACE_S)
            client.join(timeout=1.0)
        deadline = time.monotonic() + PARTIAL_QUIT_WAIT_S
        for t in threads:
            if t.is_alive():
                t.join(max(0.05, deadline - time.monotonic()))
