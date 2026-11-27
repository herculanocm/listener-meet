"""O vídeo da reunião (F5.19 / F5.26 / F5.27): MP4 com H.264 e AAC pelo PyAV, sem Qt."""
from __future__ import annotations

import os
from collections.abc import Callable, Iterator, Sequence
from contextlib import suppress
from fractions import Fraction
from importlib.util import find_spec
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

import numpy as np

from ..log import get_logger
from ..rag.export import atomic_target
from ..screen_rec.codec import CODECS, pick_codec
from .audio import WRITE, AudioPlan, Tick, mixed_blocks, step
from .audio_source import Chunks
from .text import TextTrack, text_track_available

if TYPE_CHECKING:
    from ..store import Store
    from .cues import Screen, TextSample

log = get_logger("ui.media")

REFRESH_MS = 1000
X264 = {"preset": "veryfast", "tune": "stillimage", "crf": "26"}
KEYINT = 30
OTHER_BITRATE = 800_000
AAC_RATES = frozenset({8000, 11025, 12000, 16000, 22050, 24000, 32000, 44100, 48000})
AAC_FALLBACK = 48_000
AUDIO_BITRATE = 48_000
BT709, MPEG_RANGE = 1, 1


def video_available() -> bool:
    return find_spec("av") is not None


def offline_video_threads() -> int:
    return min(4, max(1, (os.cpu_count() or 2) // 2))


def frame_times(screens: Sequence[tuple[int, Screen]], duration_ms: int, refresh_ms: int = REFRESH_MS) -> Iterator[tuple[int, int]]:
    for i, (t, _screen) in enumerate(screens):
        end = screens[i + 1][0] if i + 1 < len(screens) else duration_ms
        k = t
        while k < end:
            yield k, i
            k += refresh_ms


def _video_stream(av: Any, out: Any, size: tuple[int, int], threads: int | None = None) -> Any:
    codec = pick_codec(av, size)
    stream = out.add_stream(codec, rate=Fraction(1000, REFRESH_MS))
    stream.width, stream.height = size
    stream.pix_fmt = "yuv420p"
    stream.time_base = Fraction(1, 1000)
    cc = stream.codec_context
    cc.time_base = Fraction(1, 1000)
    cc.thread_count = offline_video_threads() if threads is None else threads
    cc.gop_size = KEYINT
    with suppress(AttributeError, ValueError):
        cc.color_primaries, cc.color_trc, cc.colorspace, cc.color_range = BT709, BT709, BT709, MPEG_RANGE
    if codec == "libx264":
        stream.options = dict(X264)
    else:
        cc.bit_rate = OTHER_BITRATE
    return stream


def _audio_stream(av: Any, out: Any, rate: int) -> tuple[Any, Any]:
    target = rate if rate in AAC_RATES else AAC_FALLBACK
    stream = out.add_stream("aac", rate=target)
    stream.codec_context.layout = "mono"
    stream.bit_rate = AUDIO_BITRATE
    resampler = None if target == rate else av.AudioResampler(format="fltp", layout="mono", rate=target)
    return stream, resampler


class _Muxer:
    """Os quadros e o áudio para o contêiner: cada tela convertida uma vez."""

    def __init__(self, av: Any, out: Any, size: tuple[int, int], rate: int, render: Callable[[Screen], np.ndarray] | None = None,
                 threads: int | None = None):
        from av.video.reformatter import Colorspace

        self.av, self.out, self.rate, self.render = av, out, rate, render
        self.colorspace = Colorspace.ITU709
        self.video = _video_stream(av, out, size, threads)
        self.audio, self.resampler = _audio_stream(av, out, rate)
        self._screen: int | None = None
        self._frame: Any = None
        self.frames = 0

    def picture(self, t_ms: int, index: int, screen: Screen) -> None:
        if index != self._screen:
            if self.render is None:
                raise RuntimeError("as telas das legendas pedem o desenhista")
            self._frame = self.yuv(self.render(screen))
            self._screen = index
        self.encode(self._frame, t_ms)

    def yuv(self, rgb: np.ndarray) -> Any:
        frame = self.av.VideoFrame.from_ndarray(rgb, format="rgb24")
        return frame.reformat(format="yuv420p", dst_colorspace=self.colorspace, dst_color_range=MPEG_RANGE)

    def encode(self, frame: Any, t_ms: int) -> None:
        frame.pts = t_ms
        self._mux(self.video.encode(frame))
        self.frames += 1

    def sound(self, x: np.ndarray, pos: int) -> None:
        frame = self.av.AudioFrame.from_ndarray(x[None, :], format="fltp", layout="mono")
        frame.sample_rate = self.rate
        frame.pts = pos
        for f in self.resampler.resample(frame) if self.resampler is not None else (frame,):
            self._mux(self.audio.encode(f))

    def flush(self) -> None:
        self._mux(self.video.encode(None))
        if self.resampler is not None:
            for f in self.resampler.resample(None):
                self._mux(self.audio.encode(f))
        self._mux(self.audio.encode(None))

    def _mux(self, packets: Any) -> None:
        for packet in packets:
            self.out.mux(packet)


def _text_track(av: Any, out: Any, captions: Sequence[TextSample]) -> TextTrack | None:
    if not captions:
        return None
    if not text_track_available(av):
        log.warning("o PyAV desta máquina não tem o codificador mov_text: o vídeo sai sem a faixa de texto")
        return None
    return TextTrack(av, out, captions)


class Pictures(Protocol):
    def until(self, mux: _Muxer, limit_ms: int | None, check: Callable[[], None]) -> None: ...


class _Slides:
    def __init__(self, screens: Sequence[tuple[int, Screen]], duration_ms: int):
        self.screens = screens
        self.frames = frame_times(screens, duration_ms)
        self.pending = next(self.frames, None)

    def until(self, mux: _Muxer, limit_ms: int | None, check: Callable[[], None]) -> None:
        while self.pending is not None and (limit_ms is None or self.pending[0] < limit_ms):
            mux.picture(self.pending[0], self.pending[1], self.screens[self.pending[1]][1])
            check()
            self.pending = next(self.frames, None)


def write_video(store: Store, plan: AudioPlan, screens: Sequence[tuple[int, Screen]], render: Callable[[Screen], np.ndarray],
                target: Path, tick: Tick, size: tuple[int, int], captions: Sequence[TextSample] = (), *,
                threads: int | None = None) -> tuple[Path, int]:
    return write_pictures(store, plan, _Slides(screens, plan.duration_ms), target, tick, size, captions, render=render,
                          threads=threads)


def write_pictures(store: Store, plan: AudioPlan, pictures: Pictures, target: Path, tick: Tick, size: tuple[int, int],
                   captions: Sequence[TextSample] = (), *, render: Callable[[Screen], np.ndarray] | None = None,
                   threads: int | None = None) -> tuple[Path, int]:
    import av

    chunks = Chunks(store, plan.meeting_id, plan.rate)
    with mixed_blocks(plan, chunks, tick) as audio, atomic_target(target) as tmp:
        with av.open(str(tmp), "w", format="mp4", options={"movflags": "+faststart"}) as out:
            mux = _Muxer(av, out, size, plan.rate, render, threads)
            text = _text_track(av, out, captions)
            pos = 0

            def check() -> None:
                step(tick, WRITE, pos / max(1, plan.frames))

            for x in audio:
                mux.sound(x, pos)
                pos += len(x)
                done_ms = pos * 1000 // plan.rate
                pictures.until(mux, done_ms, check)
                if text is not None:
                    text.until(done_ms)
                step(tick, WRITE, pos / max(1, plan.frames))
            pictures.until(mux, None, check)
            if text is not None:
                text.until(None)
            mux.flush()
        step(tick, WRITE, 1.0)
    return target, mux.frames


__all__ = ["CODECS", "REFRESH_MS", "Pictures", "_Muxer", "_video_stream", "frame_times", "offline_video_threads",
           "pick_codec", "video_available", "write_pictures", "write_video"]
