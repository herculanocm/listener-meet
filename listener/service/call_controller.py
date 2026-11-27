"""Detecção de chamada ativa sem gravação no serviço local (F5.7 / Lote W1.3, 100 % sem Qt)."""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from ..detect import call_config as cfg
from ..detect.call_rules import (MODE_ARMING, MODE_IDLE, MODE_STOPPED, CallRules, ClosePrompt, EpisodeEnded, Event,
                                 Params, Pending, Prompt)
from ..log import get_logger
from ..platform.base import KIND_BROWSER, AudioActivity, MicWatch

if TYPE_CHECKING:
    from .runtime import ServiceRuntime

log = get_logger("service.calls")

OFF_NOTICE = "Aviso de reunião desligado para o {label}. Para religar: Configurações, Idioma e avisos."
PROMPT_TTL_S = 20.0


@dataclass(frozen=True, slots=True)
class SensorIntervals:
    """Tempos de leitura do sensor em segundos."""
    stopped: float = 10.0
    idle: float = 20.0
    arming: float = 2.0
    poll: float = 5.0
    slice: float = 1.0
    backoff: float = 2.0
    backoff_max: float = 60.0
    degrade_after: int = 3
    slow_ms: float = 100.0


SENSOR_INTERVALS = SensorIntervals()


def backoff_s(failures: int, iv: SensorIntervals = SENSOR_INTERVALS) -> float:
    return min(iv.backoff_max, iv.backoff * 2 ** max(0, failures - 1))


def delay_for(mode: str, has_watch: bool, failures: int, iv: SensorIntervals = SENSOR_INTERVALS) -> tuple[float, bool]:
    if mode == MODE_STOPPED:
        return iv.stopped, False
    if 0 < failures < iv.degrade_after:
        return backoff_s(failures, iv), False
    if mode == MODE_ARMING:
        return iv.arming, False
    if mode == MODE_IDLE and has_watch:
        return iv.idle, True
    return iv.poll, False


