"""Gravação contínua da tela (`--screen`) pelo serviço local (Lote W1.2 / F5.27, sem Qt)."""
from __future__ import annotations

import functools
import threading
import time
from typing import TYPE_CHECKING, Any

from ..capture.clock import SessionClock
from ..config.defaults import SPECS
from ..log import get_logger
from ..model import EventType
from ..platform.common import process
from ..screen_rec import client as sc

if TYPE_CHECKING:
    from ..platform.base import Platform
    from ..platform.screen_types import Monitor
    from ..store import Store
    from .events import EventBus

log = get_logger("service.screen_rec")

OFF, STARTING, RECORDING, PAUSED, LOST, FAILING, STOPPED = "off", "starting", "recording", "paused", "lost", "failing", "stopped"
LOST_TEXT = "A gravação da tela parou: o {label} saiu. O áudio segue."
FAILING_TEXT = "A gravação da tela não está conseguindo ler o monitor."
CRASHED_TEXT = "A gravação da tela parou por um erro. O áudio segue."
NOT_STARTED_TEXT = "A gravação da tela não começou (o monitor escolhido ou o arquivo da tela). O áudio segue."
STOP_WAIT_S, SHUTDOWN_WAIT_S, RETRIES = 10.0, 10.0, 1


def session_t0(rec: Any) -> float:
    return rec.clock.t0_perf if isinstance(rec.clock, SessionClock) else time.perf_counter() - rec.clock.rel()


