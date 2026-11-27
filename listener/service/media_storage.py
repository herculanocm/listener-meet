"""Decodificação WAV, cálculo de waveform, estatísticas de armazenamento e backup do banco (F6, U-010, U-200)."""
from __future__ import annotations

import io
import shutil
import sqlite3
import wave
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..log import get_logger

if TYPE_CHECKING:
    import numpy as np

    from ..store import Store

log = get_logger("service.storage")

WAVEFORM_BARS = 160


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
