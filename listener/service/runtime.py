"""Runtime do serviço local (F6, D-126): mantém `Store`, `Platform`, `EventBus`, gravação ativa, polling de medidores
e lançamento de workers — 100 % livre de Qt e `torch`."""
from __future__ import annotations

import threading
import time
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from ..config import language
from ..config.defaults import SPECS
from ..log import get_logger
from ..model import HEAVY_JOB_KINDS, LIGHT_JOB_KINDS, AppState, MeetingStatus, SourceKind
from ..platform.common import process
from .events import EventBus
from .live_controller import LiveController
from .media_storage import compute_waveform, pcm_to_wav_bytes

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
    live_enabled: bool
    partial_enabled: bool
    suggest_enabled: bool
    screen_monitor: str | None


class ServiceRuntime:
    """Estado compartilhado do serviço local (acessado por threads HTTP do `ThreadingHTTPServer`)."""

    def __init__(self, store: Store, platform: Platform, *, bus: EventBus | None = None) -> None:
        self.store = store
        self.platform = platform
        self.bus = bus or EventBus()
        self.live = LiveController(store, platform, self.bus)
        self._lock = threading.RLock()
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

    @staticmethod
    def _rec_fields(sess: ActiveSession) -> dict[str, Any]:
        rec = sess.recorder
        return {
            "meeting_id": sess.meeting_id, "elapsed_s": round(rec.elapsed(), 2),
            "levels": {k: round(float(v), 4) for k, v in rec.levels().items()},
            "health": {k: str(v) for k, v in rec.health().items()},
            "paused": bool(rec.paused), "muted": bool(rec.muted), "markers": int(rec.markers),
        }

    def recording_snapshot(self) -> dict[str, Any]:
        with self._lock:
            sess, st, last = self._session, self._state, self._last_summary
        if sess is None:
            return {"state": str(st), "active": False, "last_summary": last}
        return {
            "state": str(st), "active": True, **self._rec_fields(sess),
            "title": sess.title, "source_label": sess.recorder.source.label,
            "live_enabled": sess.live_enabled, "partial_enabled": sess.partial_enabled,
            "suggest_enabled": sess.suggest_enabled, "screen_monitor": sess.screen_monitor,
            "captions": [dict(r) for r in self.store.captions.list_from(sess.meeting_id, 0)[-80:]],
            "partial": self._latest_partial(sess.meeting_id),
            **self.live.snapshot(sess.meeting_id),
        }

    def _latest_partial(self, meeting_id: int) -> dict[str, Any] | None:
        row = self.store.summaries.current(meeting_id, "partial")
        if row is None:
            return None
        return {"id": row["id"], "t_until_ms": row.get("t_until_ms"), "text": self.store.summaries.display_text(row),
                "data_json": row.get("data_json"), "created_at": row.get("created_at")}

    # ---------------------------------------------------------------- dispositivos & pré-voo
    def list_devices(self) -> dict[str, Any]:
        mics = self.platform.list_input_devices()
        default_mic = self.platform.default_input_device()
        ep = self.platform.audio_endpoints()
        default_out_id = self.platform.default_output_id()
        apps = self.platform.list_playing_apps()
        monitors = self.platform.monitors()
        outputs = [{"id": e.id, "name": e.name, "is_default": default_out_id is not None and e.id == default_out_id}
                   for e in (ep.render if ep is not None else ())]
        return {
            "mics": [{"id": d.id, "name": d.name, "channels": d.channels, "sample_rate": d.sample_rate,
                      "is_default": default_mic is not None and d.id == default_mic.id} for d in mics],
            "outputs": outputs,
            "apps": [{"pid": a.pid, "exe": a.exe, "title": a.title, "is_meeting": a.is_meeting_app,
                      "level": round(float(a.peak), 3)} for a in apps],
            "monitors": [{"key": m.key, "label": m.label, "width": m.rect.width, "height": m.rect.height,
                          "primary": m.primary} for m in monitors],
        }

    def test_microphone(self, mic_device_id: str | None = None, seconds: float = 1.5) -> dict[str, Any]:
        import numpy as np

        from ..capture.audio import rms

        dev = self._find_mic(mic_device_id)
        samples: list[np.ndarray] = []

        def on_audio(data: np.ndarray, _ts: float) -> None:
            samples.append(np.asarray(data, dtype=np.float32).reshape(-1))

        handle = self.platform.open_mic(dev, 16000, on_audio)
        try:
            handle.start()
            time.sleep(max(0.2, min(3.0, seconds)))
        finally:
            with suppress(Exception):
                handle.stop()
        merged = np.concatenate(samples) if samples else np.zeros(0, dtype=np.float32)
        level = float(rms(merged)) if len(merged) else 0.0
        peak = float(np.max(np.abs(merged))) if len(merged) else 0.0
        return {"ok": True, "rms": round(level, 4), "peak": round(peak, 4), "has_signal": level > 0.004}

    def _find_mic(self, device_id: str | None) -> AudioDevice | None:
        if not device_id or device_id == "follow":
            return self.platform.default_input_device()
        for d in self.platform.list_input_devices():
            if d.id == device_id:
                return d
        return self.platform.default_input_device()

    # ---------------------------------------------------------------- gravação
    def start_recording(self, payload: dict[str, Any]) -> dict[str, Any]:
        from ..capture.recorder import RecordConfig, Recorder, SourceSpec

        with self._lock:
            if self._state != AppState.IDLE:
                raise ValueError("já existe uma gravação em andamento")
            mic = self._find_mic(payload.get("mic_device_id"))
            src_kind = str(payload.get("source_kind") or SourceKind.SYSTEM)
            src = SourceSpec(
                kind=src_kind,
                pid=int(payload["source_pid"]) if payload.get("source_pid") else None,
                exe=str(payload.get("source_exe") or ""),
                label=str(payload.get("source_label") or ("Sistema inteiro" if src_kind == SourceKind.SYSTEM else "App")),
                output_id=str(payload.get("output_id") or ""),
            )
            lang = str(payload.get("language") or language.default_language(self.store))
            title = str(payload.get("title") or "").strip() or None
            cfg = RecordConfig(mic_device=mic, source=src, chunk_seconds=float(self.store.get(SPECS["capture.chunk_seconds"])))
            errors = cfg.validate()
            if errors:
                raise ValueError("; ".join(errors))
            mid = self.store.create_meeting(
                title=title, platform=src.exe or src_kind,
                preset_id=int(payload["preset_id"]) if payload.get("preset_id") else None,
                expected_participants=str(payload.get("participants") or "").strip() or None,
                is_in_room=bool(payload.get("is_in_room", False)),
                glossary=str(payload.get("glossary") or "").strip() or None,
                language=lang, goal=str(payload.get("goal") or "").strip() or None,
            )
            self.platform.mic_mute().set_device(mic)
            self.platform.keep_awake(True)
            rec = Recorder(self.platform, self.store, mid, cfg)
            rec.start()
            live_on = bool(payload.get("live_enabled", self.store.get(SPECS["live.enabled"])))
            live_names = bool(payload.get("live_names", self.store.get(SPECS["live.names"])))
            partial_on = bool(payload.get("live_partial", self.store.get(SPECS["live.partial"])))
            suggest_on = bool(payload.get("suggest_enabled", self.store.get(SPECS["suggest.enabled"])))
            self._session = ActiveSession(
                recorder=rec, meeting_id=mid, title=title or f"Reunião {mid}", live_enabled=live_on,
                partial_enabled=partial_on, suggest_enabled=suggest_on,
                screen_monitor=str(payload["screen_monitor"]) if payload.get("screen_monitor") else None,
            )
            self._state = AppState.RECORDING
            self._last_summary = None
            self.live.start_for_session(rec, mid, live_enabled=live_on, live_names=live_names,
                                        partial_enabled=partial_on, suggest_enabled=suggest_on)
            self._write_lease()
            self._start_tick_loop()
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
                self._state = AppState.RECORDING
            else:
                sess.recorder.pause()
                self._state = AppState.PAUSED
        snap = self.recording_snapshot()
        self.bus.publish("recording.state", snap)
        return snap

    def toggle_mute(self) -> dict[str, Any]:
        with self._lock:
            sess = self._session
            if sess is None or self._state == AppState.SAVING:
                raise ValueError("nenhuma gravação ativa")
            new_muted = not sess.recorder.muted
            with suppress(Exception):
                self.platform.mic_mute().set(new_muted)
            sess.recorder.set_muted(new_muted)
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
        self._stop_tick_loop()
        self.live.stop(sess.recorder, cancel=False)
        stats = sess.recorder.stop()
        if sess.recorder.muted:
            with suppress(Exception):
                self.platform.mic_mute().set(False)
        self.platform.keep_awake(False)
        self.platform.mic_mute().set_device(None)
        self._clear_lease()
        job_id = self._enqueue_processing(sess.meeting_id)
        summary = {"meeting_id": sess.meeting_id, "title": sess.title, "duration_ms": int(sess.recorder.elapsed() * 1000),
                   "markers": int(sess.recorder.markers), "job_id": job_id, "warnings": list(stats.get("warnings") or [])}
        with self._lock:
            self._session = None
            self._state = AppState.IDLE
            self._last_summary = summary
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
        self._stop_tick_loop()
        self.live.stop(sess.recorder, cancel=True)
        sess.recorder.cancel()
        if sess.recorder.muted:
            with suppress(Exception):
                self.platform.mic_mute().set(False)
        self.platform.keep_awake(False)
        self.platform.mic_mute().set_device(None)
        self._clear_lease()
        with self._lock:
            self._session = None
            self._state = AppState.IDLE
        self.bus.publish("recording.cancelled", {"meeting_id": sess.meeting_id})
        self.bus.publish("recording.state", self.recording_snapshot())
        log.info("serviço: gravação %s descartada", sess.meeting_id)
        return {"cancelled": True, "meeting_id": sess.meeting_id}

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
                tick = self._rec_fields(sess) if sess is not None else None
            if tick is None:
                break
            self.bus.publish("recording.tick", tick)
            self.live.tick_partial(int(tick["meeting_id"]))
            if time.monotonic() - lease_at >= 60.0:
                self._write_lease()
                lease_at = time.monotonic()

    # ---------------------------------------------------------------- fila, áudio e armazenamento
    def _write_lease(self) -> None:
        if not self.live.has_live_child() and not self.store.get(SPECS["pipeline.pause_on_record"]):
            return
        until = (datetime.now().astimezone() + timedelta(seconds=LEASE_S)).isoformat(timespec="milliseconds")
        with suppress(Exception):
            self.store.set_setting("pipeline.paused_until", until)

    def _clear_lease(self) -> None:
        with suppress(Exception):
            if self.store.get_setting("pipeline.paused_until"):
                self.store.set_setting("pipeline.paused_until", "")

    def _enqueue_processing(self, meeting_id: int) -> int | None:
        m = self.store.get_meeting(meeting_id)
        if m is None or m.get("status") not in (MeetingStatus.RECORDED, MeetingStatus.INTERRUPTED):
            return None
        if not self.store.get(SPECS["pipeline.auto_start"]):
            return None
        jid = self.store.jobs.enqueue(meeting_id)
        self.launch_worker(light=False)
        return jid

    def launch_worker(self, light: bool = False) -> bool:
        kinds = LIGHT_JOB_KINDS if light else HEAVY_JOB_KINDS
        active = self.store.jobs.active(kinds=kinds, due_only=True)
        if not active or self.store.get(SPECS["pipeline.paused_manual"]):
            return False
        if not light and self.state != AppState.IDLE:
            return False
        if self.store.jobs.held_fresh(kinds=kinds):
            return False
        last = self._worker_spawned[light]
        if last is not None and time.monotonic() - last < WORKER_COOLDOWN_S:
            return False
        try:
            self.platform.spawn_detached(process.worker_command(light=light),
                                         process.worker_env(1 if light else self.store.get(SPECS["pipeline.torch_threads"])))
        except Exception as e:
            log.warning("serviço: worker%s não lançado: %s", " leve" if light else "", e)
            return False
        self._worker_spawned[light] = time.monotonic()
        return True

    def enqueue_index(self, meeting_id: int, reason: str = "edit", *, now: bool = False) -> None:
        from ..rag.index import EDIT_DELAY_S, enqueue_index

        with suppress(Exception):
            enqueue_index(self.store, meeting_id, reason, delay_s=0.0 if now else EDIT_DELAY_S)
            self.launch_worker(light=True)

    def mix_meeting_audio(self, meeting_id: int, t0_ms: int = 0, t1_ms: int | None = None) -> tuple[np.ndarray, int]:
        from .media_storage import mix_meeting_audio

        return mix_meeting_audio(self.store, meeting_id, t0_ms, t1_ms)

    def storage_stats(self) -> dict[str, Any]:
        from .media_storage import storage_stats

        return storage_stats(self.store)

    def create_backup(self, target_dir: str | None = None) -> dict[str, Any]:
        from .media_storage import create_backup

        return create_backup(self.store, target_dir)

    def shutdown(self) -> None:
        self._stop_tick_loop()
        if self.state != AppState.IDLE and self._session is not None:
            with suppress(Exception):
                self.stop_recording()
        self.live.shutdown()
        self.bus.close()
        with suppress(Exception):
            self.store.close()