class ScreenController:
    """Conduz o processo filho `--screen` para `ServiceRuntime`, equivalente sem Qt de `ScreenRecHost`."""

    def __init__(self, store: Store, platform: Platform, bus: EventBus) -> None:
        self.store, self.platform, self.bus = store, platform, bus
        self._lock = threading.RLock()
        self._state, self._label = OFF, ""
        self._alert: str | None = None
        self._session: sc.ChildRun | None = None
        self._sessions: list[sc.ChildRun] = []
        self._meeting: tuple[int, float] | None = None
        self._paused, self._retries = False, 0
        self._pending: tuple[int, float, str] | None = None
        self._params, self._closed = (0, 0), False

    def attach_meeting(self, meeting_id: int, t0_perf: float) -> None:
        with self._lock:
            self._meeting = (meeting_id, t0_perf)

    def start(self, meeting_id: int, t0_perf: float, monitor_key: str) -> bool:
        if self._closed:
            return False
        found = self._find(monitor_key)
        if found is None:
            self.bus.publish("toast", {"kind": "error", "text": NOT_STARTED_TEXT})
            return False
        self.store.set_setting("screen_rec.monitor", str(monitor_key))
        self._meeting = (meeting_id, t0_perf)
        cur = self._session
        if cur is not None and cur.meeting_id == meeting_id:
            return self.switch(monitor_key)
        try:
            self.store.screen.ensure_file(meeting_id)
        except Exception as e:
            log.warning("reunião %s: arquivo da tela não criado (%s)", meeting_id, type(e).__name__)
            self.bus.publish("toast", {"kind": "error", "text": NOT_STARTED_TEXT})
            return False
        label = sc.short_label(found[1])
        if any(s.meeting_id == meeting_id for s in self._snapshot()):
            self._pending = (meeting_id, t0_perf, monitor_key)
            self._label = label
            self._set_state(STARTING)
            return True
        return self._launch(meeting_id, t0_perf, monitor_key, label)

    def _find(self, key: str) -> tuple[int, Monitor] | None:
        monitors = self.platform.monitors()
        return sc.find_monitor(monitors, key) if monitors else None

    def _launch(self, meeting_id: int, t0_perf: float, key: str, label: str) -> bool:
        fps, max_side = self._read_params()
        hello = sc.ScreenHello(t0_perf, key, fps=fps, max_side=max_side, paused=self._paused)
        argv = process.screen_command(self.store.base_dir, meeting_id)
        client = sc.ScreenClient(self.platform.spawn_child, argv, None, hello, lambda _m: None, meeting_id=meeting_id)
        client.on_message = functools.partial(self._on_message, client)
        try:
            client.start()
        except Exception as e:
            log.warning("reunião %s: filho da tela não iniciou (%s)", meeting_id, type(e).__name__)
            self._set_state(STOPPED)
            self.bus.publish("toast", {"kind": "error", "text": f"A gravação da tela não iniciou ({type(e).__name__})."})
            return False
        session = sc.ChildRun(client, meeting_id, t0_perf, key, label)
        with self._lock:
            self._sessions.append(session)
            self._session, self._params, self._label = session, (fps, max_side), label
        self._set_state(STARTING)
        log.info("reunião %s: tela começando no %s (%d fps, lado até %d px)", meeting_id, label, fps, max_side)
        return True

    def _read_params(self) -> tuple[int, int]:
        try:
            return int(self.store.get(SPECS["screen_rec.fps"])), int(self.store.get(SPECS["screen_rec.max_side"]))
        except Exception:
            return int(SPECS["screen_rec.fps"].default), int(SPECS["screen_rec.max_side"].default)

    def pause(self) -> None:
        self._paused = True
        if self._session is not None:
            self._session.client.send({"type": sc.PAUSE})
        if self._state in (RECORDING, FAILING):
            self._alert = None if self._alert == FAILING_TEXT else self._alert
            self._set_state(PAUSED)

    def resume(self) -> None:
        self._paused = False
        if self._session is not None:
            self._session.client.send({"type": sc.RESUME})
        if self._state == PAUSED:
            self._set_state(RECORDING)

    def switch(self, monitor_key: str) -> bool:
        cur = self._session
        if cur is None:
            return self.start(*self._meeting, monitor_key) if self._meeting is not None else False
        if self._find(monitor_key) is None:
            return False
        self.store.set_setting("screen_rec.monitor", str(monitor_key))
        if monitor_key == cur.key and self._state != LOST:
            return True
        cur.key = monitor_key
        cur.client.send({"type": sc.SWITCH, "monitor_key": monitor_key})
        return True

    def settings_changed(self) -> None:
        params = self._read_params()
        if self._session is not None and params != self._params:
            self._params = params
            self._session.client.send({"type": sc.PARAMS, "fps": params[0], "max_side": params[1]})
            log.info("tela: %d fps, lado até %d px a partir do próximo pedaço", *params)

    def stop_screen(self) -> None:
        self._close_current("usuario")
        self._pending, self._alert = None, None
        self._set_state(STOPPED)

    def stop(self) -> None:
        self._close_current("perdido" if self._state == LOST else "reuniao")
        self._pending, self._meeting, self._paused, self._retries, self._alert = None, None, False, 0, None
        self._set_state(OFF)

    def wait_closed(self, timeout_s: float = STOP_WAIT_S) -> bool:
        deadline = time.monotonic() + timeout_s
        return all(s.client.wait_closed(deadline - time.monotonic()) for s in self._snapshot())

    def cancel(self) -> None:
        meeting = self._session.meeting_id if self._session is not None else (self._meeting[0] if self._meeting else None)
        for s in self._snapshot():
            if s.meeting_id == meeting:
                s.cancelled = True
                s.client.terminate()
                self._drop(s)
        self._session = None
        self.stop()

    def shutdown(self) -> None:
        if self._closed:
            return
        self.stop()
        self.wait_closed(SHUTDOWN_WAIT_S)
        for s in self._snapshot():
            if not s.client.exited:
                s.client.terminate()
            if s.client.bye is not None:
                self._bye(s, s.client.bye)
            elif not s.reason:
                s.reason = "queda"
            self._finalize(s)
            self._drop(s)
        self._closed = True

    def _close_current(self, reason: str) -> None:
        with self._lock:
            s, self._session = self._session, None
        if s is not None:
            s.reason = reason
            s.client.close()

    def _on_message(self, client: object, msg: object) -> None:
        if self._closed or not isinstance(msg, dict):
            return
        s = next((x for x in self._snapshot() if x.client is client), None)
        if s is None:
            return
        kind, current = msg.get("type"), s is self._session
        size = {"monitor": msg.get("monitor"), "width": msg.get("width"), "height": msg.get("height"),
                "fps": self._params[0], "max_side": self._params[1]}
        if kind in (sc.STARTED, sc.BACK, sc.SWITCHED):
            s.label = f"Monitor {msg.get('monitor')}"
            etype = EventType.SCREEN_SWITCH if kind == sc.SWITCHED else EventType.SCREEN_START
            self._event(s, etype, size | ({"back": True} if kind == sc.BACK else {}), msg.get("t_ms"))
            if current:
                self._label, self._alert = s.label, None
                self._set_state(PAUSED if self._paused else RECORDING)
        elif kind == sc.LOST:
            self._event(s, EventType.SCREEN_LOST, {"monitor": msg.get("monitor")}, msg.get("t_ms"))
            if current:
                self._alert = LOST_TEXT.format(label=s.label)
                self._set_state(LOST)
        elif kind == sc.STATUS and current:
            self._on_status(str(msg.get("state") or ""))
        elif kind == sc.STATS:
            s.stats = dict(msg.get("stats") or {})
        elif kind == sc.BYE:
            self._bye(s, msg)
        elif kind == sc.ERROR:
            s.error = msg
        elif kind == sc.EXIT:
            self._on_exit(s, msg)

    def _bye(self, s: sc.ChildRun, msg: dict[str, Any]) -> None:
        written, unwritten = sc.as_int(msg.get("written")) or 0, sc.as_int(msg.get("unwritten")) or 0
        s.stats = {**dict(msg.get("stats") or s.stats), "written": written, "unwritten": unwritten}
        s.t_ms = sc.as_int(msg.get("t_ms"))

    def _on_status(self, state: str) -> None:
        if state == "falhando" and self._state == RECORDING:
            self._alert = FAILING_TEXT
            self._set_state(FAILING)
        elif state == "ok" and self._state == FAILING:
            self._alert = None
            self._set_state(PAUSED if self._paused else RECORDING)

    def _on_exit(self, s: sc.ChildRun, msg: dict[str, Any]) -> None:
        try:
            self._drop(s)
            if s.cancelled:
                return
            if not msg.get("expected"):
                s.reason = "queda"
            self._finalize(s)
            if s is self._session:
                self._session = None
                self._crashed(s)
            self._launch_pending()
        finally:
            try:
                self.store.close_thread()
            except Exception as e:
                log.debug("fechar conexão na thread da tela: %s", type(e).__name__)

    def _crashed(self, s: sc.ChildRun) -> None:
        permanent = s.error is not None and s.error.get("retry") is False
        meeting = self._meeting is not None and self._meeting[0] == s.meeting_id
        if meeting and not permanent and self._retries < RETRIES:
            self._retries += 1
            self._launch(s.meeting_id, s.t0_perf, s.key, s.label)
            return
        self._alert = None
        self._set_state(STOPPED)
        self.bus.publish("toast", {"kind": "error", "text": CRASHED_TEXT})

    def _launch_pending(self) -> None:
        pending = self._pending
        if pending is None or any(s.meeting_id == pending[0] for s in self._snapshot()):
            return
        self._pending = None
        found = self._find(pending[2])
        if found is None or not self._launch(*pending, sc.short_label(found[1])):
            self._set_state(STOPPED)

    def _set_state(self, state: str) -> None:
        self._state = state
        self.bus.publish("screen.state", self.snapshot())

    def snapshot(self) -> dict[str, Any]:
        return {
            "screen_state": self._state,
            "screen_monitor": self._session.key if self._session is not None else None,
            "screen_label": self._label if self._state != OFF else "",
            "screen_alert": self._alert,
        }

    def _snapshot(self) -> list[sc.ChildRun]:
        with self._lock:
            return list(self._sessions)

    def _drop(self, s: sc.ChildRun) -> None:
        with self._lock:
            if s in self._sessions:
                self._sessions.remove(s)

    def _finalize(self, s: sc.ChildRun) -> None:
        if s.done or s.cancelled:
            return
        s.done = True
        self._event(s, EventType.SCREEN_STOP, {**s.stats, "reason": s.reason or "queda"}, s.t_ms)

    def _event(self, s: sc.ChildRun, etype: EventType, data: dict[str, Any], t_ms: object) -> None:
        t = sc.as_int(t_ms)
        if t is None:
            t = int((time.perf_counter() - s.t0_perf) * 1000)
        try:
            self.store.add_event(s.meeting_id, t, etype, data)
        except Exception as e:
            log.warning("reunião %s: evento %s não gravado (%s)", s.meeting_id, etype, type(e).__name__)
