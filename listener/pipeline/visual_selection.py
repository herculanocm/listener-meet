"""F6.29. Seleção revisada, sem imagens nos parâmetros da fila ou nos eventos."""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Iterable, Mapping
from typing import TYPE_CHECKING, Any, TypedDict

from ..llm.base import LlmError
from ..llm.jobconfig import LlmJobConfig
from ..media.screen_chapters import extract_chapters
from ..store.screen_chapters import ScreenChapterRow, meeting_lock
from . import minutes_visual as visual

if TYPE_CHECKING:
    from ..store import Store

REVIEW = "A tela, a seleção ou o modelo mudou. Abra a prévia novamente antes de enviar imagens."


class Selection(TypedDict):
    version: str
    chapters: list[int]


def parse(value: Any) -> Selection:
    if isinstance(value, dict) and set(value) == {"version", "chapters"}:
        version, ids = value["version"], value["chapters"]
        if (isinstance(version, str) and re.fullmatch("[0-9a-f]{64}", version) and isinstance(ids, list)
                and 1 <= len(ids) <= 16 and all(type(i) is int and i >= 0 for i in ids) and len(set(ids)) == len(ids)):
            return {"version": version, "chapters": sorted(ids)}
    raise ValueError("Seleção inválida. Abra a prévia novamente.")


def combine(choices: Iterable[tuple[object, Selection | None]]) -> tuple[bool | None, Selection | None]:
    """O veto ou a ausência de um subconjunto comum impede qualquer imagem no pedido agrupado."""
    enabled: bool | None = None
    selected: Selection | None = None
    for flag, choice in choices:
        if flag is False:
            return False, None
        if flag is True:
            enabled = True
        if choice is None:
            continue
        if selected is None:
            selected = parse(choice)
        else:
            common = sorted(set(selected["chapters"]).intersection(choice["chapters"]))
            if not common or selected["version"] != choice["version"]:
                return False, None
            selected["chapters"] = common
    return enabled, selected


def _chapters(store: Store, mid: int, is_alive: Callable[[], bool]) -> list[ScreenChapterRow]:
    rows = store.screen_chapters.list_for_meeting(mid)
    if rows:
        return rows
    # A prévia não popula o cache da aba Tela. Os índices da extração já são cronológicos.
    return [ScreenChapterRow(id=0, meeting_id=mid, idx=c.idx, t_ms=c.t_ms, chunk_idx=c.chunk_idx,
                             width=c.width, height=c.height, diff_score=c.diff_score, created_at="")
            for c in extract_chapters(store, mid, is_alive=is_alive)]


def _models(cfg: LlmJobConfig) -> tuple[str, ...]:
    return cfg.provider_id, cfg.provider_kind, cfg.model_for(True), cfg.model_for(False)


def candidates(store: Store, mid: int, cfg: LlmJobConfig,
               is_alive: Callable[[], bool] = lambda: True) -> tuple[str, dict[int, visual.VisualFrame]]:
    enabled, limit = visual.should_include_screen(store, cfg, include_override=True)
    if not enabled:
        return "", {}
    with meeting_lock(store, mid):
        if not is_alive():
            return "", {}
        chunks = store.screen.list_chunks(mid)
        if not chunks:
            return "", {}
        markers = [int(m["t_ms"]) for m in store.list_markers(mid)]
        rows = visual.select_chapter_rows(_chapters(store, mid, is_alive), markers, limit)
        frames = {}
        for row in rows:
            if not is_alive():
                return "", {}
            if frame := visual.frame_to_image_part(store, mid, row):
                frames[row["idx"]] = frame
        if store.screen.list_chunks(mid) != chunks:
            return "", {}
    source = [(i, f.t_ms, hashlib.sha256(f.image.data).hexdigest()) for i, f in frames.items()]
    version = json.dumps([mid, _models(cfg), limit, chunks, source], sort_keys=True)
    return hashlib.sha256(version.encode()).hexdigest(), frames


def approved(store: Store, mid: int, cfg: LlmJobConfig, selection: Selection) -> tuple[visual.VisualFrame, ...]:
    version, frames = candidates(store, mid, cfg)
    ids = selection["chapters"]
    if (not version or version != selection["version"] or not set(ids) <= frames.keys()
            or _models(cfg) != _models(LlmJobConfig.from_store(store))):
        raise ValueError(REVIEW)
    return tuple(frame for idx, frame in frames.items() if idx in ids)


def for_job(store: Store, mid: int, cfg: LlmJobConfig, params: Mapping[str, Any], capable: bool) -> tuple[visual.VisualFrame, ...]:
    raw = params.get("include_screen")
    if raw is False:
        return ()
    if "screen_selection" in params:
        if raw is not True or not capable:
            raise LlmError(REVIEW, permanent=True)
        try:
            return approved(store, mid, cfg, parse(params["screen_selection"]))
        except ValueError as exc:
            raise LlmError(REVIEW, permanent=True) from exc
    enabled, limit = visual.should_include_screen(store, cfg, include_override=raw if isinstance(raw, bool) else None)
    return visual.select_visual_frames(store, mid, limit) if enabled and capable else ()


def estimate_count(store: Store, mid: int, cfg: LlmJobConfig, params: Mapping[str, Any]) -> int:
    raw = params.get("include_screen")
    if raw is False:
        return 0
    if "screen_selection" in params:
        return len(parse(params["screen_selection"])["chapters"])
    return visual.estimate_visual_count(store, mid, cfg, include_override=raw if isinstance(raw, bool) else None)
