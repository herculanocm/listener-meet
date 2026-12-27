"""Consumidor único da fila de captura, reamostragem e persistência dos pedaços (F1.2, F6.20)."""
from __future__ import annotations

import queue
import sqlite3
import threading
import time
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import replace
from typing import Any

import numpy as np

from ..model import Health
from ..log import get_logger
from ..platform.base import CaptureHandle, Platform
from . import audio
from .chunker import ChannelChunker, RawChunk, Tap
from .clock import Clock, SessionClock
from .recording_types import CH_INDEX, CaptureSnapshot, ChannelState, RecordConfig, _Block, _Flags, _Msg, _Open, _Stop
from .reopen import ReopenMixin, _Lost
from .sinks import ChunkSink, EncodedChunk, RecorderSink
from .taps import TapFanout

log = get_logger("capture")
GAP_TOLERANCE_S = 0.25
DB_ALERT_AFTER_S = 30.0
QUEUE_WARN_BLOCKS = 50          # ~5 s de blocos de 100 ms à espera da thread de trabalho: "banco lento"


class _Pipeline:
    """Um canal na thread de trabalho: mono -> reamostragem com estado -> pedaços na taxa gravada."""

    def __init__(self, channel: str, sr_in: int, ch_in: int, target_rate: int, chunk_seconds: float,
                 on_chunk: Callable[[RawChunk], None], tap: Tap | None = None):
        self.channel = channel
        self.target = int(target_rate)
        self.chunker = ChannelChunker(channel, self.target, 1, on_chunk, chunk_seconds=chunk_seconds, gap_tolerance=GAP_TOLERANCE_S,
                                      tap=tap)
        self.sr_in = int(sr_in)
        self.ch_in = int(ch_in)
        self.resampler: audio.StreamResampler | None = None
        self.min_in = 1
        self._acc: list[np.ndarray] = []
        self._acc_n = 0
        self._acc_t = 0.0
        self._acc_silenced = False          # F4: um lote nunca mistura pausa ou mudo com fala (a marca vale para o lote todo)
        self.expected_t: float | None = None
        self._set_format(sr_in, ch_in)

    def _set_format(self, sr_in: int, ch_in: int) -> None:
        self.sr_in, self.ch_in = int(sr_in), int(ch_in)
        self.resampler = audio.StreamResampler(self.sr_in, self.target) if self.sr_in != self.target else None
        self.min_in = max(1, self.sr_in // 10)          # reamostra em lotes de ~100 ms (10 ms do proc-tap custa 7x)
        self.expected_t = None

    def set_input(self, sr_in: int, ch_in: int) -> None:
        """Fonte nova (troca de app): fecha a cauda da antiga; o chunker continua a mesma linha do tempo."""
        if (sr_in, ch_in) != (self.sr_in, self.ch_in):
            self.flush()
            self._set_format(sr_in, ch_in)
        else:
            self.flush()

    def feed(self, block: np.ndarray, t_rel: float, silenced: bool = False) -> None:
        mono = audio.to_mono(block)
        n = len(mono)
        if n == 0:
            return
        if self.expected_t is not None and t_rel - self.expected_t > GAP_TOLERANCE_S:
            self.flush()                                  # buraco: termina a cauda antes do silêncio
        if self._acc and silenced != self._acc_silenced:
            self._drain()                                 # pausa ou mudo mudou: o lote anterior sai com a marca dele
        if not self._acc:
            self._acc_t = t_rel
            self._acc_silenced = silenced
        self._acc.append(mono)
        self._acc_n += n
        self.expected_t = t_rel + n / self.sr_in
        if self._acc_n >= self.min_in:
            self._drain()

    def _drain(self) -> None:
        if not self._acc:
            return
        x = np.concatenate(self._acc) if len(self._acc) > 1 else self._acc[0]
        t = self._acc_t
        self._acc, self._acc_n = [], 0
        if self.resampler is None:
            self.chunker.write(x, t, silenced=self._acc_silenced)
            return
        lag = self.resampler.pending_in / self.sr_in       # entrada retida pelo filtro: a saída começa antes de `t`
        y = self.resampler.process(x)
        if len(y):
            self.chunker.write(y, t - lag, silenced=self._acc_silenced)

    def flush(self) -> None:
        self._drain()
        if self.resampler is not None:
            y = self.resampler.flush()
            if len(y):
                self.chunker.write(y, None, silenced=self._acc_silenced)   # contíguo ao que já saiu
        self.expected_t = None

    def close(self, end_rel: float) -> None:
        self.flush()
        self.chunker.close(end_rel)


class CaptureWorker(ReopenMixin):
    def __init__(self, platform: Platform, sink: RecorderSink, meeting_id: int, cfg: RecordConfig,
                 clock: Clock | None = None, *, inline_worker: bool = False, extra_sinks: Sequence[ChunkSink] = (),
                 before_system_loopback: Callable[[], object] | None = None,
                 before_reread: Callable[[], object] | None = None):
        self.platform = platform
        self.sink = sink
        self.extra_sinks = tuple(extra_sinks)
        self.before_system_loopback = before_system_loopback     # R8-01: chamado antes de abrir o loopback do sistema
        self.before_reread = before_reread                       # F5.3 (A-17): chamado antes de reler a lista do PortAudio
        self.meeting_id = meeting_id
        self.cfg = cfg
        self.clock: Clock = clock or SessionClock.start()
        self.L = ChannelState("L")
        self.R = ChannelState("R")
        self.paused = self.muted = False
        self.markers = 0
        self.warnings: list[str] = []
        self.source = cfg.source
        self.mic_device = cfg.mic_device                         # F5.3: o microfone pedido (None = acompanha o padrão)
        self.mic_open_id = ""                                    # o endpoint do microfone aberto agora (A-16)
        self.output_open_id = ""                                 # a saída do loopback do sistema aberta agora (A-21)
        self._l_handle: CaptureHandle | None = None
        self._r_handle: CaptureHandle | None = None
        self._l_sid = 0                                          # a fonte do canal L que a thread de trabalho conhece
        self._r_sid = 0                                          # a do canal R
        self._lost_sid: dict[str, int] = {}                      # a fonte de cada canal já marcada perdida (R-02, R-03)
        self._inline = inline_worker
        self._queue: queue.SimpleQueue[_Msg] = queue.SimpleQueue()
        self._worker: threading.Thread | None = None
        self._lock = threading.Lock()
        self._stopped = False
        self._next_source = 0
        # estado da thread de trabalho
        self._snap = CaptureSnapshot()
        self._pipes: dict[str, _Pipeline] = {}
        self._sources: dict[str, int] = {}
        self._w_paused = self._w_muted = self._w_cancel = False
        self._pending: deque[EncodedChunk] = deque()
        self._failed: list[EncodedChunk] = []
        self._failures = 0
        self._retry_at: float | None = None
        self._zeros = np.zeros(48000, np.float32)
        # F5.9: fanout de desvios de áudio em tempo real (ex.: vigia de eco), lido pela thread de trabalho
        self._taps = TapFanout()
        self.tap_errors = 0

    def set_tap(self, name: str, fn: Tap | None) -> None:
        """F5.9 (item 7): consumidor do desvio de áudio (ex.: vigia de eco), pelo nome; None o desliga."""
        self._taps.set(name, fn)

    def _tap(self, channel: str, start_frame: int, rate: int, block: np.ndarray, flags: int) -> None:
        """Chamado pelo chunker na thread de trabalho: O(1) e nunca derruba a gravação."""
        taps = self._taps
        if taps.empty:
            return
        try:
            taps(channel, start_frame, rate, block, flags)
        except Exception:
            self.tap_errors += 1
            if self.tap_errors == 1:
                log.exception("reunião %s: desvio de áudio falhou (a gravação segue; as próximas falhas só são contadas)",
                              self.meeting_id)

    def _join_worker(self) -> None:
        if self._worker is not None:
            self._worker.join()
            self._worker = None

    # ---------------------------------------------------------------- estado (thread da interface)
    def elapsed(self) -> float:
        return self.clock.rel()

    @property
    def snapshot(self) -> CaptureSnapshot:
        return self._snap

    def levels(self) -> dict[str, float]:
        lv = self._snap.levels
        return {"L": lv[0], "R": lv[1]}

    def health(self) -> dict[str, Health]:
        """Por canal: ok | warn | alert | muted | paused | off | lost; e `db`: ok | warn | alert (banco lento ou parado)."""
        now = self.clock.rel()
        snap = self._snap
        if snap.worker_failed:
            return {"L": Health.ALERT, "R": Health.ALERT, "db": self._db_health(now, snap)}
        out: dict[str, Health] = {}
        for st, alert_s in ((self.L, self.cfg.l_alert_seconds), (self.R, self.cfg.r_alert_seconds)):
            if st.name in snap.lost:                    # F5.9 (item 2): perdido antes de desligado (o que nunca abriu)
                out[st.name] = Health.LOST
            elif not st.active:
                out[st.name] = Health.OFF
            elif self.paused:
                out[st.name] = Health.PAUSED
            elif st.name == "L" and self.muted:
                out[st.name] = Health.MUTED
            else:
                silent = now - snap.last_signal[CH_INDEX[st.name]]
                warn_at = min(10.0, alert_s / 2.0)      # verde até 10 s (ou metade do limiar, se menor)
                out[st.name] = Health.OK if silent < warn_at else (Health.WARN if silent < alert_s else Health.ALERT)
        out["db"] = self._db_health(now, snap)
        return out

    def _db_health(self, now: float, snap: CaptureSnapshot) -> Health:
        if snap.pending and snap.pending_since is not None:
            return Health.WARN if now - snap.pending_since < DB_ALERT_AFTER_S else Health.ALERT
        if snap.unsaved:
            return Health.ALERT
        if self._queue.qsize() > QUEUE_WARN_BLOCKS:
            return Health.WARN
        return Health.OK

    # ---------------------------------------------------------------- fila
    def _post(self, msg: _Msg) -> None:
        if self._snap.worker_failed:
            return
        if self._inline:
            self._dispatch(msg)
        else:
            self._queue.put_nowait(msg)

    def _run(self) -> None:
        try:
            while True:
                timeout = None
                if self._pending and self._retry_at is not None:
                    timeout = max(0.0, self._retry_at - time.monotonic())
                try:
                    msg = self._queue.get(timeout=timeout)
                except queue.Empty:
                    self._flush_pending()
                    continue
                if self._dispatch(msg):
                    return
        except BaseException as exc:
            unsaved = tuple(chunk.key for chunk in self._failed) + tuple(chunk.key for chunk in self._pending)
            self._publish(worker_failed=True, unsaved=unsaved, levels=(0.0, 0.0))
            log.error("reunião %s: falha fatal na captura (%s)", self.meeting_id, type(exc).__name__)  # noqa: TRY400 (CP9)
        finally:
            try:
                self.sink.close_thread()
            except Exception as e:
                log.debug("fechar conexão da thread de trabalho: %s", type(e).__name__)

    def _dispatch(self, msg: _Msg) -> bool:
        match msg:
            case _Block():
                self._on_block(msg)
            case _Open():
                self._on_open(msg)
            case _Flags(paused=paused, muted=muted):
                self._w_paused, self._w_muted = paused, muted
            case _Lost():
                self._on_lost(msg)
            case _Stop():
                self._on_stop(msg)
                return True
        return False

    # ---------------------------------------------------------------- thread de trabalho
    def _publish(self, **changes: Any) -> None:
        self._snap = replace(self._snap, **changes)

    def _on_open(self, msg: _Open) -> None:
        self._sources[msg.channel] = msg.source
        pipe = self._pipes.get(msg.channel)
        if pipe is None:
            self._pipes[msg.channel] = _Pipeline(msg.channel, msg.sample_rate, msg.channels, self.cfg.target_rate,
                                                 self.cfg.chunk_seconds, self._on_raw_chunk, tap=self._tap)
        else:
            pipe.set_input(msg.sample_rate, msg.channels)
        if msg.channel in self._snap.lost:
            self._publish(lost=self._snap.lost - {msg.channel})

    def _on_lost(self, msg: _Lost) -> None:
        if self._sources.get(msg.channel, 0) != msg.source:   # F5.9 (item 2): a fonte 0 é o canal que nunca abriu
            return
        log.warning("canal %s: stream encerrada pelo sistema (%s)", msg.channel, msg.reason)
        self._publish(lost=self._snap.lost | {msg.channel})

    def _on_block(self, msg: _Block) -> None:
        if self._sources.get(msg.channel) != msg.source:
            return                                        # stream antiga depois de uma troca de fonte
        pipe = self._pipes.get(msg.channel)
        if pipe is None:
            return
        i = CH_INDEX[msg.channel]
        t_rel = self.clock.rel_from_perf(msg.t_perf)
        level = audio.rms(msg.data)
        silenced = self._w_paused or (self._w_muted and msg.channel == "L")
        snap = self._snap
        levels, last, blocks, sig = list(snap.levels), list(snap.last_signal), list(snap.blocks), list(snap.signal_ms)
        levels[i] = level
        blocks[i] += 1
        if level > self.cfg.silence_rms and not silenced:
            last[i] = t_rel
            sig[i] += len(msg.data) * 1000 // max(1, pipe.sr_in)       # A-32: "teve som" deixa de existir só em memória
        self._snap = replace(snap, levels=(levels[0], levels[1]), last_signal=(last[0], last[1]), blocks=(blocks[0], blocks[1]),
                             signal_ms=(sig[0], sig[1]))
        data = self._silence(len(msg.data)) if silenced else msg.data
        pipe.feed(data, t_rel, silenced)
        progress = list(self._snap.processed_ms)
        progress[i] = max(progress[i], round(1000 * (t_rel + len(data) / pipe.sr_in)))
        self._publish(processed_ms=(progress[0], progress[1]))

    def _silence(self, n: int) -> np.ndarray:
        if n > len(self._zeros):
            self._zeros = np.zeros(n, np.float32)
        return self._zeros[:n]

    def _on_raw_chunk(self, raw: RawChunk) -> None:
        if self._w_cancel:
            return
        if raw.silent or raw.data is None:
            flac = audio.silent_flac(raw.sample_rate, raw.frames)
        else:
            flac = audio.encode_flac(raw.data, raw.sample_rate)
        enc = EncodedChunk(self.meeting_id, raw.channel, raw.idx, round(raw.start_rel * 1000), raw.frames, raw.sample_rate,
                           raw.gap_frames, flac)
        for sink in self.extra_sinks:
            try:
                sink.write_chunk(enc)
            except Exception:
                log.exception("destino secundário falhou no pedaço %s", enc.key)
        self._pending.append(enc)
        self._publish(pending=len(self._pending), pending_since=self._snap.pending_since if self._snap.pending else self.clock.rel(),
                      drift={ch: p.chunker.drift_stats() for ch, p in self._pipes.items()})
        self._flush_pending()

    def _flush_pending(self, deadline: float | None = None) -> None:
        """Grava os pedaços pendentes em ordem; `OperationalError` espera com backoff (1, 2, 4... 30 s) e tenta de novo.
        Com `deadline` (ao parar), dorme e insiste até o prazo; sem ele, volta à fila e tenta no próximo despertar."""
        while self._pending:
            now = time.monotonic()
            if self._retry_at is not None and now < self._retry_at:
                if deadline is None:
                    return
                wait = min(self._retry_at - now, deadline - now)
                if wait <= 0:
                    return
                time.sleep(wait)
                continue
            enc = self._pending[0]
            try:
                self.sink.write_chunk(enc)
            except sqlite3.IntegrityError:
                log.exception("pedaço %s já existia no banco; mantendo o existente", enc.key)
                self._pending.popleft()
            except sqlite3.OperationalError as e:
                self._failures += 1
                backoff = min(30.0 * self.cfg.retry_base_s, self.cfg.retry_base_s * 2 ** (self._failures - 1))
                self._retry_at = time.monotonic() + backoff
                log.warning("banco não aceitou o pedaço %s (%s); %d pendente(s), nova tentativa em %.0f s",
                            enc.key, e, len(self._pending), backoff)
                self._publish(db_error=str(e), pending=len(self._pending))
                if deadline is None:
                    return
                continue
            except Exception as e:
                log.exception("pedaço %s não pôde ser gravado; retido em memória", enc.key)
                self._failed.append(self._pending.popleft())
                self._publish(db_error=str(e), pending=len(self._pending), unsaved=tuple(c.key for c in self._failed))
            else:
                self._pending.popleft()
                self._failures, self._retry_at = 0, None
                snap = self._snap
                chunks = list(snap.chunks)
                chunks[CH_INDEX[enc.channel]] += 1
                saved = list(snap.persisted_ms)
                saved[CH_INDEX[enc.channel]] = enc.t_start_ms + round(1000 * enc.frames / enc.sample_rate)
                self._publish(persisted_ms=(saved[0], saved[1]), chunks=(chunks[0], chunks[1]),
                              bytes_written=snap.bytes_written + len(enc.flac),
                              pending=len(self._pending), pending_since=None if not self._pending else snap.pending_since,
                              db_error="" if not self._pending else snap.db_error)

    def _on_stop(self, msg: _Stop) -> None:
        self._w_cancel = msg.cancel
        for pipe in self._pipes.values():
            pipe.close(msg.end_rel)
        if not msg.cancel:
            self._finish_pending()

    def _finish_pending(self) -> None:
        self._flush_pending(deadline=time.monotonic() + self.cfg.stop_timeout_s)
        unsaved = tuple(c.key for c in self._failed) + tuple(c.key for c in self._pending)
        self._publish(drift={ch: p.chunker.drift_stats() for ch, p in self._pipes.items()}, unsaved=unsaved,
                      pending=len(self._pending))