class CallController:
    """Sensor em thread própria (`threading.Thread`) + máquina `CallRules` + respostas via REST/atalho."""

    def __init__(self, runtime: ServiceRuntime, *, intervals: SensorIntervals = SENSOR_INTERVALS,
                 prompt_ttl_s: float = PROMPT_TTL_S, clock: Callable[[], float] = time.monotonic) -> None:
        self._rt, self.iv, self.prompt_ttl_s, self._clock = runtime, intervals, prompt_ttl_s, clock
        self._lock = threading.RLock()
        watched_fn = getattr(runtime.platform, "watched_apps", None)
        self._watched = tuple(watched_fn()) if callable(watched_fn) else ()
        self.rules = CallRules(self._watched)
        self._params, self._params_loaded = Params(), False
        self._active_prompt: dict[str, Any] | None = None
        self._prompt_timer: threading.Timer | None = None
        self._exes: dict[str, str] = {}
        self._pids: dict[str, int] = {}
        self._recent: dict[str, float] = {}
        self._last_reading: AudioActivity | None = None
        self._started, self._busy, self._requested = False, False, False
        self._mode = MODE_STOPPED
        self._titles: frozenset[str] = frozenset()
        self._wake, self._halted = threading.Event(), threading.Event()
        self._watch: MicWatch | None = None
        self._thread: threading.Thread | None = None
        self.failures, self._retry_at, self.reads = 0, 0.0, 0

    def start(self) -> None:
        with self._lock:
            if self._started:
                return
            self._started = True
            self._halted.clear()
            self._wake.clear()
            self._load_params_locked()
            self._push_mode_locked()
            self._thread = threading.Thread(target=self._sensor_loop, name="service-call-sensor", daemon=True)
            self._thread.start()

    def reload(self) -> None:
        published: list[tuple[str, dict[str, Any]]] = []
        with self._lock:
            self._load_params_locked()
            if not self._params.enabled:
                published.extend(self._step_locked(None, self._clock()))
            self._push_mode_locked()
        self._publish_all(published)

    def _load_params_locked(self) -> None:
        raw = cfg.read_raw(self._rt.store.get_setting)
        self._params = cfg.params_from(cfg.values_from(raw), self._watched)
        self._params_loaded = True
        self._titles = (frozenset() if not self._params.enabled else frozenset(
            w.exe.lower() for w in self._watched if w.kind == KIND_BROWSER and w.exe.lower() not in self._params.off))

    def on_busy_changed(self, busy: bool) -> None:
        published: list[tuple[str, dict[str, Any]]] = []
        with self._lock:
            self._busy = busy
            if not self._params_loaded:
                self._load_params_locked()
            published.extend(self._step_locked(self._last_reading if busy else None, self._clock()))
            self._push_mode_locked()
            if not busy and self._started and self._params.enabled:
                self._requested = True
                self._wake.set()
        self._publish_all(published)

    def feed_reading(self, reading: AudioActivity | None, now: float | None = None) -> list[Event]:
        published: list[tuple[str, dict[str, Any]]] = []
        events: list[Event] = []
        with self._lock:
            if not self._params_loaded:
                self._load_params_locked()
            if reading is not None:
                for app in reading.apps:
                    low = app.exe.lower()
                    self._exes[low] = app.exe
                    if app.pid:
                        self._pids[low] = app.pid
                self._last_reading = reading
            if not (self._busy and reading is None):
                ts = self._clock() if now is None else now
                events = self.rules.step(reading, ts, self._busy, False, self._params)
                published.extend(self._consume_events_locked(events, ts))
            self._push_mode_locked()
        self._publish_all(published)
        return events

    def _step_locked(self, reading: AudioActivity | None, ts: float) -> list[tuple[str, dict[str, Any]]]:
        return self._consume_events_locked(self.rules.step(reading, ts, self._busy, False, self._params), ts)

    def _consume_events_locked(self, events: list[Event], ts: float) -> list[tuple[str, dict[str, Any]]]:
        out: list[tuple[str, dict[str, Any]]] = []
        for ev in events:
            if isinstance(ev, Prompt):
                self._cancel_timer_locked()
                prompt = {"exe": ev.exe, "label": ev.label, "rule": ev.rule, "seconds": ev.seconds, "reminder": ev.reminder,
                          "off_label": cfg.label_for(self._watched, self._exes.get(ev.exe, ev.exe))}
                self._active_prompt = prompt
                self._recent[ev.exe] = ts
                self._prompt_timer = threading.Timer(self.prompt_ttl_s, self._on_prompt_expired, args=(ev.exe,))
                self._prompt_timer.daemon = True
                self._prompt_timer.start()
                log.info("chamada sem gravação: %s (pid %d), regra %s, %d s", ev.exe, self._pids.get(ev.exe, 0), ev.rule, ev.seconds)
                out.append(("call.detected", dict(prompt)))
            elif isinstance(ev, ClosePrompt):
                if self._active_prompt and self._active_prompt["exe"] == ev.exe:
                    self._clear_prompt_locked()
                    out.append(("call.dismissed", {"exe": ev.exe, "reason": ev.reason}))
            elif isinstance(ev, EpisodeEnded):
                log.info("chamada encerrada: %s (pid %d), %.1f min, %s", ev.exe, self._pids.pop(ev.exe, 0),
                         ev.seconds / 60, ev.outcome)
        return out

    def _on_prompt_expired(self, exe: str) -> None:
        with self._lock:
            if not self._active_prompt or self._active_prompt["exe"] != exe:
                return
            self._active_prompt, self._prompt_timer = None, None
            self.rules.expired(exe, self._clock())
            self._push_mode_locked()
        self._rt.bus.publish("call.dismissed", {"exe": exe, "reason": "expired"})
        self._rt.store.close_thread()

    def _cancel_timer_locked(self) -> None:
        t, self._prompt_timer = self._prompt_timer, None
        if t is not None:
            t.cancel()

    def _clear_prompt_locked(self) -> None:
        self._cancel_timer_locked()
        self._active_prompt = None

    def _push_mode_locked(self) -> None:
        if self._busy or not self._params.enabled:
            mode = MODE_STOPPED
        else:
            raw = self.rules.mode()
            mode = MODE_IDLE if raw == MODE_STOPPED else raw
        if mode != self._mode:
            self._mode = mode
            self._wake.set()

    def _publish_all(self, events: list[tuple[str, dict[str, Any]]]) -> None:
        for ev_name, payload in events:
            self._rt.bus.publish(ev_name, payload)

    # ---------------------------------------------------------------- estado & respostas REST / atalho
    def snapshot(self) -> dict[str, Any] | None:
        with self._lock:
            return dict(self._active_prompt) if self._active_prompt is not None else None

    def first_pending(self) -> Pending | None:
        with self._lock:
            if not self._params_loaded:
                self._load_params_locked()
            pending = self.rules.pending() if self._params.enabled else ()
            if not pending:
                return None
            cur_exe = self._active_prompt["exe"] if self._active_prompt else ""
            return next((p for p in pending if p.exe == cur_exe),
                        max(pending, key=lambda p: self._recent.get(p.exe, 0.0)))

    def pending_list(self) -> list[dict[str, str]]:
        with self._lock:
            return [{"exe": p.exe, "label": p.label, "off_label": cfg.label_for(self._watched, self._exes.get(p.exe, p.exe))}
                    for p in self.rules.pending()]

    def _resolve_exe_locked(self, exe: str | None) -> str:
        if exe and exe.strip():
            return exe.strip().lower()
        if self._active_prompt is not None:
            return str(self._active_prompt["exe"])
        first = self.first_pending()
        if first is not None:
            return first.exe
        raise ValueError("nenhuma chamada pendente")

    def dismiss(self, exe: str | None = None) -> dict[str, Any]:
        with self._lock:
            low = self._resolve_exe_locked(exe)
            self.rules.dismiss(low)
            if self._active_prompt and self._active_prompt["exe"] == low:
                self._clear_prompt_locked()
            self._push_mode_locked()
        self._rt.bus.publish("call.dismissed", {"exe": low, "reason": "dismissed"})
        return {"ok": True, "exe": low}

    def ignore_app(self, exe: str | None = None) -> dict[str, Any]:
        with self._lock:
            low = self._resolve_exe_locked(exe)
            raw_exe = self._exes.get(low, exe or low)
            off = cfg.names(self._rt.store.get_setting(cfg.OFF))
            new_off = cfg.join((*off, *cfg.silence_names(self._watched, raw_exe)))
            self._rt.store.set_setting(cfg.OFF, new_off)
            self.rules.dismiss(low)
            if self._active_prompt and self._active_prompt["exe"] == low:
                self._clear_prompt_locked()
            off_label = cfg.label_for(self._watched, raw_exe)
            self._load_params_locked()
            self._push_mode_locked()
        log.info("aviso de reunião desligado para %s", low)
        self._rt.bus.publish("call.dismissed", {"exe": low, "reason": "ignored"})
        self._rt.bus.publish("settings.changed", {"keys": [cfg.OFF]})
        self._rt.bus.publish("toast", {"kind": "info", "text": OFF_NOTICE.format(label=off_label)})
        return {"ok": True, "exe": low, "off_label": off_label, "detect_off": new_off}

    def record_call(self, exe: str | None = None, *, via: str = "aviso") -> dict[str, Any]:
        """CP6: abre o pré-voo já apontando para a chamada pendente; nunca inicia gravação sozinho."""
        with self._lock:
            low = self._resolve_exe_locked(exe)
            raw_exe = self._exes.get(low, exe or low)
            label = (str(self._active_prompt["label"]) if self._active_prompt and self._active_prompt["exe"] == low
                     else cfg.label_for(self._watched, raw_exe))
            self.rules.record(low)
            if self._active_prompt and self._active_prompt["exe"] == low:
                self._clear_prompt_locked()
            self._push_mode_locked()
        self._rt.bus.publish("call.dismissed", {"exe": low, "reason": "recording"})
        self._rt.bus.publish("hotkey.action", {"action": "start", "section": "preflight",
                                               "source_exe": raw_exe, "source_label": label, "via": via})
        return {"ok": True, "exe": low, "source_exe": raw_exe, "label": label}

    # ---------------------------------------------------------------- sensor em thread pura
    def _sensor_loop(self) -> None:
        with suppress(Exception):
            self._watch = self._rt.platform.mic_watch()
        try:
            while not self._halted.is_set():
                self._sensor_turn()
        finally:
            watch, self._watch = self._watch, None
            if watch is not None:
                with suppress(Exception):
                    watch.close()
            with suppress(Exception):
                self._rt.platform.close_audio_activity()
            self._rt.store.close_thread()

    def _sensor_turn(self) -> None:
        try:
            delay, on_watch = delay_for(self._mode, self._watch is not None, self.failures, self.iv)
            self._sleep_sensor(delay, on_watch)
            if self._halted.is_set():
                return
            with self._lock:
                asked, self._requested = self._requested, False
                stopped = self._mode == MODE_STOPPED
            if asked or not stopped:
                activity = self._read_activity()
                self.reads += 1
                self.feed_reading(activity)
        except Exception as e:
            log.debug("sensor de chamada: volta falhou (%s)", type(e).__name__)
            self._halted.wait(self.iv.arming)

    def _sleep_sensor(self, seconds: float, on_watch: bool) -> None:
        watch = self._watch
        if on_watch and watch is not None:
            end = time.monotonic() + seconds
            while not self._wake.is_set() and (left := end - time.monotonic()) > 0:
                try:
                    if watch.wait(min(self.iv.slice, left)):
                        break
                except Exception as e:
                    log.debug("sensor de chamada: watch falhou (%s)", type(e).__name__)
                    self._watch = None
                    with suppress(Exception):
                        watch.close()
                    break
        else:
            self._wake.wait(seconds)
        self._wake.clear()

    def _read_activity(self) -> AudioActivity | None:
        now = time.monotonic()
        if self.failures < self.iv.degrade_after or now >= self._retry_at:
            try:
                act = self._rt.platform.audio_activity(self._titles)
            except Exception as e:
                self.failures += 1
                self._retry_at = now + backoff_s(self.failures, self.iv)
                if self.failures == self.iv.degrade_after:
                    log.warning("sensor de chamada: %d leituras seguidas falharam (%s); modo indicador",
                                self.failures, type(e).__name__)
            else:
                if self.failures >= self.iv.degrade_after:
                    log.info("sensor de chamada: leituras voltaram após %d falha(s)", self.failures)
                self.failures = 0
                return act
        if self.failures >= self.iv.degrade_after:
            with suppress(Exception):
                return self._rt.platform.audio_activity(frozenset(), degraded=True)
        return None

    def shutdown(self) -> None:
        with self._lock:
            self._cancel_timer_locked()
            t, self._thread, watch = self._thread, None, self._watch
        self._halted.set()
        self._wake.set()
        if watch is not None:
            with suppress(Exception):
                watch.cancel()
        if t is not None and t.is_alive():
            t.join(timeout=1.5)
