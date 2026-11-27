"""Atalhos globais (`platform.hotkeys()`) e polling do mudo do microfone no serviço local (Lote W1.3, sem Qt)."""
from __future__ import annotations

import functools
import threading
from contextlib import suppress
from typing import TYPE_CHECKING, Any

from ..log import get_logger
from ..model import AppState

if TYPE_CHECKING:
    from .runtime import ServiceRuntime

log = get_logger("service.hotkeys")

HOTKEY_ACTIONS = ("start", "pause", "stop", "mark", "mute", "history", "suggest", "suggest_screen")
MUTE_POLL_S = 2.0


class HotkeysController:
    """Registra atalhos globais via `Platform.hotkeys()` e espelha alterações externas de mudo do microfone."""

    def __init__(self, runtime: ServiceRuntime, *, mute_poll_s: float = MUTE_POLL_S) -> None:
        self._rt = runtime
        self.mute_poll_s = mute_poll_s
        self._lock = threading.RLock()
        self._enabled = False
        self._errors: dict[str, str] = {}
        self._mute_stop = threading.Event()
        self._mute_thread: threading.Thread | None = None
        self._mute_skip = 0
        self._dispatch_inline = False

    @property
    def errors(self) -> dict[str, str]:
        with self._lock:
            return dict(self._errors)

    def start(self) -> dict[str, str]:
        with self._lock:
            self._enabled = True
        return self.register()

    def reload(self) -> dict[str, str]:
        with self._lock:
            if not self._enabled:
                return {}
        return self.register()

    def register(self) -> dict[str, str]:
        hk_fn = getattr(self._rt.platform, "hotkeys", None)
        if not callable(hk_fn):
            with self._lock:
                self._errors.clear()
            return {}
        hk: Any = hk_fn()
        hk.unregister_all()
        errors: dict[str, str] = {}
        for action in HOTKEY_ACTIONS:
            combo = str(self._rt.store.get_setting(f"hotkeys.{action}") or "").strip()
            if not combo:
                continue
            if not hk.register(combo, functools.partial(self._on_trigger, action)):
                errors[combo] = str(hk.errors().get(combo, "falhou"))
        with self._lock:
            self._errors = errors
        if errors:
            log.warning("serviço: %d atalho(s) não registrado(s)", len(errors))
            detail = "; ".join(f"{combo} ({reason})" for combo, reason in errors.items())
            self._rt.bus.publish("toast", {"kind": "error", "text": f"Atalhos que não registraram: {detail}"})
        return dict(errors)

    def _on_trigger(self, action: str) -> None:
        if self._dispatch_inline:
            self.dispatch_action(action)
            return
        threading.Thread(target=self._run_action, args=(action,), name=f"service-hk-{action}", daemon=True).start()

    def _run_action(self, action: str) -> None:
        try:
            self.dispatch_action(action)
        except Exception as e:
            log.warning("serviço: atalho %s falhou (%s)", action, type(e).__name__)
        finally:
            self._rt.store.close_thread()

    def dispatch_action(self, action: str) -> None:
        log.debug("serviço: atalho %s", action)
        if action == "start":
            self._dispatch_start()
            return
        if action == "history":
            self._rt.bus.publish("hotkey.action", {"action": "history", "section": "meetings", "focus_search": True})
            return
        if action in ("suggest", "suggest_screen"):
            self._dispatch_suggest(action)
            return
        if self._rt.state not in (AppState.RECORDING, AppState.PAUSED):
            return
        if action == "pause":
            self._rt.toggle_pause()
        elif action == "stop":
            self._rt.stop_recording()
        elif action == "mute":
            self._rt.toggle_mute()
        elif action == "mark":
            self._rt.add_marker("")
            self._rt.bus.publish("toast", {"kind": "info", "text": "Marcador adicionado à gravação."})

    def _dispatch_start(self) -> None:
        """CP6: o atalho nunca inicia gravação sozinho — só traz o pré-voo à vista (com chamada pendente, pré-preenchido)."""
        if self._rt.state == AppState.IDLE:
            pending = self._rt.calls.first_pending()
            if pending is not None:
                self._rt.calls.record_call(pending.exe, via="atalho")
                return
        self._rt.bus.publish("hotkey.action", {"action": "start", "section": "preflight"})

    def _dispatch_suggest(self, action: str) -> None:
        if self._rt.state not in (AppState.RECORDING, AppState.PAUSED):
            self._rt.bus.publish("toast", {"kind": "info", "text": "Sugestões ao vivo só funcionam durante uma gravação."})
            return
        try:
            res = self._rt.live.suggest.request({"mode": "fala", "screen": action == "suggest_screen"})
        except ValueError as e:
            self._rt.bus.publish("toast", {"kind": "info", "text": str(e)})
            return
        if res.get("needs_consent"):
            self._rt.bus.publish("hotkey.action", {"action": action, "open_drawer": True, "needs_consent": True})
        elif res.get("ok"):
            self._rt.bus.publish("hotkey.action", {"action": action, "open_drawer": True})

    # ---------------------------------------------------------------- mudo do sistema
    def skip_next_mute_read(self) -> None:
        """A-18: ignora a primeira leitura logo após trocar o microfone (pode refletir o endpoint anterior)."""
        with self._lock:
            self._mute_skip = 1

    def start_mute_poller(self) -> None:
        with self._lock:
            self._mute_skip = 0
            if self._mute_thread is not None and self._mute_thread.is_alive():
                return
            self._mute_stop.clear()
            self._mute_thread = threading.Thread(target=self._mute_loop, name="service-mute-poll", daemon=True)
            self._mute_thread.start()

    def stop_mute_poller(self) -> None:
        with self._lock:
            t, self._mute_thread = self._mute_thread, None
            self._mute_stop.set()
        if t is not None and t.is_alive():
            t.join(timeout=0.5)

    def _mute_loop(self) -> None:
        while not self._mute_stop.wait(self.mute_poll_s):
            mute_fn = getattr(self._rt.platform, "mic_mute", None)
            if not callable(mute_fn):
                return
            os_muted = None
            with suppress(Exception):
                ctl: Any = mute_fn()
                os_muted = ctl.get()
            with self._lock:
                if self._mute_skip > 0:
                    self._mute_skip -= 1
                    continue
            if os_muted is not None:
                self._rt.sync_system_mute(bool(os_muted))

    def shutdown(self) -> None:
        self.stop_mute_poller()
        with self._lock:
            self._enabled = False
        hk_fn = getattr(self._rt.platform, "hotkeys", None)
        if callable(hk_fn):
            with suppress(Exception):
                hk: Any = hk_fn()
                hk.stop()
