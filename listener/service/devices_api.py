"""Rotas de dispositivos, prévia de monitores, troca em gravação, tela e teste de eco (Lote W1.2, sem Qt)."""
from __future__ import annotations

import io
import threading
import time
from contextlib import suppress
from typing import TYPE_CHECKING, Any

from ..config.defaults import SPECS
from ..model import DeviceReason, SourceKind
from .device_queue import ACTION_TIMEOUT_S, READ_TIMEOUT_S, DeviceQueueTimeoutError

if TYPE_CHECKING:
    from ..platform.base import AudioDevice
    from ..platform.screen_types import Frame
    from .runtime import ServiceRuntime


def _list_devices_impl(rt: ServiceRuntime) -> dict[str, Any]:
    ep = rt.platform.audio_endpoints()
    pa_mics = rt.platform.list_input_devices()
    default_mic = rt.platform.default_input_device()
    default_out_id = (ep.render_default if ep is not None and ep.render_default else None) or rt.platform.default_output_id()
    apps = rt.platform.list_playing_apps()
    monitors = rt.platform.monitors()
    # Durante a gravação o PortAudio não pode reiniciar sem derrubar o microfone; Core Audio (`ep.capture`) enxerga
    # fones plugados/desplugados na hora — inclusive lista vazia quando o único microfone é removido (F5.3 A-19, F6.6).
    if ep is not None:
        pa_by_id = {d.id: d for d in pa_mics}
        def_mic_id = ep.capture_default or (default_mic.id if default_mic is not None else "")
        mics = [
            {
                "id": e.id,
                "name": e.name or (pa.name if (pa := pa_by_id.get(e.id)) is not None else ""),
                "channels": pa.channels if (pa := pa_by_id.get(e.id)) is not None else 1,
                "sample_rate": pa.sample_rate if (pa := pa_by_id.get(e.id)) is not None else 16000,
                "is_default": bool(def_mic_id and e.id == def_mic_id),
            }
            for e in ep.capture
        ]
    else:
        mics = [
            {"id": d.id, "name": d.name, "channels": d.channels, "sample_rate": d.sample_rate,
             "is_default": default_mic is not None and d.id == default_mic.id}
            for d in pa_mics
        ]
    outputs = [{"id": e.id, "name": e.name, "is_default": bool(default_out_id and e.id == default_out_id)}
               for e in (ep.render if ep is not None else ())]
    return {
        "mics": mics,
        "outputs": outputs,
        "apps": [{"pid": a.pid, "exe": a.exe, "title": a.title, "suggested_title": a.suggested_title,
                  "is_meeting": a.is_meeting_app, "level": round(float(a.peak), 3)} for a in apps],
        "monitors": [{"key": m.key, "label": m.label, "width": m.rect.width, "height": m.rect.height,
                      "primary": m.primary} for m in monitors],
    }


def list_devices(rt: ServiceRuntime) -> dict[str, Any]:
    return rt.device_queue.call(lambda: _list_devices_impl(rt), timeout_s=READ_TIMEOUT_S, label="listar dispositivos")


def _find_mic_impl(rt: ServiceRuntime, device_id: str | None, *, allow_follow_none: bool = False) -> AudioDevice | None:
    from ..platform.base import AudioDevice

    if not device_id or device_id == "follow":
        return None if allow_follow_none else rt.platform.default_input_device()
    for d in rt.platform.list_input_devices():
        if d.id == device_id:
            return d
    ep = rt.platform.audio_endpoints()
    if ep is not None and (found := ep.mic(device_id)) is not None:
        return AudioDevice(found.id, found.name, "WASAPI", 1, 16000)
    return None if allow_follow_none else rt.platform.default_input_device()


def resolve_mic_label(rt: ServiceRuntime, rec: Any) -> str:
    """Rótulo amigável do microfone ativo (só na thread dos aparelhos; vai para a interface, nunca para o log)."""
    open_id = str(getattr(rec, "mic_open_id", "") or "")
    wanted = getattr(rec, "mic_device", None)
    ep = rt.platform.audio_endpoints()
    open_ep = ep.mic(open_id) if ep is not None and open_id else None
    name = (open_ep.name if open_ep is not None and open_ep.name else "")
    wanted_name = str(getattr(wanted, "name", "") or "") if wanted is not None else ""
    if not name and wanted_name:
        name = wanted_name
    if not name and open_id:
        name = next((d.name for d in rt.platform.list_input_devices() if d.id == open_id and d.name), "")
    if wanted is None:
        return f"Padrão ({name})" if name else "Padrão do sistema"
    return name or "Microfone"


