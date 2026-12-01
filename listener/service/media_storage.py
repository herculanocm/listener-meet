"""Decodificação WAV, cálculo de waveform, estatísticas de armazenamento e backup do banco (F6, U-010, U-200)."""
from __future__ import annotations

import io
import math
import shutil
import sqlite3
import wave
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..capture.audio import decode_flac, resample
from ..log import get_logger

if TYPE_CHECKING:
    import numpy as np

    from ..store import Store
    from ..store.audio import ChunkMeta

log = get_logger("service.storage")

WAVEFORM_BARS = 160
WINDOW_SECONDS = 60


class ChunkMissingError(RuntimeError):
    """Pedaço de áudio desapareceu durante a decodificação em fluxo (F6.3, 1B.1)."""


@dataclass(frozen=True, slots=True)
class AudioLayout:
    """Metadados do áudio misto completo sem decodificar nenhum FLAC (F6.3, 1B.1 / Contrato 6)."""

    meeting_id: int
    duration_ms: int
    sample_rate: int
    total_samples: int
    nchunks: int
    max_idx: int
    etag: str
    sr_l: int
    n_l: int
    sr_r: int
    n_r: int
    chunks_l: tuple[ChunkMeta, ...]
    chunks_r: tuple[ChunkMeta, ...]


def _in_meeting_range(chunk: ChunkMeta, dur_ms: int) -> bool:
    t0 = int(chunk["t_start_ms"])
    frames = int(chunk["frames"])
    sr = int(chunk["sample_rate"])
    # Mesma condição SQL de `AudioRepo.get_chunks_range(..., 0, dur_ms)` com divisão inteira
    return sr > 0 and t0 < dur_ms and (t0 + (frames * 1000) // sr) > 0


def describe_meeting_audio(store: Store, meeting_id: int) -> AudioLayout:
    """Calcula duração em amostras, taxa e ETag somente a partir dos metadados dos pedaços (F6.3, 1B.1)."""
    m = store.get_meeting(meeting_id)
    if m is None:
        raise KeyError(f"reunião {meeting_id} não encontrada")
    dur = int(m.get("duration_ms") or 0)
    all_chunks = store.list_chunks(meeting_id)
    nchunks = len(all_chunks)
    max_idx = max((int(c.get("idx") or 0) for c in all_chunks), default=-1)
    etag = f'"a{meeting_id}-{nchunks}-{max_idx}-{dur}"'
    chunks_l = tuple(c for c in all_chunks if c.get("channel") == "L" and _in_meeting_range(c, dur)) if dur > 0 else ()
    chunks_r = tuple(c for c in all_chunks if c.get("channel") == "R" and _in_meeting_range(c, dur)) if dur > 0 else ()
    sr_l = int(chunks_l[0]["sample_rate"]) if chunks_l else 16000
    n_l = max(0, round(dur * sr_l / 1000)) if chunks_l else 0
    sr_r = int(chunks_r[0]["sample_rate"]) if chunks_r else 16000
    n_r = max(0, round(dur * sr_r / 1000)) if chunks_r else 0
    sr = sr_l if n_l > 0 else sr_r
    return AudioLayout(
        meeting_id=meeting_id, duration_ms=dur, sample_rate=sr, total_samples=max(n_l, n_r),
        nchunks=nchunks, max_idx=max_idx, etag=etag,
        sr_l=sr_l, n_l=n_l, sr_r=sr_r, n_r=n_r, chunks_l=chunks_l, chunks_r=chunks_r,
    )


def _intersecting_chunks(chunks: tuple[ChunkMeta, ...], sr_ch: int, n_ch: int, s0: int, s1: int) -> list[ChunkMeta]:
    end_ch = min(s1, n_ch)
    if s0 >= end_ch or not chunks:
        return []
    matched: list[ChunkMeta] = []
    for c in chunks:
        c_sr = int(c["sample_rate"])
        c_frames = int(c["frames"])
        c_start = round(int(c["t_start_ms"]) * sr_ch / 1000)
        c_len = c_frames if c_sr == sr_ch else math.ceil(c_frames * sr_ch / c_sr) + 16
        a_out, a_in = max(0, c_start), max(0, -c_start)
        c_end = min(n_ch, a_out + max(0, c_len - a_in))
        if a_out < end_ch and c_end > s0:
            matched.append(c)
    return matched


def _decode_chunk_slice(store: Store, meeting_id: int, channel: str, chunk: ChunkMeta,
                        sr_ch: int, n_ch: int, s0: int, end_ch: int) -> tuple[int, int, np.ndarray] | None:
    row = store.audio.get_chunk(meeting_id, channel, int(chunk["idx"]))
    if row is None:
        raise ChunkMissingError(f"pedaço ausente: reunião {meeting_id} canal {channel}")
    samples, sr_dec = decode_flac(row["flac"])
    if sr_dec != sr_ch:
        samples = resample(samples, sr_dec, sr_ch)
    c_start = round(int(chunk["t_start_ms"]) * sr_ch / 1000)
    a_out, a_in = max(0, c_start), max(0, -c_start)
    length = min(len(samples) - a_in, n_ch - a_out)
    ov0, ov1 = max(s0, a_out), min(end_ch, a_out + length)
    if length <= 0 or ov1 <= ov0:
        return None
    src0 = a_in + (ov0 - a_out)
    return ov0 - s0, ov1 - s0, samples[src0:src0 + (ov1 - ov0)]


def _accumulate_channel(store: Store, meeting_id: int, channel: str, chunks: tuple[ChunkMeta, ...],
                        sr_ch: int, n_ch: int, s0: int, s1: int, out: np.ndarray) -> None:
    import numpy as np

    end_ch = min(s1, n_ch)
    matched = _intersecting_chunks(chunks, sr_ch, n_ch, s0, end_ch)
    if not matched:
        return
    if len(matched) == 1:
        sl = _decode_chunk_slice(store, meeting_id, channel, matched[0], sr_ch, n_ch, s0, end_ch)
        if sl is not None:
            dst0, dst1, seg = sl
            seg *= 0.75
            out[dst0:dst1] += seg
        return
    ch_buf = np.zeros(end_ch - s0, dtype=np.float32)
    for chunk in matched:
        sl = _decode_chunk_slice(store, meeting_id, channel, chunk, sr_ch, n_ch, s0, end_ch)
        if sl is not None:
            dst0, dst1, seg = sl
            ch_buf[dst0:dst1] = seg
    ch_buf *= 0.75
    out[:len(ch_buf)] += ch_buf


def mix_window_float(store: Store, layout: AudioLayout, s0: int, s1: int) -> np.ndarray:
    """Decodifica e mistura apenas os pedaços que cruzam a janela `[s0, s1)` (F6.3, 1B.1)."""
    import numpy as np

    s1 = min(layout.total_samples, s1)
    if s1 <= s0:
        return np.zeros(0, dtype=np.float32)
    out = np.zeros(s1 - s0, dtype=np.float32)
    _accumulate_channel(store, layout.meeting_id, "L", layout.chunks_l, layout.sr_l, layout.n_l, s0, s1, out)
    _accumulate_channel(store, layout.meeting_id, "R", layout.chunks_r, layout.sr_r, layout.n_r, s0, s1, out)
    np.clip(out, -1.0, 1.0, out=out)
    return out


def float_to_pcm16_bytes(samples: np.ndarray) -> bytes:
    """Converte float32 clipado (`-1..1`) para PCM16 little-endian idêntico ao `pcm_to_wav_bytes` (F6.3, 1B.1)."""
    import numpy as np

    buf = np.array(samples, dtype=np.float32, copy=True)
    np.clip(buf, -1.0, 1.0, out=buf)
    buf *= 32767.0
    pcm16 = buf.astype("<i2")
    del buf
    return pcm16.tobytes()


def mix_window_pcm16_bytes(store: Store, layout: AudioLayout, s0: int, s1: int) -> bytes:
    """Decodifica, mistura e converte a janela `[s0, s1)` direto para PCM16 sem cópia intermediária (F6.3, 1B.1)."""
    out = mix_window_float(store, layout, s0, s1)
    out *= 32767.0
    pcm16 = out.astype("<i2")
    del out
    return pcm16.tobytes()


def compute_meeting_waveform(store: Store, layout: AudioLayout, bars: int = WAVEFORM_BARS) -> tuple[int, list[float]]:
    """Calcula picos normalizados janela a janela sem montar o PCM inteiro em memória (F6.3, 1B.2)."""
    import numpy as np

    total, sr = layout.total_samples, layout.sample_rate
    duration_ms = round(total * 1000 / sr) if (total > 0 and sr > 0) else 0
    if total <= 0 or bars <= 0:
        return duration_ms, []
    step = max(1, total // bars)
    n_bars = min(bars, (total + step - 1) // step)
    raw_peaks = [0.0] * n_bars
    win_samples = max(1, WINDOW_SECONDS * sr)
    for s0 in range(0, total, win_samples):
        s1 = min(total, s0 + win_samples)
        has_l = bool(_intersecting_chunks(layout.chunks_l, layout.sr_l, layout.n_l, s0, s1))
        has_r = bool(_intersecting_chunks(layout.chunks_r, layout.sr_r, layout.n_r, s0, s1))
        if not has_l and not has_r:
            continue
        seg = mix_window_float(store, layout, s0, s1)
        abs_seg = np.abs(seg)
        b0, b1 = s0 // step, min(n_bars - 1, (s1 - 1) // step)
        for b in range(b0, b1 + 1):
            val = float(np.max(abs_seg[max(s0, b * step) - s0 : min(s1, (b + 1) * step) - s0]))
            if val > raw_peaks[b]:
                raw_peaks[b] = val
    top = max(raw_peaks, default=0.0)
    return duration_ms, [round(p / top, 3) if top > 1e-6 else 0.0 for p in raw_peaks]


def pcm_to_wav_bytes(samples: np.ndarray, sample_rate: int) -> bytes:
    """Converte float32 mono (-1..1) em WAV PCM 16-bit para `<audio>` na interface."""
    import numpy as np

    clipped = np.clip(samples, -1.0, 1.0)
    pcm16 = (clipped * 32767.0).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(int(sample_rate))
        wf.writeframes(pcm16.tobytes())
    return buf.getvalue()


def compute_waveform(samples: np.ndarray, bars: int = WAVEFORM_BARS) -> list[float]:
    """Calcula envelope normalizado (0..1) para a barra do player."""
    import numpy as np

    if not len(samples) or bars <= 0:
        return []
    step = max(1, len(samples) // bars)
    peaks: list[float] = []
    for i in range(0, len(samples), step):
        seg = samples[i:i + step]
        if len(seg):
            peaks.append(float(np.max(np.abs(seg))))
        if len(peaks) >= bars:
            break
    top = max(peaks, default=0.0)
    return [round(p / top, 3) if top > 1e-6 else 0.0 for p in peaks]


def mix_meeting_audio(store: Store, meeting_id: int, t0_ms: int = 0, t1_ms: int | None = None, *,
                      channel: str | None = None) -> tuple[np.ndarray, int]:
    import numpy as np

    from ..store.playback import decode_range

    m = store.get_meeting(meeting_id)
    if m is None:
        raise KeyError(f"reunião {meeting_id} não encontrada")
    dur = int(m.get("duration_ms") or 0)
    end = dur if t1_ms is None else (min(dur, int(t1_ms)) if dur > 0 else int(t1_ms))
    if end <= t0_ms:
        return np.zeros(0, dtype=np.float32), 16000
    if channel in ("L", "R"):
        return decode_range(store, meeting_id, channel, t0_ms, end)
    left, sr_l = decode_range(store, meeting_id, "L", t0_ms, end)
    right, sr_r = decode_range(store, meeting_id, "R", t0_ms, end)
    sr = sr_l if len(left) else sr_r
    n = max(len(left), len(right))
    if n == 0:
        return np.zeros(0, dtype=np.float32), sr
    out = np.zeros(n, dtype=np.float32)
    if len(left):
        out[:len(left)] += left * 0.75
    if len(right):
        out[:len(right)] += right * 0.75
    return np.clip(out, -1.0, 1.0), sr


def storage_stats(store: Store) -> dict[str, Any]:
    """U-010: tamanho por arquivo (principal, áudio mensal, tela mensal) + projeção mensal."""
    base = store.base_dir
    files: list[dict[str, Any]] = []
    total = audio_total = screen_total = main_total = 0
    for p in sorted(base.glob("listener*.db")):
        size = p.stat().st_size if p.exists() else 0
        kind = "audio" if "audio" in p.name else ("screen" if "screen" in p.name else "main")
        files.append({"name": p.name, "kind": kind, "bytes": size})
        total += size
        if kind == "audio":
            audio_total += size
        elif kind == "screen":
            screen_total += size
        else:
            main_total += size
    audio_months = max(1, sum(1 for f in files if f["kind"] == "audio"))
    projected_month = round((audio_total + screen_total) / audio_months) if (audio_total + screen_total) else 0
    usage = shutil.disk_usage(base)
    return {
        "total_bytes": total,
        "main_bytes": main_total,
        "audio_bytes": audio_total,
        "screen_bytes": screen_total,
        "projected_monthly_bytes": projected_month,
        "disk_free_bytes": usage.free,
        "disk_total_bytes": usage.total,
        "files": files,
        "schema_version": store.schema_version(),
    }


def create_backup(store: Store, target_dir: str | None = None) -> dict[str, Any]:
    """U-010: cópia consistente via `sqlite3.Connection.backup` do banco principal e arquivos anexos."""
    stamp = datetime.now().astimezone().strftime("%Y%m%d-%H%M%S")
    dest = Path(target_dir) if target_dir else (store.base_dir / "backups" / f"backup-{stamp}")
    dest.mkdir(parents=True, exist_ok=True)
    copied: list[dict[str, Any]] = []
    total_bytes = 0
    for src_path in sorted(store.base_dir.glob("listener*.db")):
        out_path = dest / src_path.name
        with sqlite3.connect(f"file:{src_path}?mode=ro", uri=True) as src_conn, sqlite3.connect(out_path) as dst_conn:
            src_conn.backup(dst_conn)
        size = out_path.stat().st_size
        total_bytes += size
        copied.append({"name": src_path.name, "bytes": size})
    log.info("serviço: backup concluído (%d arquivo(s), %d bytes)", len(copied), total_bytes)
    return {"files": copied, "total_bytes": total_bytes, "created_at": stamp, "folder_name": dest.name}
