"""Protocolo de entrega em fluxo HTTP com `Range`/`ETag` e decodificação sob demanda com LRU (F6.3, 1B.1-1B.2 / Contratos 6 e 7)."""
from __future__ import annotations

import struct
import threading
from collections import OrderedDict
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from weakref import WeakKeyDictionary

from ..model import AppState
from .media_storage import (
    WAVEFORM_BARS,
    WINDOW_SECONDS,
    AudioLayout,
    ChunkMissingError,
    compute_meeting_waveform,
    describe_meeting_audio,
    mix_window_pcm16_bytes,
    pcm_to_wav_bytes,
)

if TYPE_CHECKING:
    from .runtime import ServiceRuntime

STREAM_CHUNK_BYTES = 65_536
AUDIO_WINDOW_CACHE_MAX = 16   # F6.3 (1B.1): ~31 MB máximo em janelas PCM16 de 60 s a 16 kHz
WAVEFORM_CACHE_MAX = 8        # F6.3 (1B.2): até 8 reuniões em cache de forma de onda


class RangeNotSatisfiableError(ValueError):
    """Cabeçalho `Range` inválido ou fora dos limites do recurso (HTTP 416)."""

    def __init__(self, total: int, message: str = "faixa fora do arquivo") -> None:
        self.total = total
        super().__init__(message)


@dataclass(frozen=True, slots=True)
class StreamBody:
    """Resposta HTTP em fluxo por faixa de bytes (F6.3, Contrato 6; F6.8 `cache_control` para tela)."""

    total: int
    etag: str
    content_type: str
    iter_range: Callable[[int, int], Iterator[bytes]]
    cache_control: str = "private, no-cache"


