"""Laço de vida dos canais no serviço local (F6.6): chama `Recorder.check_devices` a cada 1 s, acompanha trocas do
padrão do Windows via Core Audio (F5.3 A-16/A-20) a cada 2 s e publica `recording.device` e `devices.changed` no SSE."""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from contextlib import suppress
from typing import TYPE_CHECKING, Any

from ..log import get_logger
from ..model import DeviceReason, SourceKind
from ..platform.base import AudioDevice, Endpoints, log_id
from .events import DEVICES_CHANGED_EVENT, RECORDING_DEVICE_EVENT

if TYPE_CHECKING:
    from ..capture.recorder import Recorder, SourceSpec
    from ..platform.base import Platform
    from ..store import Store
    from .events import EventBus

log = get_logger("service.device_liveness")

CHECK_INTERVAL_S = 1.0
WATCH_INTERVAL_S = 2.0
IDLE_WATCH_INTERVAL_S = 2.0
RETRY_S = 10.0
_LOST_SETTLE_S = 0.05
_DEVICE_EVENTS = frozenset({"device_lost", "device_back", "device_change"})

type _RecState = tuple[float | None, float | None, str, str, frozenset[str], str, str, int]


def mic_action(reading: Endpoints, wanted: AudioDevice | None, open_id: str) -> tuple[str, bool] | None:
    """(motivo, strict) da troca automática do microfone (F5.3 A-16/A-20), ou None."""
    if wanted is None:
        target = reading.capture_default
        return (DeviceReason.DEFAULT, False) if target and target != open_id else None
    if reading.mic(wanted.id) is not None:
        return (DeviceReason.BACK, True) if open_id != wanted.id else None
    if open_id == wanted.id or (reading.capture_default and open_id != reading.capture_default):
        return (DeviceReason.MISSING, False)
    return None


def output_action(reading: Endpoints, source: SourceSpec, open_id: str) -> str | None:
    """Motivo para reabrir o loopback do sistema inteiro (F5.3 A-16/A-20), ou None."""
    if source.kind != SourceKind.SYSTEM:
        return None
    if source.output_id and reading.output(source.output_id) is not None:
        return DeviceReason.BACK if open_id != source.output_id else None
    target = reading.render_default
    if not target or target == open_id:
        return None
    return DeviceReason.DEFAULT if source.follows else DeviceReason.MISSING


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
    """Passo isolado de 1 s da vida dos canais e vigia de 2 s do padrão do sistema na fila dos aparelhos."""

    def __init__(
        self,
        recorder: Recorder,
        store: Store,
        bus: EventBus,
        meeting_id: int,
        *,
        on_mic_switched: Callable[[str], None] | None = None,
        on_state_changed: Callable[[], None] | None = None,
    ) -> None:
        self.recorder = recorder
        self.store = store
        self.bus = bus
        self.meeting_id = meeting_id
        self._on_mic_switched = on_mic_switched
        self._on_state_changed = on_state_changed
        self._last_event_id = _latest_event_id(store, meeting_id)
        self._prev_open_ids = (recorder.mic_open_id, recorder.output_open_id)
        ep0 = recorder.platform.audio_endpoints()
        self._last_sig: tuple[object, ...] | None = ep0.signature if ep0 is not None else None
        self._watch_at = recorder.clock.rel()
        self._retry_at = 0.0

    def _needs_lost_settle(self, before: _RecState, after: _RecState) -> bool:
        l_just_marked = bool(after[2]) and after[0] is None and after[2] != before[2]
        r_just_marked = bool(after[3]) and after[1] is None and after[3] != before[3]
        return l_just_marked or r_just_marked

    def _apply_endpoint_actions(self, ep: Endpoints) -> tuple[bool, bool]:
        rec = self.recorder
        lost = rec.snapshot.lost
        switched = False
        failed = False
        if "L" not in lost and rec.mic_open_id:
            act = mic_action(ep, rec.mic_device, rec.mic_open_id)
            if act is not None:
                reason, strict = act
                sw = rec.switch_mic(rec.mic_device, reason=reason, strict=strict)
                if sw.ok:
                    switched = True
                    if self._on_mic_switched is not None:
                        self._on_mic_switched(sw.endpoint_id)
                else:
                    failed = True
        if "R" not in lost and rec.output_open_id:
            out_reason = output_action(ep, rec.source, rec.output_open_id)
            if out_reason is not None:
                if rec.reopen_output(out_reason):
                    switched = True
                else:
                    failed = True
        return switched, failed

    def _watch_endpoints(self) -> bool:
        now = self.recorder.clock.rel()
        if now - self._watch_at < WATCH_INTERVAL_S:
            return False
        self._watch_at = now
        ep = self.recorder.platform.audio_endpoints()
        if ep is None:
            return False
        if self._last_sig is None:
            self._last_sig = ep.signature
            return False
        sig_changed = ep.signature != self._last_sig
        retry_due = self._retry_at > 0.0 and now >= self._retry_at
        if not sig_changed and not retry_due:
            return False
        self._last_sig = ep.signature
        self._retry_at = 0.0
        switched, failed = self._apply_endpoint_actions(ep)
        if failed:
            self._retry_at = now + RETRY_S
        if sig_changed:
            self.bus.publish(DEVICES_CHANGED_EVENT, {"mics": len(ep.capture), "outputs": len(ep.render)})
        return switched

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
        """Executa um passo de `check_devices()` + vigia de padrão e publica mudanças no SSE (zero SQLite em ticks estáveis)."""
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
        watched_switch = False
        if not self.recorder.stopped:
            watched_switch = self._watch_endpoints()
            after = _rec_state(self.recorder)
        self._prev_open_ids = (self.recorder.mic_open_id or prev_ids[0], self.recorder.output_open_id or prev_ids[1])
        if (watched_switch or after[4] != before[4] or after[5:7] != before[5:7]) and self._on_state_changed is not None:
            self._on_state_changed()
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


