"""Runtime do serviço local (F6, D-126): mantém `Store`, `Platform`, `EventBus`, gravação ativa, polling de medidores
e lançamento de workers — 100 % livre de Qt e `torch`."""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from ..log import get_logger
from ..model import AppState
from . import devices_api, media_storage, queue_ops, recording_setup
from .backup import BackupController
from .call_controller import CallController
from .device_liveness import DeviceLivenessLoop, DeviceLivenessTracker, IdleDeviceWatcher
from .device_queue import ACTION_TIMEOUT_S, READ_TIMEOUT_S, DeviceQueue
from .events import EventBus
from .export_controller import ExportController
from .hotkeys_controller import HotkeysController
from .media_storage import compute_waveform, pcm_to_wav_bytes
from .models_controller import PREPARE_INTERRUPTED, ModelsController
from .recording_mute import RecordingMute
from .screen_controller import ScreenController, session_t0

if TYPE_CHECKING:
    import numpy as np

    from ..capture.recorder import Recorder
    from ..platform.base import AudioDevice, Platform
    from ..store import Store

log = get_logger("service.runtime")

TICK_INTERVAL_S = 0.2
LEASE_S = 600.0
WORKER_COOLDOWN_S = 60.0

__all__ = ["ActiveSession", "ServiceRuntime", "compute_waveform", "pcm_to_wav_bytes"]


@dataclass(slots=True)
class ActiveSession:
    recorder: Recorder
    meeting_id: int
    title: str
    screen_monitor: str | None
    goal: str = ""
    mic_label: str = ""
    mute: RecordingMute = field(init=False)
    failure_reported: bool = False