class _MediaCaches:
    """Caches LRU em memória por `ServiceRuntime` indexados por ETag (F6.3, 1B.1-1B.2)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._windows: OrderedDict[tuple[str, int], bytes] = OrderedDict()
        self._waveforms: OrderedDict[str, tuple[int, dict[int, list[float]]]] = OrderedDict()

    def get_window(self, etag: str, win_idx: int) -> bytes | None:
        key = (etag, win_idx)
        with self._lock:
            data = self._windows.get(key)
            if data is not None:
                self._windows.move_to_end(key)
            return data

    def put_window(self, etag: str, win_idx: int, data: bytes) -> None:
        key = (etag, win_idx)
        with self._lock:
            if key in self._windows:
                self._windows[key] = data
                self._windows.move_to_end(key)
                return
            while len(self._windows) >= AUDIO_WINDOW_CACHE_MAX:
                self._windows.popitem(last=False)
            self._windows[key] = data

    def get_waveform(self, etag: str, bars: int) -> tuple[int, list[float]] | None:
        with self._lock:
            entry = self._waveforms.get(etag)
            if entry is None:
                return None
            dur_ms, by_bars = entry
            peaks = by_bars.get(bars)
            if peaks is None:
                return None
            self._waveforms.move_to_end(etag)
            return dur_ms, list(peaks)

    def put_waveform(self, etag: str, bars: int, dur_ms: int, peaks: list[float]) -> None:
        with self._lock:
            entry = self._waveforms.get(etag)
            if entry is None:
                while len(self._waveforms) >= WAVEFORM_CACHE_MAX:
                    self._waveforms.popitem(last=False)
                self._waveforms[etag] = (dur_ms, {bars: list(peaks)})
            else:
                entry[1][bars] = list(peaks)
                self._waveforms.move_to_end(etag)


_CACHES_LOCK = threading.Lock()
_CACHES: WeakKeyDictionary[ServiceRuntime, _MediaCaches] = WeakKeyDictionary()


def _caches_for(rt: ServiceRuntime) -> _MediaCaches:
    with _CACHES_LOCK:
        caches = _CACHES.get(rt)
        if caches is None:
            caches = _MediaCaches()
            _CACHES[rt] = caches
        return caches


def parse_byte_range(header: str | None, total: int) -> tuple[int, int] | None:
    """Valida `Range: bytes=...` e devolve `(start, end)` inclusivos, ou `None` sem cabeçalho."""
    if header is None or not header.strip():
        return None
    if total <= 0:
        raise RangeNotSatisfiableError(total)
    unit, sep, spec = header.strip().partition("=")
    if sep != "=" or unit.strip().lower() != "bytes" or "," in spec:
        raise RangeNotSatisfiableError(total)
    a_raw, dash, b_raw = spec.strip().partition("-")
    if dash != "-":
        raise RangeNotSatisfiableError(total)
    a_s, b_s = a_raw.strip(), b_raw.strip()
    if not a_s and not b_s:
        raise RangeNotSatisfiableError(total)
    if not a_s:
        if not b_s.isdigit():
            raise RangeNotSatisfiableError(total)
        suffix = int(b_s)
        if suffix <= 0:
            raise RangeNotSatisfiableError(total)
        return max(0, total - suffix), total - 1
    if not a_s.isdigit():
        raise RangeNotSatisfiableError(total)
    start = int(a_s)
    if start >= total:
        raise RangeNotSatisfiableError(total)
    if not b_s:
        return start, total - 1
    if not b_s.isdigit():
        raise RangeNotSatisfiableError(total)
    end = int(b_s)
    if start > end:
        raise RangeNotSatisfiableError(total)
    return start, min(end, total - 1)


def _wav_header(sample_rate: int, num_samples: int) -> bytes:
    """Cabeçalho WAV PCM 16-bit mono idêntico ao `pcm_to_wav_bytes` (F6.3, 1B.1)."""
    data_bytes = num_samples * 2
    return struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF", 36 + data_bytes, b"WAVE",
        b"fmt ", 16, 1, 1, int(sample_rate), int(sample_rate) * 2, 2, 16,
        b"data", data_bytes,
    )


def _short_clip_wav(rt: ServiceRuntime, meeting_id: int, query: dict[str, str]) -> tuple[str, bytes]:
    t0 = int(query["t0_ms"]) if query.get("t0_ms", "").isdigit() else 0
    t1 = int(query["t1_ms"]) if query.get("t1_ms", "").isdigit() else None
    raw_ch = query.get("channel", "").strip().upper()
    channel = raw_ch if raw_ch in ("L", "R") else None
    samples, sr = rt.mix_meeting_audio(meeting_id, t0, t1, channel=channel)
    return ("audio/wav", pcm_to_wav_bytes(samples, sr))


def _window_pcm_bytes(rt: ServiceRuntime, caches: _MediaCaches, layout: AudioLayout,
                      w_idx: int, win_samples: int) -> bytes:
    cached = caches.get_window(layout.etag, w_idx)
    if cached is not None:
        return cached
    s0 = w_idx * win_samples
    s1 = min(layout.total_samples, s0 + win_samples)
    try:
        pcm_bytes = mix_window_pcm16_bytes(rt.store, layout, s0, s1)
    except ChunkMissingError as exc:
        raise ConnectionResetError("reunião ou pedaço removido durante o fluxo") from exc
    caches.put_window(layout.etag, w_idx, pcm_bytes)
    return pcm_bytes


def stream_meeting_audio(rt: ServiceRuntime, meeting_id: int, query: dict[str, str],
                         headers: Mapping[str, str] | None = None) -> StreamBody | tuple[str, bytes]:
    """Entrega WAV completo em `StreamBody` sob demanda ou trecho curto (`t0_ms`/`t1_ms`/`channel`) (F6.3, 1B.1)."""
    del headers
    if any(k in query for k in ("t0_ms", "t1_ms", "channel")):
        return _short_clip_wav(rt, meeting_id, query)
    layout = describe_meeting_audio(rt.store, meeting_id)
    total = 44 + 2 * layout.total_samples
    header = _wav_header(layout.sample_rate, layout.total_samples)
    caches = _caches_for(rt)
    win_samples = max(1, WINDOW_SECONDS * layout.sample_rate)
    win_bytes_len = win_samples * 2

    def _iter_range(start: int, end: int) -> Iterator[bytes]:
        if start > end or total <= 0:
            return
        if start < 44:
            yield header[start:min(44, end + 1)]
        if end < 44 or layout.total_samples <= 0:
            return
        pcm_start, pcm_end = max(0, start - 44), end - 44
        w_first, w_last = pcm_start // win_bytes_len, pcm_end // win_bytes_len
        for w_idx in range(w_first, w_last + 1):
            # Reunião apagada no meio do fluxo encerra a conexão sem stack trace (Contrato 17)
            if rt.store.get_meeting(meeting_id) is None:
                raise ConnectionResetError("reunião removida durante o fluxo")
            win_bytes = _window_pcm_bytes(rt, caches, layout, w_idx, win_samples)
            w_off = w_idx * win_bytes_len
            view = memoryview(win_bytes)[max(0, pcm_start - w_off) : min(len(win_bytes), pcm_end - w_off + 1)]
            for off in range(0, len(view), STREAM_CHUNK_BYTES):
                yield bytes(view[off:off + STREAM_CHUNK_BYTES])

    return StreamBody(total=total, etag=layout.etag, content_type="audio/wav", iter_range=_iter_range)


def get_meeting_waveform(rt: ServiceRuntime, meeting_id: int, query: dict[str, str]) -> dict[str, Any]:
    """Forma de onda incremental por janela com cache LRU por ETag e adiamento gravando (F6.3, 1B.2 / Contrato 7)."""
    bars_raw = query.get("bars", str(WAVEFORM_BARS))
    bars = max(32, min(400, int(bars_raw))) if bars_raw.isdigit() else WAVEFORM_BARS
    layout = describe_meeting_audio(rt.store, meeting_id)
    caches = _caches_for(rt)
    cached = caches.get_waveform(layout.etag, bars)
    if cached is not None:
        dur_ms, peaks = cached
        return {"meeting_id": meeting_id, "duration_ms": dur_ms, "peaks": peaks}
    if rt.state != AppState.IDLE:
        return {"meeting_id": meeting_id, "duration_ms": layout.duration_ms, "peaks": [], "pending": True}
    try:
        dur_ms, peaks = compute_meeting_waveform(rt.store, layout, bars)
    except ChunkMissingError as exc:
        raise KeyError(f"reunião {meeting_id} não encontrada") from exc
    caches.put_waveform(layout.etag, bars, dur_ms, peaks)
    return {"meeting_id": meeting_id, "duration_ms": dur_ms, "peaks": peaks}


def list_meeting_screen_chunks(rt: ServiceRuntime, meeting_id: int) -> dict[str, Any]:
    """F6.8: lista metadados dos pedaços de tela gravada sem ler nenhum blob MP4."""
    if rt.store.get_meeting(meeting_id) is None:
        raise KeyError(f"reunião {meeting_id} não encontrada")
    chunks = [
        {
            "idx": int(c["idx"]),
            "t_start_ms": int(c["t_start_ms"]),
            "t_end_ms": int(c["t_end_ms"]),
            "frames": int(c["frames"]),
            "width": int(c["width"]),
            "height": int(c["height"]),
            "codec": str(c["codec"]),
            "bytes": int(c["bytes"]),
        }
        for c in rt.store.screen.list_chunks(meeting_id)
    ]
    return {"meeting_id": meeting_id, "chunks": chunks}


def stream_meeting_screen_chunk(rt: ServiceRuntime, meeting_id: int, idx: int) -> StreamBody:
    """F6.8: serve o MP4 fragmentado de um pedaço direto do SQLite (zero re-encode, `Cache-Control: no-store`, CP9)."""
    if rt.store.get_meeting(meeting_id) is None:
        raise KeyError(f"reunião {meeting_id} não encontrada")
    data = rt.store.screen.get_chunk(meeting_id, idx)
    if data is None:
        raise KeyError(f"pedaço de tela {idx} não encontrado")
    total = len(data)
    view = memoryview(data)

    def _iter_range(start: int, end: int) -> Iterator[bytes]:
        if start > end or total <= 0:
            return
        seg = view[start : end + 1]
        for off in range(0, len(seg), STREAM_CHUNK_BYTES):
            yield bytes(seg[off : off + STREAM_CHUNK_BYTES])

    return StreamBody(
        total=total,
        etag=f'"s{meeting_id}-{idx}-{total}"',
        content_type="video/mp4",
        iter_range=_iter_range,
        cache_control="no-store",
    )