class IdleDeviceWatcher:
    """Vigia leve de endpoints fora da gravação: só consulta Core Audio quando há cliente SSE conectado e app em IDLE."""

    def __init__(
        self,
        platform: Platform,
        bus: EventBus,
        *,
        is_recording: Callable[[], bool],
        runner: Callable[[Callable[[], Any]], Any] | None = None,
        interval_s: float = IDLE_WATCH_INTERVAL_S,
    ) -> None:
        self._platform = platform
        self._bus = bus
        self._is_recording = is_recording
        self._runner = runner
        self._interval_s = float(interval_s)
        self._lock = threading.Lock()
        self._stop_ev: threading.Event | None = None
        self._thread: threading.Thread | None = None
        self._last_sig: tuple[object, ...] | None = None

    def start(self) -> None:
        self.stop()
        stop_ev = threading.Event()
        thread = threading.Thread(target=self._run, args=(stop_ev,), name="service-idle-devices", daemon=True)
        with self._lock:
            self._stop_ev = stop_ev
            self._thread = thread
        thread.start()

    def stop(self) -> None:
        with self._lock:
            stop_ev, self._stop_ev = self._stop_ev, None
            self._thread = None
        if stop_ev is not None:
            stop_ev.set()

    def step(self) -> bool:
        """Executa um passo ocioso (na thread dos aparelhos); devolve True quando publicou `devices.changed`."""
        if self._bus.subscriber_count <= 0 or self._is_recording():
            return False
        ep = self._platform.audio_endpoints()
        if ep is None:
            return False
        sig = ep.signature
        if self._last_sig is None:
            self._last_sig = sig
            return False
        if sig == self._last_sig:
            return False
        self._last_sig = sig
        self._bus.publish(DEVICES_CHANGED_EVENT, {"mics": len(ep.capture), "outputs": len(ep.render)})
        return True

    def _run(self, stop_ev: threading.Event) -> None:
        while not stop_ev.wait(self._interval_s):
            if stop_ev.is_set() or self._bus.subscriber_count <= 0 or self._is_recording():
                continue
            try:
                if self._runner is not None:
                    self._runner(self.step)
                else:
                    self.step()
            except Exception:
                log.debug("serviço: vigia ociosa de aparelhos falhou", exc_info=True)
