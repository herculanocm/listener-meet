"""As legendas do vídeo da reunião (F5.19 / F5.26), puro: sem Qt, sem banco e sem threads."""
from __future__ import annotations

import itertools
from bisect import bisect_right
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from itertools import accumulate
from math import ceil

from .audio_source import audio_ms

MAX_CHARS = 110
MIN_CUE_MS = 1200
HOLD_MS = 1500
CONTEXT_MS = 10_000


@dataclass(frozen=True, slots=True)
class Speech:
    t_start_ms: int
    t_end_ms: int
    name: str
    role: str
    text: str
    color: int = 0


@dataclass(frozen=True, slots=True)
class Cue:
    start_ms: int
    end_ms: int
    name: str
    role: str
    text: str
    color: int = 0

    @property
    def speaker(self) -> tuple[str, str, int]:
        return self.name, self.role, self.color


@dataclass(frozen=True, slots=True)
class Screen:
    current: int | None = None
    previous: int | None = None
    previous_live: bool = False


IDLE = Screen()


@dataclass(frozen=True, slots=True)
class TextSample:
    start_ms: int
    end_ms: int
    lines: tuple[str, ...]


def caption_line(cue: Cue) -> str:
    who = f"{cue.name} — {cue.role}" if cue.role else cue.name
    return f"{who}: {cue.text}"


def split_text(text: str, max_chars: int = MAX_CHARS) -> list[str]:
    words = text.split()
    if not words:
        return []
    total = len(" ".join(words))
    planned = ceil(total / max(1, max_chars))
    target = total / planned
    out: list[str] = []
    current: list[str] = []
    size = 0
    for word in words:
        extra = len(word) + (1 if current else 0)
        if current and (size + extra > max_chars or (size >= target and len(out) < planned - 1)):
            out.append(" ".join(current))
            current, size, extra = [], 0, len(word)
        current.append(word)
        size += extra
    out.append(" ".join(current))
    return out


def _parts(speech: Speech, max_chars: int) -> list[tuple[int, int, str]]:
    parts = split_text(speech.text, max_chars)
    t0 = int(speech.t_start_ms)
    span = max(0, int(speech.t_end_ms) - t0)
    weights = list(accumulate(len(p) + 1 for p in parts))
    total = weights[-1] if weights else 1
    starts = [0, *weights[:-1]]
    return [(t0 + span * a // total, t0 + span * b // total, p) for a, b, p in zip(starts, weights, parts, strict=True)]


def build_cues(speeches: Iterable[Speech], pauses: Sequence[tuple[int, int | None]], duration_ms: int,
               max_chars: int = MAX_CHARS) -> list[Cue]:
    raw: list[Cue] = []
    for s in speeches:
        for a, b, text in _parts(s, max_chars):
            start, end = audio_ms(a, pauses), min(audio_ms(b, pauses), duration_ms)
            if start < duration_ms:
                raw.append(Cue(start, max(start, end), s.name, s.role, text, s.color))
    raw.sort(key=lambda c: (c.start_ms, c.end_ms))
    out: list[Cue] = []
    for i, c in enumerate(raw):
        following = raw[i + 1].start_ms if i + 1 < len(raw) else duration_ms
        end = c.end_ms
        if following > c.start_ms:
            end = max(end, min(c.start_ms + MIN_CUE_MS, following))
        end = min(end, duration_ms)
        if end > c.start_ms:
            out.append(Cue(c.start_ms, end, c.name, c.role, c.text, c.color))
    return out


class ScreenIndex:
    def __init__(self, cues: Sequence[Cue]):
        self.cues = cues
        self.starts = [c.start_ms for c in cues]
        self.reach = list(accumulate((c.end_ms for c in cues), max))

    def screen_at(self, t_ms: int) -> Screen:
        j = bisect_right(self.starts, t_ms) - 1
        while j >= 0 and self.reach[j] + HOLD_MS > t_ms:
            if self.cues[j].end_ms + HOLD_MS > t_ms:
                return self._with_previous(j, t_ms)
            j -= 1
        return IDLE

    def _with_previous(self, current: int, t_ms: int) -> Screen:
        j = current - 1
        while j >= 0 and self.reach[j] > t_ms:
            if self.cues[j].end_ms > t_ms:
                return Screen(current, j, True)
            j -= 1
        if current == 0:
            return Screen(current)
        last = current - 1
        while self.cues[last].end_ms != self.reach[current - 1]:
            last -= 1
        if self.cues[current].start_ms - self.cues[last].end_ms > CONTEXT_MS:
            return Screen(current)
        return Screen(current, last, False)


def screens(cues: Sequence[Cue], duration_ms: int) -> list[tuple[int, Screen]]:
    if duration_ms <= 0:
        return []
    index = ScreenIndex(cues)
    times = {0}
    for c in cues:
        times.update((c.start_ms, c.end_ms, c.end_ms + HOLD_MS))
    out: list[tuple[int, Screen]] = []
    for t in sorted(x for x in times if 0 <= x < duration_ms):
        screen = index.screen_at(t)
        if not out or out[-1][1] != screen:
            out.append((t, screen))
    return out


def held_ends(cues: Sequence[Cue], duration_ms: int | None = None) -> list[int]:
    order = sorted(range(len(cues)), key=lambda i: (cues[i].start_ms, i))
    out = [c.end_ms for c in cues]
    for k, i in enumerate(order):
        following = cues[order[k + 1]].start_ms if k + 1 < len(order) else None
        held = cues[i].end_ms + HOLD_MS if following is None else min(cues[i].end_ms + HOLD_MS, following)
        if duration_ms is not None:
            held = min(held, duration_ms)
        out[i] = max(cues[i].end_ms, held)
    return out


def text_track(cues: Sequence[Cue], duration_ms: int | None = None) -> list[TextSample]:
    ends = held_ends(cues, duration_ms)
    order = sorted(range(len(cues)), key=lambda i: (cues[i].start_ms, i))
    bounds = sorted({t for i, c in enumerate(cues) for t in (c.start_ms, ends[i])})
    active: list[int] = []
    k = 0
    out: list[TextSample] = []
    for a, b in itertools.pairwise(bounds):
        active = [i for i in active if ends[i] > a]
        while k < len(order) and cues[order[k]].start_ms <= a:
            active.append(order[k])
            k += 1
        lines = tuple(caption_line(cues[i]) for i in active if ends[i] > a)
        if lines:
            out.append(TextSample(a, b, lines))
    return out


__all__ = ["CONTEXT_MS", "HOLD_MS", "IDLE", "MAX_CHARS", "MIN_CUE_MS", "Cue", "Screen", "ScreenIndex", "Speech",
           "TextSample", "build_cues", "caption_line", "held_ends", "screens", "split_text", "text_track"]
