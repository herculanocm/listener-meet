"""Gravador de uma reunião em dois canais. A interface controla dispositivos, pausa, mudo e marcadores.
Os callbacks só enfileiram mensagens para o consumidor em worker.py. Reabertura e troca em reopen.py.
"""
from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

import numpy as np

from ..log import get_logger
from ..model import DeviceReason, EventType, LostReason, MeetingStatus, SourceKind
from ..platform.base import AudioDevice, CaptureHandle, ErrorCallback, log_id
from .recording_types import (
    CaptureSnapshot, DeviceSwitch, RecordConfig, SourceSpec, _Block, _Flags, _Open, _Stop,
)
from .reopen import _Lost
from .worker import CaptureWorker

__all__ = ["CaptureSnapshot", "DeviceSwitch", "RecordConfig", "Recorder", "SourceSpec"]

log = get_logger("capture")

REREAD_REFUSED = "o sistema de áudio não releu os dispositivos (outro som aberto no app?)"
STOPPED_TEXT = "a gravação já parou"


class Recorder(CaptureWorker):
    def start(self) -> None:
        errors = self.cfg.validate()
        if errors:
            raise ValueError("configuração de captura inválida: " + "; ".join(errors))
        if not self._inline:
            self._worker = threading.Thread(target=self._run, name="capture-worker", daemon=False)
            self._worker.start()
        self.sink.add_event(self.meeting_id, self._ms(), EventType.START, {"source": str(self.source.kind), "exe": self.source.exe})
        err = self._try_open_mic(self.mic_device, strict=False)
        if err is not None:
            self._warn(f"microfone não iniciou: {err}")
            self._mark_lost("L", err, LostReason.NEVER_OPENED)  # F5.9 (item 2): perdido, e tentado de novo a cada 5 s
        elif self.mic_device is not None and self.mic_open_id != self.mic_device.id:
            self._device_event("L", DeviceReason.MISSING)       # o escolhido não está: o padrão no lugar (A-16)
        wanted = self.source
        if not self._open_source(wanted) and wanted.kind != SourceKind.NONE:
            self._output_lost(f"{wanted.log_text()} não abriu", LostReason.NEVER_OPENED)
        elif self.source.kind != wanted.kind:
            self._source_event(DeviceReason.FALLBACK)     # F5.9 (item 4): o app sem loopback: gravando o sistema inteiro

    def _new_source_id(self) -> int:
        self._next_source += 1
        return self._next_source

    def _audio_callback(self, channel: str, source: int) -> Callable[[np.ndarray, float], None]:
        def cb(block: np.ndarray, t_first_perf: float) -> None:
            self._post(_Block(channel, source, block, t_first_perf))
        return cb

    def _error_callback(self, channel: str, source: int) -> ErrorCallback:
        def cb(reason: str) -> None:
            self._post(_Lost(channel, source, reason))
        return cb

    def _reread(self) -> bool:
        """U-043 (A-01) e F5.3 (A-17): relê a lista do PortAudio quando o sistema mudou desde a última leitura: o gancho
        `before_reread` solta antes quem mais a segura (o player) e o nosso microfone fecha logo antes do reinício. True
        quando relida; a abertura segue com a lista que já havia quando não."""
        try:
            if not self.platform.audio_devices_changed():
                return False
            self._call_hook(self.before_reread, "o aviso antes de reler os dispositivos")
            return self.platform.refresh_audio_devices(1 if self._l_handle is not None else 0, release=self._drop_mic)
        except Exception as e:
            log.debug("reler os dispositivos: %s", e)
            return False

    def _drop_mic(self) -> None:
        old, self._l_handle = self._l_handle, None
        self.mic_open_id = ""                             # R-01: nada aberto até a próxima abertura dar certo
        if old is not None:
            old.stop()                                    # um callback tardio do antigo é ignorado pelo id da fonte

    def _try_open_mic(self, device: AudioDevice | None, strict: bool) -> str | None:
        """Abre `device` (None = o padrão) no canal L: None quando abriu; senão o motivo. O formato vai para a thread de
        trabalho antes do `start()` (M-06)."""
        sid = self._new_source_id()
        try:
            handle = self.platform.open_mic(device, self.cfg.mic_rate, self._audio_callback("L", sid),
                                            self._error_callback("L", sid), strict=strict)
        except Exception as e:
            return str(e) or type(e).__name__
        self._l_sid = sid
        self._post(_Open("L", sid, handle.sample_rate, handle.channels))
        try:
            handle.start()
        except Exception as e:
            handle.stop()
            reason = str(e) or type(e).__name__
            self._mark_lost("L", reason)                  # R-02: o `_Open` já tirou o canal de "perdido"
            return reason
        self._l_handle = handle
        self.mic_open_id = handle.device_id
        self.L.active = True
        self.L.detail = f"microfone {log_id(self.mic_open_id)}" + (" (acompanha o padrão)" if self.mic_device is None else "")
        return None

    def _opened_mic(self) -> AudioDevice | None:
        """O aparelho que grava agora, pelo endpoint aberto (o pedido pode ser outro: o escolhido ausente abre o padrão)."""
        if self._l_handle is None or not self.mic_open_id:
            return None
        return AudioDevice(self.mic_open_id, "", "", 1, 0)

    def _portaudio_knows(self, device: AudioDevice | None) -> bool:
        """A-17: o pedido está na leitura atual do PortAudio (o padrão: nada mudou desde ela). Na dúvida, sim: abre direto."""
        try:
            if device is None:
                return not self.platform.audio_devices_changed()
            return any(d.id == device.id for d in self.platform.list_input_devices())
        except Exception as e:
            log.debug("lista do sistema de áudio: %s", e)
            return True

    def switch_mic(self, device: AudioDevice | None, *, reason: str = DeviceReason.USER, strict: bool = True) -> DeviceSwitch:
        """F5.3 (A-17): troca o microfone sem parar a gravação, na thread da interface; `device` None acompanha o padrão do
        Windows (A-20). Com `strict=False`, o pedido que não está abre o padrão e segue pedido (A-16). Falhou, o anterior
        volta; o buraco vira silêncio pelo chunker e chega aos desvios de áudio como `GAP`."""
        with self._lock:
            if self._stopped:
                return DeviceSwitch(False, message=STOPPED_TEXT)
            prev, recording = self.mic_device, self._opened_mic()
            self.mic_device = device
            err = self._swap_mic(device, strict)
            if err is None:
                self.L.last_reopen = self.clock.rel()     # a reabertura de 5 s não corre atrás de uma troca que deu certo
            else:
                self.mic_device = prev
                self._restore_mic(recording)
            if self._l_handle is not None:                # o pedido, ou o anterior de volta: o episódio perdido acaba
                self._channel_back(self.L)
        if err is None:
            self._device_event("L", reason)
        else:
            log.warning("reunião %s: troca do microfone para %s (%s) falhou: %s", self.meeting_id,
                        log_id(device.id) if device else "o padrão", reason, err)
        return DeviceSwitch(err is None, self.mic_open_id, err or "")

    def _swap_mic(self, device: AudioDevice | None, strict: bool) -> str | None:
        """None quando o pedido abriu; senão o motivo (o anterior pode ter fechado: `_restore_mic` o reabre)."""
        if self._portaudio_knows(device):
            self._drop_mic()                              # A-15: o anterior fecha antes de abrir
            err = self._try_open_mic(device, strict)
            if err is None or not self._reread():         # o índice era de uma leitura velha: relê e tenta de novo
                return err
            return self._try_open_mic(device, strict)
        if not self._reread():                            # chegou depois da leitura, ou o padrão mudou
            return REREAD_REFUSED                         # o anterior segue aberto, sem buraco
        return self._try_open_mic(device, strict)

    def _restore_mic(self, recording: AudioDevice | None) -> None:
        """A-17: a troca falhou e o anterior fechou: volta o aparelho que GRAVAVA, pelo endpoint aberto e estrito (R-01: no
        `back` o pedido é o próprio que acabou de falhar; no "acompanha", o padrão novo, que também falhou); não abriu, o
        padrão. Falhou também, o canal fica perdido e a reabertura de 5 em 5 s (M-09) segue tentando."""
        if self._l_handle is not None:
            return
        err = self._try_open_mic(recording, strict=True)
        if err is not None and recording is not None:
            err = self._try_open_mic(None, strict=False)
        if err is not None:
            self._warn(f"microfone não voltou depois da troca: {err}")
            self._mark_lost("L", err)

    def _open_source(self, spec: SourceSpec) -> bool:
        self.R.active = False
        sid = self._new_source_id()
        cb, err = self._audio_callback("R", sid), self._error_callback("R", sid)
        handle: CaptureHandle | None
        try:
            if spec.kind == SourceKind.APP and spec.pid:
                handle = self.platform.open_app_loopback(spec.pid, cb, err)
                self.R.detail = spec.log_text()           # vai para o log e os eventos: sem o título da janela
            elif spec.kind == SourceKind.SYSTEM:
                self._before_system()
                handle = self.platform.open_system_loopback(cb, err, output_id=spec.output_id or None)
                self.R.detail = spec.log_text()           # A-22: a saída pelo id, nunca pelo nome do aparelho
            else:
                self._r_handle = None
                self.R.detail = "sem saída"
                return False
        except Exception as e:
            self._warn(f"saída ({spec.kind}) não iniciou: {e}")
            if spec.kind != SourceKind.APP:
                self._r_handle = None
                return False
            try:
                self._before_system()                     # a troca automática também capta o sistema inteiro (R8-01)
                handle = self.platform.open_system_loopback(cb, err)
                self.R.detail = "sistema inteiro (fallback)"
                self._fallback_pid = spec.pid             # F5.9 (item 4): a raiz que falhou não é tentada de novo
                spec = SourceSpec(SourceKind.SYSTEM, fallback_exe=spec.exe, system_fallback=True)
            except Exception as e2:
                self._warn(f"loopback do sistema não iniciou: {e2}")
                self._r_handle = None
                return False
        self._r_handle = handle
        self.output_open_id = handle.device_id
        self._r_sid = sid
        self._post(_Open("R", sid, handle.sample_rate, handle.channels))
        try:
            handle.start()
        except Exception as e:                            # R-03: quem chamou decide (a anterior de volta ou a reabertura)
            self._drop_source()
            self._warn(f"saída ({spec.kind}) não começou: {e}")
            return False
        self.source = spec
        self.R.active = True
        return True

    def _drop_source(self) -> None:
        """A-15: o handle do R fecha antes de outro abrir (com o anterior vivo, o `PyAudio()` novo leria a lista antiga)."""
        old, self._r_handle = self._r_handle, None
        self.output_open_id = ""                          # R-03: nada aberto até a próxima abertura dar certo
        if old is not None:
            old.stop()                                    # um callback tardio da antiga é ignorado pelo id da fonte

    @property
    def output_open(self) -> bool:
        """O canal R tem um loopback aberto agora (a tela diz se a troca que falhou deixou a fonte anterior)."""
        return self._r_handle is not None

    def _before_system(self) -> None:
        """R8-01: o loopback do sistema inteiro vai abrir; quem criou o gravador cala antes o que o app toca."""
        self._call_hook(self.before_system_loopback, "o aviso antes do loopback do sistema")

    def _call_hook(self, hook: Callable[[], object] | None, what: str) -> None:
        if hook is None:
            return
        try:
            hook()
        except Exception as e:  # o gancho nunca impede a gravação
            log.warning("reunião %s: %s falhou: %s", self.meeting_id, what, e)

    def switch_source(self, spec: SourceSpec, reason: str = DeviceReason.USER) -> bool:
        """Troca a fonte do canal R sem parar; o buraco entre uma e outra é preenchido com silêncio. F5.3: o anterior fecha
        antes (A-15); entre saídas do sistema inteiro o evento é `device_change` (outro aparelho, A-21), entre tipos de
        fonte, `source_change`. A nova que não abre devolve a anterior, de qualquer tipo; sem nenhuma, o canal fica perdido e
        a reabertura de 5 em 5 s tenta a anterior (R-03). F5.9 (item 4): a troca manual monta um `SourceSpec` sem
        `fallback_exe`, o que encerra a volta ao app (D-067); o app pedido que cai no sistema sai como `fallback`."""
        with self._lock:
            if self._stopped:
                return False
            prev = self.source
            device_only = spec.kind == prev.kind == SourceKind.SYSTEM and spec.system_fallback == prev.system_fallback
            self._drop_source()
            ok = self._open_source(spec)
            if ok or self._open_source(prev):
                self._channel_back(self.R)                # a pedida, ou a anterior de volta: o episódio perdido acaba
            else:
                self._output_lost(f"{spec.log_text()} e {prev.log_text()} não abriram")
        if ok and device_only:
            self._device_event("R", reason)
        elif ok:
            self._source_event(DeviceReason.FALLBACK if self.source.kind != spec.kind else reason)
        log.info("reunião %s: fonte do canal R trocada para %s em %d ms (%s)", self.meeting_id, spec.log_text(), self._ms(),
                 "aberta" if ok else "não abriu")
        return ok

    def _source_event(self, reason: str) -> None:
        """`source_change` (A-21): o tipo da fonte do R; F5.9 (item 4): com o motivo (`user`, `fallback`, `back`) e, gravando o
        sistema no lugar do app que não abriu, o `fallback_exe` que a volta procura. Nunca o título da janela."""
        src = self.source
        self.sink.add_event(self.meeting_id, self._ms(), EventType.SOURCE_CHANGE,
                            {"kind": str(src.kind), "exe": src.exe, "pid": src.pid, "output_id": src.output_id,
                             "follows": src.follows, "reason": str(reason), "fallback_exe": src.fallback_exe})

    def reopen_output(self, reason: str) -> bool:
        """F5.3 (A-20, A-16): reabre o sistema inteiro na saída pedida (o padrão mudou, a escolhida sumiu ou voltou)."""
        if self.source.kind != SourceKind.SYSTEM:
            return False                                  # o loopback de um app segue o app em qualquer saída
        return self.switch_source(self.source, reason)

    def _device_event(self, channel: str, reason: str) -> None:
        """F5.3 (A-21, A-22): `device_change` com o canal, o endpoint aberto, se acompanha o padrão e o motivo; quando o
        aberto não é o pedido, o pedido vai junto e o motivo é `missing`. Nunca o nome do aparelho."""
        if channel == "L":
            wanted, opened, follows = (self.mic_device.id if self.mic_device else ""), self.mic_open_id, self.mic_device is None
        else:
            wanted, opened, follows = self.source.output_id, self.output_open_id, self.source.follows
        data: dict[str, Any] = {"channel": channel, "endpoint_id": log_id(opened), "follows": follows, "reason": str(reason)}
        if wanted and opened != wanted:
            data |= {"wanted_id": log_id(wanted), "reason": str(DeviceReason.MISSING)}
        self.sink.add_event(self.meeting_id, self._ms(), EventType.DEVICE_CHANGE, data)
        log.info("reunião %s: canal %s no endpoint %s em %d ms (%s%s)", self.meeting_id, channel, data["endpoint_id"],
                 self._ms(), data["reason"], ", acompanha o padrão" if follows else "")

    def pause(self) -> None:
        if not self.paused:
            self.paused = True
            self._post(_Flags(True, self.muted))
            self.sink.add_event(self.meeting_id, self._ms(), EventType.PAUSE, {})
            log.info("reunião %s: gravação pausada em %d ms", self.meeting_id, self._ms())

    def resume(self) -> None:
        if self.paused:
            self.paused = False
            self._post(_Flags(False, self.muted))
            self.sink.add_event(self.meeting_id, self._ms(), EventType.RESUME, {})
            log.info("reunião %s: gravação retomada em %d ms", self.meeting_id, self._ms())

    def set_muted(self, muted: bool, source: str = "app") -> None:
        if muted != self.muted:
            self.muted = muted
            self._post(_Flags(self.paused, muted))
            self.sink.add_event(self.meeting_id, self._ms(), EventType.MUTE if muted else EventType.UNMUTE, {"source": source})
            log.info("reunião %s: microfone %s em %d ms (pelo %s)", self.meeting_id, "mudo" if muted else "de volta", self._ms(), source)

    def mark(self, note: str = "", t_ms: int | None = None, origin: str | None = None) -> int:
        """Marcador agora ou num instante já gravado (com `origin` opcional no evento); mesmo sink/evento lido pela ata."""
        t_ms = self._ms() if t_ms is None else max(0, int(t_ms))
        marker_id = self.sink.add_marker(self.meeting_id, t_ms, note)
        data: dict[str, Any] = {"note": note, "marker_id": marker_id}
        if origin:
            data["origin"] = origin
        self.sink.add_event(self.meeting_id, t_ms, EventType.MARKER, data)
        self.markers += 1
        log.info("reunião %s: marcador %s em %d ms (%s; nota com %d caractere(s))", self.meeting_id, marker_id, t_ms,
                 origin or "atalho", len(note))                  # a nota é texto do usuário: só o tamanho
        return t_ms

    def stop(self) -> dict[str, Any]:
        """Para as streams, enfileira o fechamento e espera a fila esvaziar (até `stop_timeout_s` se o banco falhar)."""
        with self._lock:
            if self._stopped:
                return self.stats()
            self._stopped = True
            end_rel = self.clock.rel()
            self._stop_handles()
            self._post(_Stop(end_rel, cancel=False))
        self._join_worker()
        if self._snap.worker_failed:
            self._finish_pending()
        snap = self._snap
        status = MeetingStatus.RECORDED
        if snap.worker_failed:
            status = MeetingStatus.INTERRUPTED
            self._warn("A captura de áudio foi interrompida.", EventType.ERROR, code="capture_worker_failed")
        if snap.unsaved:
            status = MeetingStatus.INTERRUPTED
            msg = f"{len(snap.unsaved)} pedaço{'s' if len(snap.unsaved) > 1 else ''} sem gravar no banco: {', '.join(snap.unsaved)}"
            self.warnings.append(msg)
            log.error("reunião %s: %s (%s)", self.meeting_id, msg, snap.db_error)
            self.sink.add_event(self.meeting_id, round(end_rel * 1000), EventType.ERROR,
                                {"message": msg, "unsaved": list(snap.unsaved), "db_error": snap.db_error})
        self.sink.add_event(self.meeting_id, round(end_rel * 1000), EventType.STOP, self.stats_light())
        self.sink.finish_meeting(self.meeting_id, round(end_rel * 1000), status)
        log.info("reunião %s parada em %.1f s (%s): %s", self.meeting_id, end_rel, status, self.stats_light())
        return self.stats()

    def cancel(self) -> None:
        with self._lock:
            if not self._stopped:
                self._stopped = True
                self._stop_handles()
                self._post(_Stop(self.clock.rel(), cancel=True))
        self._join_worker()
        self.sink.delete_meeting(self.meeting_id)

    @property
    def stopped(self) -> bool:
        return self._stopped

    def _stop_handles(self) -> None:
        for h in (self._l_handle, self._r_handle):
            if h is not None:
                h.stop()
        self._l_handle = self._r_handle = None

    def stats_light(self) -> dict[str, Any]:
        snap = self._snap
        return {**snap.progress(),
                "chunks": {"L": snap.chunks[0], "R": snap.chunks[1]}, "bytes": snap.bytes_written, "markers": self.markers,
                **{f"gaps_{ch}": snap.drift[ch]["gap_frames"] if ch in snap.drift else None for ch in ("L", "R")},
                "signal_ms": {"L": snap.signal_ms[0], "R": snap.signal_ms[1]},      # F5.11 (A-32): vai no evento `stop`
                "drift": dict(snap.drift), "pending": snap.pending, "unsaved": list(snap.unsaved)}

    def stats(self) -> dict[str, Any]:
        s = self.stats_light()
        s.update({"meeting_id": self.meeting_id, "duration_s": round(self.clock.rel(), 1), "warnings": list(self.warnings),
                  "source": str(self.source.kind), "source_detail": self.R.detail})
        return s

    def _ms(self) -> int:
        return round(self.clock.rel() * 1000)

    def _warn(self, msg: str, type_: EventType = EventType.WARNING, **data: Any) -> None:
        self.warnings.append(msg)
        log.warning("reunião %s: %s", self.meeting_id, msg)
        try:
            self.sink.add_event(self.meeting_id, self._ms(), type_, {"message": msg, **data})
        except Exception as e:
            log.debug("evento de aviso não gravado: %s", e)
