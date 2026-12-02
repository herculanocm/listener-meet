"""Laço de vida dos canais no serviço local (F6.6, Etapa 1 / A): chama `Recorder.check_devices` a cada 1 s e publica
`recording.device` no barramento SSE sem tocar em `listener/capture/`."""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from contextlib import suppress
from typing import TYPE_CHECKING, Any

from ..log import get_logger
from ..platform.base import log_id
from .events import RECORDING_DEVICE_EVENT

if TYPE_CHECKING:
    from ..capture.recorder import Recorder
    from ..store import Store
    from .events import EventBus

log = get_logger("service.device_liveness")

CHECK_INTERVAL_S = 1.0
_LOST_SETTLE_S = 0.05
_DEVICE_EVENTS = frozenset({"device_lost", "device_back", "device_change"})

type _RecState = tuple[float | None, float | None, str, str, frozenset[str], str, str, int]


def _rec_state(rec: Recorder) -> _RecState:
    return (
        rec.L.lost_since, rec.R.lost_since,
        rec.L.lost_reason, rec.R.lost_reason,
        rec.snapshot.lost, rec.mic_open_id, rec.output_open_id,
        len(rec.warnings),
    )


def _latest_event_id(store: Store, meeting_id: int) -> int:
    events = store.list_events(meeting_id)
    return int(events[-1]["id"]) if events else 0


def _extract_channel(data: dict[str, Any]) -> str:
    raw = data.get("channel")
    if raw in ("L", "R"):
        return str(raw)
    msg = str(data.get("message") or "")
    if "canal L" in msg:
        return "L"
    if "canal R" in msg:
        return "R"
    return ""


def _endpoint_for(rec: Recorder, channel: str, data: dict[str, Any], prev_ids: tuple[str, str]) -> str:
    raw_eid = data.get("endpoint_id")
    if isinstance(raw_eid, str) and raw_eid:
        return raw_eid
    raw = (rec.mic_open_id or prev_ids[0]) if channel == "L" else (rec.output_open_id or prev_ids[1])
    return log_id(raw) if raw else ""


class DeviceLivenessTracker:
    """Passo isolado de 1 s da vida dos canais (separado da thread para a Etapa 2 levá-lo à fila dos aparelhos)."""

    def __init__(self, recorder: Recorder, store: Store, bus: EventBus, meeting_id: int) -> None:
        self.recorder = recorder
        self.store = store
        self.bus = bus
        self.meeting_id = meeting_id
        self._last_event_id = _latest_event_id(store, meeting_id)
        self._prev_open_ids = (recorder.mic_open_id, recorder.output_open_id)

    def _needs_lost_settle(self, before: _RecState, after: _RecState) -> bool:
        l_just_marked = bool(after[2]) and after[0] is None and after[2] != before[2]
        r_just_marked = bool(after[3]) and after[1] is None and after[3] != before[3]
        return l_just_marked or r_just_marked

    def _publish_new_events(self, prev_ids: tuple[str, str]) -> list[dict[str, Any]]:
        published: list[dict[str, Any]] = []
        for ev in self.store.list_events(self.meeting_id):
            eid = int(ev["id"])
            if eid <= self._last_event_id:
                continue
            self._last_event_id = eid
            kind = str(ev.get("type") or "")
            if kind not in _DEVICE_EVENTS:
                continue
            raw_data = ev.get("data")
            data: dict[str, Any] = raw_data if isinstance(raw_data, dict) else {}
            channel = _extract_channel(data)
            if not channel:
                continue
            payload = {
                "channel": channel,
                "kind": kind,
                "endpoint_id": _endpoint_for(self.recorder, channel, data, prev_ids),
            }
            self.bus.publish(RECORDING_DEVICE_EVENT, payload)
            published.append(payload)
        return published

    def step(self) -> list[dict[str, Any]]:
        """Executa um passo de `check_devices()` e publica mudanças em `recording.device` (zero SQLite em ticks estáveis)."""
        if self.recorder.stopped:
            return []
        before = _rec_state(self.recorder)
        prev_ids = self._prev_open_ids
        self.recorder.check_devices()
        after = _rec_state(self.recorder)
        if self._needs_lost_settle(before, after) and not self.recorder.stopped:
            time.sleep(_LOST_SETTLE_S)
            if not self.recorder.stopped:
                self.recorder.check_devices()
                after = _rec_state(self.recorder)
        self._prev_open_ids = (self.recorder.mic_open_id or prev_ids[0], self.recorder.output_open_id or prev_ids[1])
        if after == before:
            return []
        return self._publish_new_events(prev_ids)


class DeviceLivenessLoop:
    """Thread dedicada de 1 s que nasce e morre com a gravação, sem esperar um passo bloqueado ao parar."""

    def __init__(self, interval_s: float = CHECK_INTERVAL_S, runner: Callable[[Callable[[], Any]], Any] | None = None) -> None:
        self._interval_s = float(interval_s)
        self._runner = runner
        self._lock = threading.Lock()
        self._stop_ev: threading.Event | None = None
        self._thread: threading.Thread | None = None
        self._last_thread: threading.Thread | None = None

    @property
    def last_thread(self) -> threading.Thread | None:
        with self._lock:
            return self._last_thread

    def set_runner(self, runner: Callable[[Callable[[], Any]], Any] | None) -> None:
        with self._lock:
            self._runner = runner

    def start(self, tracker: DeviceLivenessTracker) -> None:
        self.stop()
        stop_ev = threading.Event()
        thread = threading.Thread(target=self._run, args=(stop_ev, tracker), name="service-device-liveness", daemon=True)
        with self._lock:
            self._stop_ev = stop_ev
            self._thread = thread
            self._last_thread = thread
        thread.start()

    def stop(self) -> None:
        """Sinaliza parada imediatamente sem aguardar um `check_devices()` em curso."""
        with self._lock:
            stop_ev, self._stop_ev = self._stop_ev, None
            self._thread = None
        if stop_ev is not None:
            stop_ev.set()

    def _run(self, stop_ev: threading.Event, tracker: DeviceLivenessTracker) -> None:
        try:
            while not stop_ev.wait(self._interval_s):
                if stop_ev.is_set() or tracker.recorder.stopped:
                    break
                with self._lock:
                    runner = self._runner
                try:
                    if runner is not None:
                        runner(tracker.step)
                    else:
                        tracker.step()
                except Exception:
                    log.debug("serviço: passo de vida dos canais falhou", exc_info=True)
        finally:
            with suppress(Exception):
                tracker.store.close_thread()
