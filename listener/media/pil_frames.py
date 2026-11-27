"""Renderização Pillow de legendas (1280x720 e 1920x1080) e composição com a tela gravada, 100 % sem Qt."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from ..log import get_logger
from .screen import FileClock, ScreenState, moments, shots
from .video import offline_video_threads, write_pictures

if TYPE_CHECKING:
    from pathlib import Path

    from ..store import Store
    from .audio import AudioPlan, Tick
    from .cues import Cue, Screen, TextSample
    from .video import _Muxer

log = get_logger("ui.media")

BG_RGB = (18, 20, 23)
FG_RGB = (242, 244, 248)
SEC_RGB = (160, 168, 179)
STROKE_RGB = (46, 52, 62)
SPEAKERS_RGB = (
    (96, 165, 250), (52, 211, 153), (251, 191, 36), (244, 114, 182),
    (167, 139, 250), (248, 113, 113), (45, 212, 191), (251, 146, 60),
)
FULL_SIZE = (1280, 720)
COMP_SIZE = (1920, 1080)
BAND_H = 270
AREA_H = COMP_SIZE[1] - BAND_H
BT709, MPEG_RANGE = 1, 1
_FONT_CACHE: dict[tuple[int, bool], ImageFont.FreeTypeFont | ImageFont.ImageFont] = {}


def _load_font(px: int, bold: bool) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    key = (px, bold)
    if key in _FONT_CACHE:
        return _FONT_CACHE[key]
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont
    candidates = ("segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf") if bold else ("segoeui.ttf", "arial.ttf", "DejaVuSans.ttf")
    for fname in candidates:
        for prefix in ("", "C:/Windows/Fonts/", "/usr/share/fonts/truetype/dejavu/"):
            with suppress(OSError):
                font = ImageFont.truetype(prefix + fname, px)
                _FONT_CACHE[key] = font
                return font
    font = ImageFont.load_default(size=px)
    _FONT_CACHE[key] = font
    return font


def _blend(fg: tuple[int, int, int], bg: tuple[int, int, int], alpha: float) -> tuple[int, int, int]:
    return tuple(round(bg[i] + (fg[i] - bg[i]) * alpha) for i in range(3))  # type: ignore[return-value]


def _elide(draw: ImageDraw.ImageDraw, text: str, font: Any, max_w: int) -> str:
    if max_w <= 0:
        return ""
    if draw.textlength(text, font=font) <= max_w:
        return text
    cut = text
    while cut and draw.textlength(cut + "…", font=font) > max_w:
        cut = cut[:-1]
    return (cut + "…") if cut else ""


def _wrap_lines(draw: ImageDraw.ImageDraw, text: str, font: Any, max_w: int) -> list[str]:
    lines: list[str] = []
    cur = ""
    for word in text.split():
        cand = f"{cur} {word}" if cur else word
        if cur and draw.textlength(cand, font=font) > max_w:
            lines.append(cur)
            cur = word
        elif not cur and draw.textlength(word, font=font) > max_w:
            part = ""
            for ch in word:
                if part and draw.textlength(part + ch, font=font) > max_w:
                    lines.append(part)
                    part = ch
                else:
                    part += ch
            cur = part
        else:
            cur = cand
    if cur:
        lines.append(cur)
    return lines or [""]


@dataclass(frozen=True, slots=True)
class _Look:
    margin: int = 64
    top_h: int = 104
    bottom: int = 64
    title_px: int = 28
    date_px: int = 22
    name_px: int = 30
    text_px: int = 42
    min_text_px: int = 28
    ctx_name_px: int = 24
    ctx_text_px: int = 32
    lines: int = 3
    gap: int = 28
    header_gap: int = 6
    dot: int = 14
    dim: float = 0.5
    live: float = 0.85


class PilFrameRenderer:
    """Desenha uma `Screen` de legendas em array RGB (`uint8` HxWx3) via Pillow, sem Qt."""

    def __init__(self, title: str, date_label: str, cues: Sequence[Cue], *, size: tuple[int, int] = FULL_SIZE,
                 scale: float = 1.0, band_mode: bool = False) -> None:
        self.cues = cues
        self.width, self.height = size
        base = _Look(margin=64, top_h=0, bottom=26, name_px=28, text_px=38, min_text_px=30, ctx_name_px=22,
                     ctx_text_px=28, lines=2, gap=16, header_gap=4, dot=14) if band_mode else _Look()
        self.lk = _Look(
            margin=round(base.margin * scale), top_h=round(base.top_h * scale), bottom=round(base.bottom * scale),
            title_px=round(base.title_px * scale), date_px=round(base.date_px * scale),
            name_px=round(base.name_px * scale), text_px=round(base.text_px * scale),
            min_text_px=round(base.min_text_px * scale), ctx_name_px=round(base.ctx_name_px * scale),
            ctx_text_px=round(base.ctx_text_px * scale), lines=base.lines, gap=round(base.gap * scale),
            header_gap=round(base.header_gap * scale), dot=round(base.dot * scale),
        )
        self.text_w = max(80, self.width - 2 * self.lk.margin)
        self._base = self._make_base(title, date_label, band_mode=band_mode)

    def _make_base(self, title: str, date_label: str, *, band_mode: bool) -> Image.Image:
        img = Image.new("RGB", (self.width, self.height), BG_RGB)
        if band_mode:
            return img
        lk = self.lk
        draw = ImageDraw.Draw(img)
        dfont = _load_font(lk.date_px, False)
        tfont = _load_font(lk.title_px, True)
        dw = round(draw.textlength(date_label, font=dfont)) if date_label else 0
        shown_title = _elide(draw, title, tfont, self.text_w - dw - (lk.margin // 2 if date_label else 0))
        cy = lk.top_h // 2
        draw.text((lk.margin, cy), shown_title, font=tfont, fill=FG_RGB, anchor="lm")
        if date_label:
            draw.text((self.width - lk.margin, cy), date_label, font=dfont, fill=SEC_RGB, anchor="rm")
        draw.line((lk.margin, lk.top_h, self.width - lk.margin, lk.top_h), fill=STROKE_RGB, width=1)
        return img

    def _fit(self, draw: ImageDraw.ImageDraw, text: str, px: int) -> tuple[Any, list[str], int, int]:
        size = px
        while True:
            font = _load_font(size, False)
            lines = _wrap_lines(draw, text, font, self.text_w)
            lh = round(size * 1.28)
            if len(lines) <= self.lk.lines or size <= self.lk.min_text_px:
                used = min(len(lines), self.lk.lines)
                return font, lines[:self.lk.lines], lh, used * lh
            size = max(self.lk.min_text_px, size - 2)

    def _draw_header(self, draw: ImageDraw.ImageDraw, cue: Cue, px: int, y: int, alpha: float) -> None:
        lk = self.lk
        strong, plain = _load_font(px, True), _load_font(px, False)
        hh = round(px * 1.25)
        dot_y = y + (hh - lk.dot) // 2
        sp_color = _blend(SPEAKERS_RGB[cue.color % len(SPEAKERS_RGB)], BG_RGB, alpha)
        draw.ellipse((lk.margin, dot_y, lk.margin + lk.dot, dot_y + lk.dot), fill=sp_color)
        x = lk.margin + lk.dot + 12
        name_txt = _elide(draw, cue.name, strong, self.width - lk.margin - x)
        draw.text((x, y), name_txt, font=strong, fill=_blend(FG_RGB, BG_RGB, alpha))
        if cue.role:
            x += round(draw.textlength(name_txt, font=strong))
            role_txt = _elide(draw, f"  ·  {cue.role}", plain, self.width - lk.margin - x)
            if role_txt:
                draw.text((x, y), role_txt, font=plain, fill=_blend(SEC_RGB, BG_RGB, alpha))

    def _draw_block(self, draw: ImageDraw.ImageDraw, cue: Cue, name_px: int, text_px: int, bottom: int, alpha: float) -> int:
        font, lines, lh, height = self._fit(draw, cue.text, text_px)
        y = bottom - height
        color = _blend(FG_RGB, BG_RGB, alpha)
        for idx, line in enumerate(lines):
            draw.text((self.lk.margin, y + idx * lh), line, font=font, fill=color)
        head_h = round(name_px * 1.25)
        top = y - self.lk.header_gap - head_h
        self._draw_header(draw, cue, name_px, top, alpha)
        return top

    def render(self, screen: Screen) -> np.ndarray:
        img = self._base.copy()
        if screen.current is not None:
            lk = self.lk
            draw = ImageDraw.Draw(img)
            cur = self.cues[screen.current]
            prev = self.cues[screen.previous] if screen.previous is not None else None
            bottom = self.height - lk.bottom
            top = self._draw_block(draw, cur, lk.name_px, lk.text_px, bottom, 1.0)
            if prev is not None:
                alpha = lk.live if screen.previous_live else lk.dim
                ctx_font, _lines, _lh, ctx_h = self._fit(draw, prev.text, lk.ctx_text_px)
                del ctx_font
                need = round(lk.ctx_name_px * 1.25) + lk.header_gap + ctx_h
                if top - lk.gap - need >= lk.top_h + lk.gap:
                    self._draw_block(draw, prev, lk.ctx_name_px, lk.ctx_text_px, top - lk.gap, alpha)
        return np.asarray(img, dtype=np.uint8)


def _fit_box(width: int, height: int, area_w: int = COMP_SIZE[0], area_h: int = AREA_H) -> tuple[int, int, int, int]:
    scale = min(area_w / max(1, width), area_h / max(1, height))
    w = min(area_w, max(2, round(width * scale) // 2 * 2))
    h = min(area_h, max(2, round(height * scale) // 2 * 2))
    return (area_w - w) // 4 * 2, (area_h - h) // 4 * 2, w, h


def _planes(frame: Any) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    out = [np.frombuffer(p, np.uint8).reshape(p.height, p.line_size)[:, :p.width] for p in frame.planes]
    return out[0], out[1], out[2]


class _PilCanvas:
    def __init__(self, mux: _Muxer, band: PilFrameRenderer) -> None:
        from av.video.reformatter import Colorspace, Interpolation, VideoReformatter

        self.mux, self.band = mux, band
        w, h = COMP_SIZE
        self.buf = np.zeros((h * 3 // 2, w), np.uint8)
        self.y = self.buf[:h]
        self.u = self.buf[h: h + h // 4].reshape(h // 2, w // 2)
        self.v = self.buf[h + h // 4:].reshape(h // 2, w // 2)
        y, u, v = _planes(mux.yuv(np.full((16, 16, 3), BG_RGB, np.uint8)))
        self.fill = (int(y[8, 8]), int(u[4, 4]), int(v[4, 4]))
        self._sws = VideoReformatter()
        self._args = {"dst_colorspace": Colorspace.ITU709, "dst_color_range": MPEG_RANGE, "interpolation": Interpolation.AREA}
        self._box: tuple[int, int, int, int] | None = None

    def caption(self, screen: Screen) -> None:
        y, u, v = _planes(self.mux.yuv(self.band.render(screen)))
        self.y[AREA_H:], self.u[AREA_H // 2:], self.v[AREA_H // 2:] = y, u, v

    def screen(self, rgb: np.ndarray) -> None:
        box = _fit_box(rgb.shape[1], rgb.shape[0])
        if box != self._box:
            self.y[:AREA_H], self.u[:AREA_H // 2], self.v[:AREA_H // 2] = self.fill
            self._box = box
        x, y0, w, h = box
        src = self.mux.av.VideoFrame.from_numpy_buffer(np.ascontiguousarray(rgb), format="rgb24")
        py, pu, pv = _planes(self._sws.reformat(src, w, h, "yuv420p", **self._args))
        self.y[y0:y0 + h, x:x + w] = py
        self.u[y0 // 2:(y0 + h) // 2, x // 2:(x + w) // 2] = pu
        self.v[y0 // 2:(y0 + h) // 2, x // 2:(x + w) // 2] = pv

    def frame(self) -> Any:
        frame = self.mux.av.VideoFrame.from_ndarray(self.buf, format="yuv420p")
        with suppress(AttributeError, ValueError):
            frame.colorspace, frame.color_range = BT709, MPEG_RANGE
        return frame


class _PilScreenPictures:
    def __init__(self, captions: Sequence[tuple[int, Screen]], chunks: Sequence[Mapping[str, Any]], spans: Sequence[tuple[int, int]],
                 read: Any, decode: Any, band: PilFrameRenderer, full: PilFrameRenderer) -> None:
        clock = FileClock(spans)
        self.captions, self.band, self.full = captions, band, full
        self.moments = moments(captions, shots(chunks, read, decode, clock), clock.duration_ms)
        self.pending = next(self.moments, None)
        self.canvas: _PilCanvas | None = None
        self.shown: tuple[int, tuple[int, int] | None] | None = None
        self.caption: int | None = None
        self._frame: Any = None
        self.screen_frames = 0

    def until(self, mux: _Muxer, limit_ms: int | None, check: Any) -> None:
        while self.pending is not None and (limit_ms is None or self.pending[0] < limit_ms):
            t, ci, state = self.pending
            mux.encode(self._picture(mux, ci, state), t)
            check()
            self.pending = next(self.moments, None)

    def _picture(self, mux: _Muxer, ci: int, state: ScreenState) -> Any:
        key = (ci, state.key if state is not None else None)
        if key == self.shown:
            return self._frame
        self.shown = key
        screen = self.captions[ci][1]
        if state is None:
            self._frame = mux.yuv(self.full.render(screen))
            return self._frame
        if self.canvas is None:
            self.canvas = _PilCanvas(mux, self.band)
        if ci != self.caption:
            self.canvas.caption(screen)
            self.caption = ci
        if not hasattr(self, "_shot_key") or self._shot_key != state.key:
            self.canvas.screen(state.rgb)
            self._shot_key: tuple[int, int] | None = state.key
            self.screen_frames += 1
        self._frame = self.canvas.frame()
        return self._frame


class PilScreenVideoJob:
    """Exporta vídeo 1920x1080 combinando a tela gravada e a faixa inferior com `PilFrameRenderer`."""

    def __init__(self, store: Store, plan: AudioPlan, caption_title: str, date_label: str, cues: Sequence[Cue]) -> None:
        self.store, self.plan = store, plan
        self.band = PilFrameRenderer("", "", cues, size=(COMP_SIZE[0], BAND_H), band_mode=True)
        self.full = PilFrameRenderer(caption_title, date_label, cues, size=COMP_SIZE, scale=1.5)

    def write(self, target: Path, tick: Tick, captions: Sequence[tuple[int, Screen]], text: Sequence[TextSample] = (), *,
              threads: int | None = None) -> tuple[Path, int]:
        from ..screen_rec.segment import decode_segment

        mid = self.plan.meeting_id
        chunks = self.store.screen.list_chunks(mid)
        pictures = _PilScreenPictures(captions, chunks, self.plan.spans, lambda idx: self.store.screen.get_chunk(mid, idx),
                                      decode_segment, self.band, self.full)
        out, frames = write_pictures(self.store, self.plan, pictures, target, tick, COMP_SIZE, text,
                                     threads=offline_video_threads() if threads is None else threads)
        log.info("reunião %s: vídeo com a tela: %d pedaço(s), %d quadro(s)", mid, len(chunks), pictures.screen_frames)
        return out, frames


__all__ = ["AREA_H", "BAND_H", "COMP_SIZE", "FULL_SIZE", "PilFrameRenderer", "PilScreenVideoJob"]