def find_mic(rt: ServiceRuntime, device_id: str | None, *, allow_follow_none: bool = False) -> AudioDevice | None:
    return rt.device_queue.call(
        lambda: _find_mic_impl(rt, device_id, allow_follow_none=allow_follow_none),
        timeout_s=READ_TIMEOUT_S, label="buscar microfone",
    )


def on_auto_mic_switched(rt: ServiceRuntime, rec: Any, endpoint_id: str) -> None:
    """Atualiza o endpoint de mudo global após troca automática de microfone (na thread dos aparelhos, A-18)."""
    from ..platform.base import AudioDevice

    with suppress(Exception):
        mute_dev = None if rec.mic_device is None else (AudioDevice(endpoint_id, "", "", 1, 0) if endpoint_id else rec.mic_device)
        rt.platform.mic_mute().set_device(mute_dev, rec.muted)
    rt.hotkeys.skip_next_mute_read()


def on_device_state_changed(rt: ServiceRuntime, rec: Any) -> None:
    """Atualiza rótulo do microfone na sessão e publica `recording.state` após troca ou queda (na thread dos aparelhos)."""
    rt.set_session_mic_label(resolve_mic_label(rt, rec))
    rt.bus.publish("recording.state", rt.recording_snapshot())


def frame_to_jpeg(frame: Frame, width: int = 320, height: int = 180, quality: int = 72) -> bytes:
    """Converte um `Frame` BGRA em miniatura JPEG (prévia de monitor da F5.27)."""
    import numpy as np
    from PIL import Image

    w, h = frame.width, frame.height
    raw = np.frombuffer(frame.data, dtype=np.uint8).reshape(h, frame.stride)[:, :w * 4].reshape(h, w, 4)
    img = Image.fromarray(np.ascontiguousarray(raw[..., 2::-1]), "RGB")
    img.thumbnail((max(1, width), max(1, height)), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality)
    return buf.getvalue()


def monitor_preview_jpeg(rt: ServiceRuntime, monitor_key: str) -> bytes:
    mon = next((m for m in rt.platform.monitors() if m.key == monitor_key), None)
    if mon is None:
        raise KeyError("monitor não encontrado")
    frame = rt.platform.grab_screen(mon.rect)
    if frame is None:
        raise KeyError("prévia indisponível")
    return frame_to_jpeg(frame, 320, 180, 72)


def _close_test_handles(mic_handle: Any, r_handle: Any) -> None:
    if mic_handle is not None:
        with suppress(Exception):
            mic_handle.stop()
    if r_handle is not None:
        with suppress(Exception):
            r_handle.stop()


