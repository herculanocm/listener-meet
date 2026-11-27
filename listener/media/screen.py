"""F5.27 (item 11): os tempos da tela gravada no vídeo exportado, puro e sem Qt."""
from __future__ import annotations

from bisect import bisect_right
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import accumulate
from typing import TYPE_CHECKING, Any

import numpy as np

if TYPE_CHECKING:
    from .cues import Screen

REFRESH_MS = 1000
PAUSE_GAP_MS = REFRESH_MS


@dataclass(frozen=True, slots=True, eq=False)
class Shot:
    key: tuple[int, int]
    rgb: np.ndarray = field(repr=False)


type ScreenState = Shot | None
type Read = Callable[[int], bytes | None]
type Decode = Callable[[bytes], Iterator[tuple[int, np.ndarray]]]


class FileClock:
    """Instante da sessão (ms) -> tempo do arquivo (ms)."""

    def __init__(self, spans: Sequence[tuple[int, int]]):
        self.spans = spans
        self.ends = [b for _a, b in spans]
        self.offsets = [0, *accumulate(b - a for a, b in spans)]

    @property
    def duration_ms(self) -> int:
        return self.offsets[-1]

    def at(self, t_ms: int) -> int | None:
        j = bisect_right(self.ends, t_ms)
        if j >= len(self.spans):
            return None
        a = self.spans[j][0]
        return self.offsets[j] + max(0, t_ms - a)


def _same(a: ScreenState, rgb: np.ndarray) -> bool:
    return a is not None and a.rgb.shape == rgb.shape and bool(np.array_equal(a.rgb, rgb))


def shots(chunks: Sequence[Mapping[str, Any]], read: Read, decode: Decode, clock: FileClock) -> Iterator[tuple[int, ScreenState]]:
    last: ScreenState = None
    yield 0, None
    for i, c in enumerate(chunks):
        t0, t1, idx = int(c["t_start_ms"]), int(c["t_end_ms"]), int(c["idx"])
        data = read(idx)
        if data is None:
            f = clock.at(t0)
            if f is None:
                return
            last = None
            yield f, None
            continue
        for n, (rel, rgb) in enumerate(decode(data)):
            f = clock.at(t0 + rel)
            if f is None:
                return
            if not _same(last, rgb):
                last = Shot((idx, n), rgb)
                yield f, last
        following = int(chunks[i + 1]["t_start_ms"]) if i + 1 < len(chunks) else None
        if following is None or following > t1:
            f = clock.at(t1)
            if f is None:
                return
            nxt = clock.at(following) if following is not None else None
            if nxt is not None and nxt - f < PAUSE_GAP_MS:
                continue
            last = None
            yield f, None


def moments(captions: Sequence[tuple[int, Screen]], screen: Iterator[tuple[int, ScreenState]], duration_ms: int,
            refresh_ms: int = REFRESH_MS) -> Iterator[tuple[int, int, ScreenState]]:
    if not captions:
        return
    ci = 0
    state: ScreenState = None
    pending = next(screen, None)
    last: int | None = None
    while True:
        t_caption = captions[ci + 1][0] if ci + 1 < len(captions) else duration_ms
        t_screen = pending[0] if pending is not None else duration_ms
        t = min(t_caption, t_screen, last + refresh_ms) if last is not None else 0
        if t >= duration_ms:
            return
        while ci + 1 < len(captions) and captions[ci + 1][0] <= t:
            ci += 1
        while pending is not None and pending[0] <= t:
            state = pending[1]
            pending = next(screen, None)
        yield t, ci, state
        last = t


__all__ = ["REFRESH_MS", "Decode", "FileClock", "Read", "ScreenState", "Shot", "moments", "shots"]
