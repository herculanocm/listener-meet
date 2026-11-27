"""O áudio da reunião para exportar (F5.19, itens 1, 2 e 7), sem Qt."""
from __future__ import annotations

import errno
import tempfile
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

from ..rag.export import atomic_target
from .audio_source import Chunks, pause_intervals

if TYPE_CHECKING:
    from ..store import Store

BLOCK_MS = 10_000
CEILING = 0.89
PEAK, WRITE = "peak", "write"
WRITE_FAILED = "a gravação do arquivo falhou no meio (o disco pode estar cheio)"

type Tick = Callable[[str, float], bool]


class ExportCancelledError(Exception):
    """O `Tick` pediu para parar: o temporário sai e nada fica no destino."""


class MediaWriteError(OSError):
    """A gravação falhou no meio ou o arquivo não abriu para gravar; o texto não leva o caminho."""

    def __init__(self, reason: str = WRITE_FAILED):
        super().__init__(errno.EIO, reason)


def step(tick: Tick, stage: str, fraction: float) -> None:
    if tick(stage, fraction):
        raise ExportCancelledError


@dataclass(frozen=True, slots=True)
class AudioFormat:
    key: str
    label: str
    ext: str
    sf_format: str
    subtype: str
    options: tuple[tuple[str, str | float], ...] = ()

    @property
    def dialog_filter(self) -> str:
        return f"{self.label} (*{self.ext})"


FORMATS = (AudioFormat("mp3", "MP3", ".mp3", "MP3", "MPEG_LAYER_III", (("bitrate_mode", "VARIABLE"), ("compression_level", 0.4))),
           AudioFormat("flac", "FLAC, sem perda", ".flac", "FLAC", "PCM_16"),
           AudioFormat("wav", "WAV", ".wav", "WAV", "PCM_16"))


def available_formats() -> tuple[AudioFormat, ...]:
    import soundfile as sf

    have = sf.available_formats()
    return tuple(f for f in FORMATS if f.sf_format in have and f.subtype in sf.available_subtypes(f.sf_format))


def format_for(path: str, chosen: AudioFormat, formats: Sequence[AudioFormat]) -> tuple[str, AudioFormat]:
    ext = Path(path).suffix.lower()
    for f in formats:
        if f.ext == ext:
            return path, f
    return path + chosen.ext, chosen


@dataclass(frozen=True, slots=True)
class AudioPlan:
    meeting_id: int
    rate: int
    channels: tuple[str, ...]
    spans: tuple[tuple[int, int], ...]
    pauses: tuple[tuple[int, int | None], ...]
    end_ms: int

    @property
    def duration_ms(self) -> int:
        return sum(b - a for a, b in self.spans)

    @property
    def frames(self) -> int:
        return sum(_sample(b, self.rate) - _sample(a, self.rate) for a, b in self.spans)


def _sample(t_ms: int, rate: int) -> int:
    return round(t_ms * rate / 1000)


def sound_spans(end_ms: int, pauses: Sequence[tuple[int, int | None]]) -> tuple[tuple[int, int], ...]:
    out: list[tuple[int, int]] = []
    t = 0
    for a, b in sorted(pauses, key=lambda p: p[0]):
        if a >= end_ms:
            break
        if a > t:
            out.append((t, a))
        t = end_ms if b is None else max(t, b)
    if t < end_ms:
        out.append((t, end_ms))
    return tuple(out)


def plan_audio(store: Store, meeting_id: int) -> AudioPlan | None:
    stats = store.chunk_stats(meeting_id)
    channels = tuple(ch for ch in ("L", "R") if ch in stats)
    if not channels:
        return None
    rate = max(int(stats[ch]["sr"] or 16000) for ch in channels)
    end = max(int(stats[ch]["t1"] or 0) for ch in channels)
    pauses = tuple(pause_intervals(store.list_events(meeting_id)))
    return AudioPlan(int(meeting_id), rate, channels, sound_spans(end, pauses), pauses, end)


def blocks(plan: AudioPlan, chunks: Chunks, gain: float = 1.0, block_ms: int = BLOCK_MS) -> Iterator[np.ndarray]:
    scale = np.float32(gain)
    for a, b in plan.spans:
        t = a
        while t < b:
            e = min(b, t + block_ms)
            s0, s1 = _sample(t, plan.rate), _sample(e, plan.rate)
            out = np.zeros(s1 - s0, np.float32)
            for ch in plan.channels:
                out += chunks.window(ch, s0, s1)
            if gain != 1.0:
                out *= scale
            yield out
            t = e


def gain_for(peak: float) -> float:
    return 1.0 if peak <= CEILING else CEILING / peak


def measure_peak(plan: AudioPlan, chunks: Chunks, tick: Tick) -> float:
    step(tick, PEAK, 0.0)
    top = 0.0
    done = 0
    for x in blocks(plan, chunks):
        if x.size:
            top = max(top, float(np.max(np.abs(x))))
        done += len(x)
        step(tick, PEAK, done / max(1, plan.frames))
    return top


@contextmanager
def mixed_blocks(plan: AudioPlan, chunks: Chunks, tick: Tick, block_ms: int = BLOCK_MS) -> Iterator[Iterator[np.ndarray]]:
    step(tick, PEAK, 0.0)
    top = 0.0
    done = 0
    sizes: list[int] = []
    with tempfile.TemporaryFile(mode="w+b", prefix="listener-mix-") as raw:
        for x in blocks(plan, chunks, 1.0, block_ms):
            if x.size:
                top = max(top, float(np.max(np.abs(x))))
                raw.write(memoryview(np.ascontiguousarray(x, dtype="<f4")).cast("B"))
            sizes.append(len(x))
            done += len(x)
            step(tick, PEAK, done / max(1, plan.frames))
        raw.seek(0)
        gain = gain_for(top)

        def replay() -> Iterator[np.ndarray]:
            scale = np.float32(gain)
            for n in sizes:
                if n == 0:
                    yield np.zeros(0, np.float32)
                    continue
                buf = raw.read(n * 4)
                if len(buf) != n * 4:
                    raise MediaWriteError
                arr = np.frombuffer(buf, dtype="<f4").astype(np.float32, copy=True)
                if gain != 1.0:
                    arr *= scale
                yield arr

        yield replay()


def write_audio(store: Store, plan: AudioPlan, target: Path, fmt: AudioFormat, tick: Tick) -> Path:
    import soundfile as sf

    chunks = Chunks(store, plan.meeting_id, plan.rate)
    with mixed_blocks(plan, chunks, tick) as audio, atomic_target(target) as tmp:
        done = 0
        try:
            with sf.SoundFile(str(tmp), "w", samplerate=plan.rate, channels=1, format=fmt.sf_format, subtype=fmt.subtype,
                              **dict(fmt.options)) as f:
                for x in audio:
                    f.write(x)
                    done += len(x)
                    step(tick, WRITE, done / max(1, plan.frames))
        except (sf.SoundFileError, AssertionError) as e:
            raise MediaWriteError from e
        step(tick, WRITE, 1.0)
    return target


__all__ = ["BLOCK_MS", "CEILING", "FORMATS", "PEAK", "WRITE", "WRITE_FAILED", "AudioFormat", "AudioPlan",
           "ExportCancelledError", "MediaWriteError", "Tick", "available_formats", "blocks", "format_for", "gain_for",
           "measure_peak", "mixed_blocks", "plan_audio", "sound_spans", "step", "write_audio"]