class _MicTestLease:
    """Coordena entrega e fechamento único dos handles de `test_mic_and_echo` entre a fila e o chamador."""

    __slots__ = ("_abandoned", "_closed", "_lock", "mic", "r")

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._abandoned = False
        self._closed = False
        self.mic: Any = None
        self.r: Any = None

    def attach(self, mic_handle: Any, r_handle: Any) -> bool:
        """Registra os handles na fila; se o chamador já abandonou por timeout, fecha-os já na thread dos aparelhos."""
        with self._lock:
            if self._abandoned or self._closed:
                self._closed = True
                close_now = True
            else:
                self.mic, self.r = mic_handle, r_handle
                close_now = False
        if close_now:
            _close_test_handles(mic_handle, r_handle)
            return False
        return True

    def abandon(self) -> bool:
        """Marca abandono no chamador; devolve True se os handles já estavam anexados e ainda abertos."""
        with self._lock:
            self._abandoned = True
            return (self.mic is not None or self.r is not None) and not self._closed

    def close_once(self) -> None:
        """Fecha cada handle no máximo uma vez, mesmo sob corrida entre a fila e o fallback."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            mic_handle, r_handle = self.mic, self.r
        if mic_handle is not None or r_handle is not None:
            _close_test_handles(mic_handle, r_handle)


def _close_lease(rt: ServiceRuntime, lease: _MicTestLease) -> None:
    try:
        rt.device_queue.call(lease.close_once, timeout_s=ACTION_TIMEOUT_S, label="encerrar teste de microfone")
    except DeviceQueueTimeoutError:
        lease.close_once()


def _open_test_handles(
    rt: ServiceRuntime, body: dict[str, Any], check_echo: bool, on_audio: Any, on_r: Any, lease: _MicTestLease,
) -> None:
    dev = _find_mic_impl(rt, body.get("mic_device_id"))
    mic_handle = rt.platform.open_mic(dev, 16000, on_audio)
    r_handle: Any = None
    if check_echo:
        with suppress(Exception):
            sk = str(body.get("source_kind") or SourceKind.SYSTEM)
            spid = int(body["source_pid"]) if body.get("source_pid") else None
            out_id = str(body.get("output_id") or "") or None
            r_handle = (rt.platform.open_app_loopback(spid, on_r) if sk == SourceKind.APP and spid
                        else rt.platform.open_system_loopback(on_r, output_id=out_id))
            r_handle.start()
    try:
        mic_handle.start()
    except BaseException:
        _close_test_handles(mic_handle, r_handle)
        raise
    lease.attach(mic_handle, r_handle)


def _evaluate_echo(rt: ServiceRuntime, merged: Any, r_samples: list[Any], r_handle: Any) -> dict[str, Any]:
    import numpy as np

    from ..capture.align import estimate_offset
    from ..capture.audio import resample, to_mono

    r_rate = getattr(r_handle, "sample_rate", None) if r_handle is not None else None
    if not r_samples or not r_rate:
        return {"status": "no_output", "detected": False, "correlation": None, "offset_ms": None,
                "message": "Eco: a saída não entregou áudio durante o teste (nada tocando?)."}
    r_mono = resample(to_mono(np.concatenate(r_samples)), int(r_rate), 16000)
    res = estimate_offset(merged, r_mono, 16000)
    if res is None:
        return {"status": "insufficient", "detected": False, "correlation": None, "offset_ms": None,
                "message": "Eco: sinal insuficiente para testar (fale e deixe a saída tocando)."}
    corr = float(res["correlation"])
    limit = float(rt.store.get(SPECS["capture.echo_corr_min"]))
    detected = corr >= limit
    corr_txt = f"{corr:.2f}".replace(".", ",")
    msg = (f"Eco: seu microfone está ouvindo a reunião (correlação {corr_txt}, atraso aproximado "
           f"{res['offset_ms']:.0f} ms). Use fone ou marque 'Sala presencial'." if detected
           else f"Sem eco: o microfone não ouve a saída (correlação {corr_txt}).")
    return {"status": "echo" if detected else "ok", "detected": detected, "correlation": round(corr, 3),
            "offset_ms": round(float(res["offset_ms"]), 1), "message": msg}


def test_mic_and_echo(rt: ServiceRuntime, body: dict[str, Any]) -> dict[str, Any]:
    """Abre e fecha os handles na thread dos aparelhos; o `sleep` roda fora da fila para não derrubar `/api/devices`."""
    import numpy as np

    from ..capture.audio import rms

    seconds = max(0.2, min(5.0, float(body.get("seconds") or 3.0)))
    check_echo = bool(body.get("check_echo", True))
    samples: list[np.ndarray] = []
    r_samples: list[np.ndarray] = []

    def on_audio(data: np.ndarray, _ts: float) -> None:
        samples.append(np.asarray(data, dtype=np.float32).reshape(-1))

    def on_r(data: np.ndarray, _ts: float) -> None:
        r_samples.append(np.asarray(data, dtype=np.float32))

    lease = _MicTestLease()
    try:
        rt.device_queue.call(
            lambda: _open_test_handles(rt, body, check_echo, on_audio, on_r, lease),
            timeout_s=ACTION_TIMEOUT_S, label="testar microfone",
        )
    except BaseException:
        if lease.abandon() and not rt.device_queue.post(lease.close_once, wait_s=0.2):
            lease.close_once()
        raise
    try:
        time.sleep(seconds)
    finally:
        _close_lease(rt, lease)
    merged = np.concatenate(samples) if samples else np.zeros(0, dtype=np.float32)
    level = float(rms(merged)) if len(merged) else 0.0
    peak = float(np.max(np.abs(merged))) if len(merged) else 0.0
    echo = _evaluate_echo(rt, merged, r_samples, lease.r) if check_echo else None
    return {"ok": True, "rms": round(level, 4), "peak": round(peak, 4), "has_signal": level > 0.004, "echo": echo}


def _apply_recording_device_switch(rt: ServiceRuntime, rec: Any, body: dict[str, Any]) -> tuple[dict[str, Any] | None, bool | None]:
    from ..capture.recorder import SourceSpec
    from ..platform.base import AudioDevice

    mic_res: dict[str, Any] | None = None
    source_switched: bool | None = None
    if "mic_device_id" in body:
        raw_id = body.get("mic_device_id")
        dev = _find_mic_impl(rt, str(raw_id) if raw_id is not None else None, allow_follow_none=True)
        if dev is None and raw_id and raw_id != "follow":
            dev = AudioDevice(str(raw_id), "", "", 1, 0)
        sw = rec.switch_mic(dev, reason=DeviceReason.USER, strict=False)
        if sw.ok:
            with suppress(Exception):
                mute_dev = None if dev is None else (AudioDevice(sw.endpoint_id, "", "", 1, 0) if sw.endpoint_id else dev)
                rt.platform.mic_mute().set_device(mute_dev, rec.muted)
            rt.hotkeys.skip_next_mute_read()
        rt.set_session_mic_label(resolve_mic_label(rt, rec))
        mic_res = {"ok": sw.ok, "endpoint_id": sw.endpoint_id, "message": sw.message}
    if "source_kind" in body or "output_id" in body:
        sk = str(body.get("source_kind") or SourceKind.SYSTEM)
        out_id = str(body.get("output_id") or "")
        ep = rt.platform.audio_endpoints()
        out_ep = ep.output(out_id) if ep is not None and out_id else None
        default_lbl = f"Sistema inteiro: {out_ep.name}" if out_ep is not None else "Sistema inteiro"
        spec = SourceSpec(
            kind=sk,
            pid=int(body["source_pid"]) if body.get("source_pid") else None,
            exe=str(body.get("source_exe") or ""),
            label=str(body.get("source_label") or (default_lbl if sk == SourceKind.SYSTEM else "App")),
            output_id=out_id,
        )
        source_switched = bool(rec.switch_source(spec))
    return mic_res, source_switched


def switch_recording_devices(rt: ServiceRuntime, body: dict[str, Any]) -> dict[str, Any]:
    sess = rt.active_session()
    rec = sess.recorder
    mic_res: dict[str, Any] | None = None
    source_switched: bool | None = None
    if "mic_device_id" in body or "source_kind" in body or "output_id" in body:
        mic_res, source_switched = rt.device_queue.call(
            lambda: _apply_recording_device_switch(rt, rec, body),
            timeout_s=ACTION_TIMEOUT_S, label="trocar dispositivo",
        )
    if "is_in_room" in body:
        rt.store.meetings.set_in_room(sess.meeting_id, bool(body["is_in_room"]))
    snap = rt.recording_snapshot()
    rt.bus.publish("recording.state", snap)
    mic_ok = mic_res is None or bool(mic_res["ok"])
    src_ok = source_switched is None or bool(source_switched)
    ok = mic_ok and src_ok
    res: dict[str, Any] = {"ok": ok, "mic": mic_res, "source_switched": source_switched, "recording": snap}
    if not ok:
        res["error"] = (str(mic_res.get("message") or "Não foi possível trocar o microfone")
                        if not mic_ok and mic_res is not None
                        else "Não foi possível trocar a saída de áudio")
    return res


def control_recording_screen(rt: ServiceRuntime, body: dict[str, Any]) -> dict[str, Any]:
    sess = rt.active_session()
    action = str(body.get("action") or "").strip().lower()
    key = str(body.get("monitor_key") or "").strip()
    if action == "stop" or (not action and not key):
        rt.screen.stop_screen()
        rt.set_session_screen_monitor(None)
    else:
        if not key:
            raise ValueError("informe o monitor a gravar")
        if not rt.screen.switch(key):
            raise ValueError("monitor não encontrado para gravar a tela")
        rt.set_session_screen_monitor(key)
    del sess
    snap = rt.recording_snapshot()
    rt.bus.publish("recording.state", snap)
    return {"ok": True, "recording": snap, **rt.screen.snapshot()}
