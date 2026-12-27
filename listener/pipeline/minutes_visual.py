"""F6.9: seleção determinística de quadros-chave da tela gravada para enviar na geração da ata (`LlmTask.MINUTES`).

Prioriza capítulos próximos a marcadores manuais (`±15 s`) e completa com os capítulos de maior `diff_score`
distribuídos temporalmente pela reunião, até `llm.minutes_max_images`, ordenados por `t_ms`. Cai silenciosamente para
texto puro quando a reunião não tem tela, a opção está desligada ou o modelo forte ativo não suporta `IMAGE_IN`.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from ..config.defaults import SPECS
from ..llm.jobconfig import LlmJobConfig
from ..llm.prompts.common import Line, stamp
from ..llm.types import ImagePart
from ..media.screen_chapters import FRAME_MAX_SIDE, FRAME_QUALITY, ensure_chapters, extract_frame_jpeg
from ..store.screen_chapters import ScreenChapterRow

if TYPE_CHECKING:
    from ..store import Store

MARKER_WINDOW_MS = 15_000


@dataclass(frozen=True, slots=True)
class VisualFrame:
    t_ms: int
    image: ImagePart


def should_include_screen(store: Store, cfg: LlmJobConfig, *, include_override: bool | None = None) -> tuple[bool, int]:
    """Decide se a ata desta chamada deve incluir quadros e qual o limite `max_images`."""
    if include_override is False:
        return False, 0
    max_images = int(store.get(SPECS["llm.minutes_max_images"]))
    if max_images <= 0:
        return False, 0
    if include_override is None and not bool(store.get(SPECS["llm.minutes_visual"])):
        return False, 0
    if not cfg.supports_image(strong=True):
        return False, 0
    return True, max_images


def estimate_visual_count(store: Store, meeting_id: int, cfg: LlmJobConfig, *, include_override: bool | None = None) -> int:
    """Quantidade estimada de quadros para cálculo de custo prévio (sem decodificar MP4)."""
    enabled, max_images = should_include_screen(store, cfg, include_override=include_override)
    if not enabled:
        return 0
    chunks = store.screen.list_chunks(meeting_id)
    if not chunks:
        return 0
    if store.screen_chapters.has_chapters(meeting_id):
        return min(max_images, len(store.screen_chapters.list_for_meeting(meeting_id)))
    return min(max_images, len(chunks))


def _pick_spread(remaining: list[ScreenChapterRow], count: int) -> list[ScreenChapterRow]:
    """Escolhe até `count` capítulos espalhados temporalmente favorecendo maior `diff_score` em cada faixa."""
    if count <= 0 or not remaining:
        return []
    if len(remaining) <= count:
        return list(remaining)
    t_min, t_max = int(remaining[0]["t_ms"]), int(remaining[-1]["t_ms"])
    span = max(1, t_max - t_min)
    buckets: list[list[ScreenChapterRow]] = [[] for _ in range(count)]
    for ch in remaining:
        pos = min(count - 1, int(((int(ch["t_ms"]) - t_min) * count) // (span + 1)))
        buckets[pos].append(ch)
    chosen: list[ScreenChapterRow] = []
    chosen_ids: set[int] = set()
    for bucket in buckets:
        if not bucket:
            continue
        best = max(bucket, key=lambda c: (float(c["diff_score"]), -int(c["t_ms"])))
        chosen.append(best)
        chosen_ids.add(int(best["idx"]))
    if len(chosen) < count:
        leftovers = sorted(
            (c for c in remaining if int(c["idx"]) not in chosen_ids),
            key=lambda c: (-float(c["diff_score"]), int(c["t_ms"])),
        )
        chosen.extend(leftovers[: count - len(chosen)])
    return chosen


def select_chapter_rows(chapters: list[ScreenChapterRow], marker_times: Sequence[int], max_images: int) -> list[ScreenChapterRow]:
    if not chapters or max_images <= 0:
        return []
    if len(chapters) <= max_images:
        return list(chapters)
    near_marker: list[tuple[int, ScreenChapterRow]] = []
    other: list[ScreenChapterRow] = []
    for ch in chapters:
        t = int(ch["t_ms"])
        dist = min((abs(t - mt) for mt in marker_times), default=MARKER_WINDOW_MS + 1)
        if dist <= MARKER_WINDOW_MS:
            near_marker.append((dist, ch))
        else:
            other.append(ch)
    near_marker.sort(key=lambda pair: (-float(pair[1]["diff_score"]), pair[0], int(pair[1]["t_ms"])))
    picked = [ch for _d, ch in near_marker[:max_images]]
    if len(picked) < max_images:
        picked.extend(_pick_spread(other, max_images - len(picked)))
    picked.sort(key=lambda c: int(c["t_ms"]))
    return picked


def frame_to_image_part(store: Store, meeting_id: int, ch: ScreenChapterRow) -> VisualFrame | None:
    t_ms = int(ch["t_ms"])
    extracted = extract_frame_jpeg(store, meeting_id, t_ms, max_side=FRAME_MAX_SIDE, quality=FRAME_QUALITY)
    if extracted is not None:
        jpeg, w, h = extracted
    else:
        thumb = store.screen_chapters.get_thumb(meeting_id, int(ch["idx"]))
        if not thumb:
            return None
        jpeg, w, h = thumb, int(ch["width"]), int(ch["height"])
    return VisualFrame(t_ms, ImagePart(jpeg, "image/jpeg", w, h, label=f"tela_{stamp(t_ms)}"))


def select_visual_frames(store: Store, meeting_id: int, max_images: int) -> tuple[VisualFrame, ...]:
    """Garante capítulos no banco, escolhe até `max_images` quadros representativos e retorna `VisualFrame`s ordenados."""
    if max_images <= 0:
        return ()
    chapters = ensure_chapters(store, meeting_id)
    if not chapters:
        return ()
    marker_times = [int(m["t_ms"]) for m in store.list_markers(meeting_id)]
    chosen = select_chapter_rows(chapters, marker_times, max_images)
    frames: list[VisualFrame] = []
    for ch in chosen:
        vf = frame_to_image_part(store, meeting_id, ch)
        if vf is not None:
            frames.append(vf)
    return tuple(frames)


def frames_for_block(
    frames: Sequence[VisualFrame],
    block: Sequence[Line],
    end_by_id: Mapping[int, int],
    *,
    margin_ms: int = MARKER_WINDOW_MS,
) -> tuple[ImagePart, ...]:
    """Filtra os `VisualFrame`s que caem dentro da janela temporal `[t0 - margin_ms, t1 + margin_ms]` do bloco."""
    if not frames or not block:
        return ()
    t0 = min(ln.t_start_ms for ln in block) - margin_ms
    t1 = max(end_by_id.get(ln.segment_id, ln.t_start_ms) for ln in block) + margin_ms
    return tuple(f.image for f in frames if t0 <= f.t_ms <= t1)


__all__ = [
    "MARKER_WINDOW_MS",
    "VisualFrame",
    "estimate_visual_count",
    "frame_to_image_part",
    "frames_for_block",
    "select_chapter_rows",
    "select_visual_frames",
    "should_include_screen",
]