class ServiceRuntime:
    """Estado compartilhado do serviço local (acessado por threads HTTP do `ThreadingHTTPServer`)."""

    def __init__(self, store: Store, platform: Platform, *, bus: EventBus | None = None) -> None:
        self.store = store
        self.platform = platform
        self.bus = bus or EventBus()
        self.screen = ScreenController(store, platform, self.bus)
        self.hotkeys = HotkeysController(self)
        self.calls = CallController(self)
        self.exports = ExportController(self)
        self.models = ModelsController(self)
        self.queue_watcher = queue_ops.QueueWatcher(self)
        self.device_queue = DeviceQueue(on_thread_exit=self.store.close_thread)
        self.device_liveness = DeviceLivenessLoop(runner=self._run_device_step)
        self.idle_devices = IdleDeviceWatcher(
            platform, self.bus, is_recording=lambda: self.state != AppState.IDLE, runner=self._run_idle_device_step,
        )
        self._lock = threading.RLock()
        self.backup = BackupController(self)
        self._state = AppState.IDLE
        self._session: ActiveSession | None = None
        self._tick_stop = threading.Event()
        self._tick_thread: threading.Thread | None = None
        self._worker_spawned: dict[bool, float | None] = {False: None, True: None}
        self._last_summary: dict[str, Any] | None = None

    @property
    def state(self) -> AppState:
        with self._lock:
            return self._state

    def is_first_run(self) -> bool:
        return self.store.get_me() is None

    def active_session(self) -> ActiveSession:
        with self._lock:
            if self._session is None or self._state == AppState.SAVING:
                raise ValueError("nenhuma gravação ativa")
            return self._session

    def start_background(self) -> None:
        self.hotkeys.start()
        self.calls.start()
        self.queue_watcher.start()
        self.idle_devices.start()

    def sync_system_mute(self, muted: bool | None, token: tuple[RecordingMute, int] | None = None, *, skip: bool = False) -> None:
        with self._lock:
            sess = self._session
            if sess is None:
                return
            if token and (token[0] is not sess.mute or token[1] != sess.mute.generation):
                return
            if skip or self._state == AppState.SAVING:
                if muted is False:
                    sess.mute.owned = False
                return
            if not sess.mute.observe(sess.recorder, muted):
                return
        self.bus.publish("recording.state", self.recording_snapshot())

    def set_session_screen_monitor(self, key: str | None) -> None:
        with self._lock:
            if self._session is not None:
                self._session.screen_monitor = key

    def set_session_mic_label(self, label: str) -> None:
        with self._lock:
            if self._session is not None:
                self._session.mic_label = label

    def set_session_goal(self, goal: str) -> dict[str, Any]:
        clean = goal.strip()
        with self._lock:
            sess = self._session
            if sess is None or self._state == AppState.SAVING:
                raise ValueError("nenhuma gravação ativa")
            mid = sess.meeting_id
            self.store.meetings.set_goal(mid, clean or None)
            sess.goal = clean
        self.bus.publish("recording.state", self.recording_snapshot())
        return {"ok": True, "meeting_id": mid, "goal": clean}

    def recording_snapshot(self) -> dict[str, Any]:
        with self._lock:
            sess, st, last = self._session, self._state, self._last_summary
        if sess is None:
            return {"state": str(st), "active": False, "lost_channels": [], "last_summary": last}
        return {
            "state": str(st), "active": True, **recording_setup.rec_fields(sess),
            "title": sess.title,
            **recording_setup.device_snapshot_fields(sess.recorder, sess.mic_label),
            "goal": sess.goal,
            **self.screen.snapshot(),
        }

    # ---------------------------------------------------------------- dispositivos & pré-voo
    def list_devices(self) -> dict[str, Any]:
        return devices_api.list_devices(self)

    def test_microphone(self, mic_device_id: str | None = None, seconds: float = 1.5) -> dict[str, Any]:
        return devices_api.test_mic_and_echo(self, {"mic_device_id": mic_device_id, "seconds": seconds, "check_echo": False})

    def _find_mic(self, device_id: str | None, *, allow_follow_none: bool = False) -> AudioDevice | None:
        return devices_api.find_mic(self, device_id, allow_follow_none=allow_follow_none)

    # ---------------------------------------------------------------- gravação
    def _run_device_step(self, fn: Callable[[], Any]) -> Any:
        return self.device_queue.call(fn, timeout_s=ACTION_TIMEOUT_S, label="vida dos canais")

    def _run_idle_device_step(self, fn: Callable[[], Any]) -> Any:
        return self.device_queue.call(fn, timeout_s=READ_TIMEOUT_S, label="vigia de aparelhos")

    def start_recording(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.device_queue.call(lambda: self._start_recording_impl(payload), timeout_s=ACTION_TIMEOUT_S, label="iniciar gravação")

    def _start_recording_impl(self, payload: dict[str, Any]) -> dict[str, Any]:
        from ..capture.recorder import Recorder

        with self._lock:
            if self.backup.busy:
                raise ValueError("Aguarde ou cancele o backup antes de gravar.")
            if self._state != AppState.IDLE:
                raise ValueError("já existe uma gravação em andamento")
            if self.models.is_running:
                self.models.cancel_prepare(PREPARE_INTERRUPTED)
            _mic, src, lang, title, cfg = recording_setup.build_record_config(self, payload)
            mid = recording_setup.create_session_meeting(self, payload, src, lang, title)
            self.platform.keep_awake(True)
            try:
                rec = Recorder(self.platform, self.store, mid, cfg, clock=getattr(self.platform, "clock", None))
                rec.start()
            except BaseException:
                with suppress(Exception):
                    self.platform.keep_awake(False)
                with suppress(Exception):
                    self.platform.mic_mute().set_device(None)
                raise
            self._session = ActiveSession(
                recorder=rec, meeting_id=mid, title=title or f"Reunião {mid}",
                screen_monitor=str(payload["screen_monitor"]) if payload.get("screen_monitor") else None,
                goal=str(payload.get("goal") or "").strip(),
                mic_label=devices_api.resolve_mic_label(self, rec),
            )
            self._session.mute = RecordingMute(self.platform.mic_mute())
            self._session.mute.bind(rec)
            self._state, self._last_summary = AppState.RECORDING, None
            t0 = session_t0(rec)
            self.screen.attach_meeting(mid, t0)
            if self._session.screen_monitor:
                self.screen.start(mid, t0, self._session.screen_monitor)
            self._write_lease()
            self._start_tick_loop()
            self.device_liveness.start(DeviceLivenessTracker(
                rec, self.store, self.bus, mid,
                on_mic_switched=lambda eid: devices_api.on_auto_mic_switched(self, rec, eid),
                on_state_changed=lambda: devices_api.on_device_state_changed(self, rec),
            ))
            self.hotkeys.start_mute_poller()
            self.calls.on_busy_changed(True)
            log.info("serviço: gravação %s iniciada", mid)
        snap = self.recording_snapshot()
        self.bus.publish("recording.state", snap)
        return snap

    def toggle_pause(self) -> dict[str, Any]:
        with self._lock:
            sess = self._session
            if sess is None or self._state == AppState.SAVING:
                raise ValueError("nenhuma gravação ativa")
            if sess.recorder.paused:
                sess.recorder.resume()
                self.screen.resume()
                self._state = AppState.RECORDING
            else:
                sess.recorder.pause()
                self.screen.pause()
                self._state = AppState.PAUSED
        snap = self.recording_snapshot()
        self.bus.publish("recording.state", snap)
        return snap

    def toggle_mute(self) -> dict[str, Any]:
        with self._lock:
            sess = self._session
            if sess is None or self._state == AppState.SAVING:
                raise ValueError("nenhuma gravação ativa")
            sess.mute.toggle(sess.recorder)
            if sess.mute.warning:
                self.bus.publish("toast", {"kind": "error", "text": sess.mute.warning})
        snap = self.recording_snapshot()
        self.bus.publish("recording.state", snap)
        return snap

    def add_marker(self, note: str = "") -> dict[str, Any]:
        with self._lock:
            sess = self._session
            if sess is None or self._state == AppState.SAVING:
                raise ValueError("nenhuma gravação ativa")
            t_ms = sess.recorder.mark(note.strip())
            mid = sess.meeting_id
        data = {"meeting_id": mid, "t_ms": t_ms, "note": note.strip()}
        self.bus.publish("recording.marker", data)
        return data

    def stop_recording(self) -> dict[str, Any]:
        with self._lock:
            sess = self._session
            if sess is None or self._state == AppState.SAVING:
                raise ValueError("nenhuma gravação ativa")
            self._state = AppState.SAVING
        self.bus.publish("recording.state", self.recording_snapshot())
        self.device_liveness.stop()
        self._stop_tick_loop()
        self.screen.stop()
        stats = sess.recorder.stop()
        if stats["capture_failed"] and not sess.failure_reported:
            self.bus.publish("toast", {"kind": "error", "text": "A captura de áudio foi interrompida."})
        self.screen.wait_closed()
        self._release_controls(sess.mute)
        job_id = queue_ops.enqueue_processing(self, sess.meeting_id, launch=False)
        summary = {"meeting_id": sess.meeting_id, "title": sess.title, "duration_ms": int(sess.recorder.elapsed() * 1000),
                   "markers": int(sess.recorder.markers), "job_id": job_id, "warnings": list(stats.get("warnings") or []),
                   "capture_failed": stats["capture_failed"],
                   "has_llm_key": self.store.providers.active_with_key("llm") is not None}
        with self._lock:
            self._session = None
            self._state = AppState.IDLE
            self._last_summary = summary
        self.calls.on_busy_changed(False)
        self.launch_worker(light=False)
        self.launch_worker(light=True)
        self.bus.publish("queue.changed", {"job_id": job_id, "meeting_id": sess.meeting_id})
        self.bus.publish("recording.stopped", summary)
        self.bus.publish("recording.state", self.recording_snapshot())
        log.info("serviço: gravação %s encerrada (job %s)", sess.meeting_id, job_id)
        return summary

    def cancel_recording(self) -> dict[str, Any]:
        with self._lock:
            sess = self._session
            if sess is None or self._state == AppState.SAVING:
                raise ValueError("nenhuma gravação ativa")
            self._state = AppState.SAVING
        self.device_liveness.stop()
        self._stop_tick_loop()
        self.screen.cancel()
        sess.recorder.cancel()
        self._release_controls(sess.mute)
        with self._lock:
            self._session = None
            self._state = AppState.IDLE
        self.calls.on_busy_changed(False)
        queue_ops.kick_workers(self)
        self.bus.publish("recording.cancelled", {"meeting_id": sess.meeting_id})
        self.bus.publish("recording.state", self.recording_snapshot())
        log.info("serviço: gravação %s descartada", sess.meeting_id)
        return {"cancelled": True, "meeting_id": sess.meeting_id}

    def _release_controls(self, mute: RecordingMute) -> None:
        self.hotkeys.stop_mute_poller()
        mute.release()
        # No Windows, SetThreadExecutionState é por thread: desliga na mesma thread que ligou (device_queue).
        def _clear_awake() -> None:
            with suppress(Exception):
                self.platform.keep_awake(False)

        if not self.device_queue.post(_clear_awake, wait_s=0.2) and self.device_queue.thread_ident is None:
            _clear_awake()
        self.platform.mic_mute().set_device(None)
        self._clear_lease()

    def _start_tick_loop(self) -> None:
        self._tick_stop.clear()
        self._tick_thread = threading.Thread(target=self._tick_loop, name="service-tick", daemon=True)
        self._tick_thread.start()

    def _stop_tick_loop(self) -> None:
        self._tick_stop.set()
        t, self._tick_thread = self._tick_thread, None
        if t is not None and t.is_alive():
            t.join(timeout=1.5)

    def _tick_loop(self) -> None:
        lease_at = time.monotonic()
        while not self._tick_stop.wait(TICK_INTERVAL_S):
            with self._lock:
                sess = self._session
                tick = recording_setup.rec_fields(sess) if sess is not None else None
            if tick is None or sess is None:
                break
            self.bus.publish("recording.tick", tick)
            if tick["capture_failed"] and not sess.failure_reported:
                sess.failure_reported = True
                self.bus.publish("toast", {"kind": "error", "text": tick["capture_warning"]})
            if time.monotonic() - lease_at >= 60.0:
                self._write_lease()
                lease_at = time.monotonic()

    # ---------------------------------------------------------------- fila, áudio e armazenamento
    def _write_lease(self) -> None:
        queue_ops.write_lease(self)

    def _clear_lease(self) -> None:
        queue_ops.clear_lease(self)

    def _enqueue_processing(self, meeting_id: int) -> int | None:
        return queue_ops.enqueue_processing(self, meeting_id)

    def launch_worker(self, light: bool = False, *, force: bool = False) -> bool:
        return queue_ops.launch_worker(self, light=light, force=force)

    def enqueue_index(self, meeting_id: int, reason: str = "edit", *, now: bool = False) -> None:
        queue_ops.enqueue_index(self, meeting_id, reason, now=now)

    def mix_meeting_audio(self, meeting_id: int, t0_ms: int = 0, t1_ms: int | None = None, *,
                          channel: str | None = None) -> tuple[np.ndarray, int]:
        return media_storage.mix_meeting_audio(self.store, meeting_id, t0_ms, t1_ms, channel=channel)

    def storage_stats(self) -> dict[str, Any]:
        return media_storage.storage_stats(self.store)

    def shutdown(self) -> None:
        self.backup.shutdown()
        self.idle_devices.stop()
        self.device_liveness.stop()
        self._stop_tick_loop()
        if self.state != AppState.IDLE and self._session is not None:
            with suppress(Exception):
                self.stop_recording()
        self.exports.shutdown()
        self.models.shutdown()
        self.queue_watcher.stop()
        self.calls.shutdown()
        self.hotkeys.shutdown()
        self.screen.shutdown()
        from . import meetings_bulk_api
        meetings_bulk_api.stop_space_reclaim(self, permanent=True)
        self.bus.close()
        self.device_queue.stop()
        with suppress(Exception):
            self.store.close()
