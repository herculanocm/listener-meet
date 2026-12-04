"""F6.9: extração em CPU pura de capítulos visuais da tela gravada (`F5.27`) e quadros sob demanda.

Detecta mudanças relevantes de tela por diferença média absoluta (`MAD` normalizado `0..1`) em grade cinza `96x54`,
amostrando 1 quadro a cada 2 s (mais o primeiro quadro de cada pedaço) com distância mínima de 5 s e teto de 40 capítulos
por reunião. Miniaturas JPEG (`<= 480 px`) ficam no SQLite (`screen_chapters`); quadros em alta (`<= 1280 px` JPEG ou PNG
nativo para F6.13) são decodificados sob demanda do pedaço MP4 correspondente. PyAV (`av`) só é importado sob demanda
dentro de `decode_segment` (nunca no nível do módulo nem em leituras já em cache).
"""
from __future__ import annotations

import io
import threading
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import numpy as np
from PIL import Image

from ..log import get_logger
from ..screen_rec.segment import decode_segment
from ..store.screen_chapters import ScreenChapterInsert, ScreenChapterRow

if TYPE_CHECKING:
    from ..store import Store

log = get_logger("media.screen_chapters")

SAMPLE_INTERVAL_MS = 2_000
DIFF_THRESHOLD = 0.065
MIN_GAP_MS = 5_000
MAX_CHAPTERS = 40
THUMB_MAX_SIDE = 480
THUMB_QUALITY = 78
FRAME_MAX_SIDE = 1280
FRAME_QUALITY = 82
GRID_SIZE = (96, 54)

_LOCKS_GUARD = threading.Lock()
_MEETING_LOCKS: dict[tuple[str, int], threading.Lock] = {}


def meeting_lock(store: Store, meeting_id: int) -> threading.Lock:
    """Lock único por `(banco, meeting_id)` para serializar extração de capítulos e exclusão da tela."""
    key = (str(store.main_path), int(meeting_id))
    with _LOCKS_GUARD:
        lock = _MEETING_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _MEETING_LOCKS[key] = lock
        return lock


@dataclass(slots=True)
class _ScanState:
    diff_threshold: float
    min_gap_ms: int
    thumb_max_side: int
    thumb_quality: int
    last_sampled_ms: int | None = None
    last_accepted_ms: int | None = None
    last_accepted_grid: np.ndarray | None = None
    prev_chunk_end_ms: int | None = None
    candidates: list[ScreenChapterInsert] = field(default_factory=list)


def _gray_grid(rgb: np.ndarray) -> np.ndarray:
    img = Image.fromarray(rgb, mode="RGB").convert("L").resize(GRID_SIZE, Image.Resampling.BILINEAR)
    return np.asarray(img, dtype=np.float32) / 255.0


def _mad(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.mean(np.abs(a - b)))


def _encode_image(rgb: np.ndarray, *, max_side: int | None, fmt: str = "jpeg", quality: int = THUMB_QUALITY) -> tuple[bytes, int, int]:
    """Redimensiona mantendo proporção até `max_side` (se definido) e codifica JPEG ou PNG em memória."""
    img = Image.fromarray(rgb, mode="RGB")
    w, h = img.size
    if max_side is not None and max(w, h) > max_side:
        scale = max_side / max(w, h)
        nw, nh = max(1, round(w * scale)), max(1, round(h * scale))
        img = img.resize((nw, nh), Image.Resampling.LANCZOS)
        w, h = img.size
    buf = io.BytesIO()
    if fmt.lower() == "png":
        img.save(buf, format="PNG", optimize=True)
    else:
        img.save(buf, format="JPEG", quality=int(quality), optimize=True)
    return buf.getvalue(), w, h


def _downsample_chapters(items: list[ScreenChapterInsert], max_chapters: int) -> list[ScreenChapterInsert]:
    """Mantém primeiro, último e maiores `diff_score` quando excede `max_chapters`, renumerando `idx` em ordem cronológica."""
    if max_chapters <= 0:
        return []
    if len(items) <= max_chapters:
        kept = items
    elif max_chapters == 1:
        kept = [items[0]]
    else:
        middle = sorted(items[1:-1], key=lambda c: (-c.diff_score, c.t_ms))[: max_chapters - 2]
        kept = sorted([items[0], *middle, items[-1]], key=lambda c: c.t_ms)
    return [
        ScreenChapterInsert(i, c.t_ms, c.chunk_idx, c.width, c.height, c.diff_score, c.jpeg)
        for i, c in enumerate(kept)
    ]


def _scan_chunk(mp4: bytes, chunk: Mapping[str, Any], st: _ScanState) -> bool:
    """Decodifica um pedaço MP4 e acumula capítulos candidatos em `st`; devolve `False` se o pedaço estiver corrompido."""
    c_idx = int(chunk["idx"])
    t_start = int(chunk["t_start_ms"])
    new_segment = st.prev_chunk_end_ms is not None and (t_start - st.prev_chunk_end_ms) >= st.min_gap_ms
    try:
        for i, (rel_ms, rgb) in enumerate(decode_segment(mp4)):
            abs_ms = t_start + int(rel_ms)
            first = i == 0
            if not first and st.last_sampled_ms is not None and (abs_ms - st.last_sampled_ms) < SAMPLE_INTERVAL_MS:
                continue
            st.last_sampled_ms = abs_ms
            grid = _gray_grid(rgb)
            if st.last_accepted_grid is None:
                score, accept = 1.0, True
            else:
                score = round(_mad(grid, st.last_accepted_grid), 4)
                gap_ok = st.last_accepted_ms is None or (abs_ms - st.last_accepted_ms) >= st.min_gap_ms
                accept = (first and new_segment) or (gap_ok and score >= st.diff_threshold)
            if accept:
                jpeg, w, h = _encode_image(rgb, max_side=st.thumb_max_side, fmt="jpeg", quality=st.thumb_quality)
                st.candidates.append(ScreenChapterInsert(len(st.candidates), abs_ms, c_idx, w, h, score, jpeg))
                st.last_accepted_ms = abs_ms
                st.last_accepted_grid = grid
    except Exception as exc:
        log.warning("reunião %s: pedaço de tela %d corrompido ou ilegível (%s)", chunk.get("meeting_id"), c_idx, type(exc).__name__)
        return False
    st.prev_chunk_end_ms = int(chunk["t_end_ms"])
    return True


def extract_chapters(
    store: Store,
    meeting_id: int,
    *,
    diff_threshold: float = DIFF_THRESHOLD,
    min_gap_ms: int = MIN_GAP_MS,
    max_chapters: int = MAX_CHAPTERS,
    thumb_max_side: int = THUMB_MAX_SIDE,
    thumb_quality: int = THUMB_QUALITY,
) -> list[ScreenChapterInsert]:
    """Extrai capítulos visuais de todos os pedaços de tela gravados de `meeting_id` em CPU pura."""
    chunks = store.screen.list_chunks(meeting_id)
    if not chunks:
        return []
    st = _ScanState(diff_threshold, min_gap_ms, thumb_max_side, thumb_quality)
    corrupt = 0
    for chunk in chunks:
        mp4 = store.screen.get_chunk(meeting_id, int(chunk["idx"]))
        if mp4 is None:
            continue
        if not _scan_chunk(mp4, chunk, st):
            corrupt += 1
    out = _downsample_chapters(st.candidates, max_chapters)
    log.info("reunião %s: %d capítulo(s) extraído(s) de %d pedaço(s)%s",
             meeting_id, len(out), len(chunks), f" ({corrupt} corrompido(s))" if corrupt else "")
    return out


def ensure_chapters(store: Store, meeting_id: int) -> list[ScreenChapterRow]:
    """Retorna os capítulos do SQLite; valida pedaços existentes antes e depois contra corrida com `DELETE /screen`."""
    with meeting_lock(store, meeting_id):
        if not store.screen.list_chunks(meeting_id):
            return []
        if store.screen_chapters.has_chapters(meeting_id):
            return store.screen_chapters.list_for_meeting(meeting_id)
        inserts = extract_chapters(store, meeting_id)
        if not inserts or not store.screen.list_chunks(meeting_id):
            return []
        if store.screen_chapters.replace_for_meeting(meeting_id, inserts) == 0:
            return []
        if not store.screen.list_chunks(meeting_id):
            store.screen_chapters.delete_for_meeting(meeting_id)
            return []
        return store.screen_chapters.list_for_meeting(meeting_id)


def _find_chunk_for_time(chunks: list[Any], t_ms: int) -> Any | None:
    for i, c in enumerate(chunks):
        start, end = int(c["t_start_ms"]), int(c["t_end_ms"])
        if start <= t_ms < end or (i == len(chunks) - 1 and t_ms == end):
            return c
    return None


def extract_frame_bytes(
    store: Store,
    meeting_id: int,
    t_ms: int,
    *,
    fmt: str = "jpeg",
    max_side: int | None = FRAME_MAX_SIDE,
    quality: int = FRAME_QUALITY,
) -> tuple[bytes, int, int] | None:
    """Decodifica o quadro visível em `t_ms` direto do pedaço MP4 correspondente; devolve `(bytes, w, h)` ou `None`."""
    chunks = store.screen.list_chunks(meeting_id)
    chunk = _find_chunk_for_time(chunks, int(t_ms))
    if chunk is None:
        return None
    mp4 = store.screen.get_chunk(meeting_id, int(chunk["idx"]))
    if mp4 is None:
        return None
    t_start = int(chunk["t_start_ms"])
    best_rgb: np.ndarray | None = None
    try:
        for rel_ms, rgb in decode_segment(mp4):
            abs_ms = t_start + int(rel_ms)
            if best_rgb is None or abs_ms <= t_ms:
                best_rgb = rgb
            if abs_ms >= t_ms:
                break
    except Exception as exc:
        log.warning("reunião %s: falha ao extrair quadro em %d ms (%s)", meeting_id, int(t_ms), type(exc).__name__)
        return None
    if best_rgb is None:
        return None
    return _encode_image(best_rgb, max_side=max_side, fmt=fmt, quality=quality)


def extract_frame_jpeg(
    store: Store,
    meeting_id: int,
    t_ms: int,
    *,
    max_side: int = FRAME_MAX_SIDE,
    quality: int = FRAME_QUALITY,
) -> tuple[bytes, int, int] | None:
    """Atalho F6.9: extrai um quadro JPEG `<= max_side` px direto do pedaço MP4 em `t_ms`."""
    return extract_frame_bytes(store, meeting_id, t_ms, fmt="jpeg", max_side=max_side, quality=quality)


__all__ = [
    "DIFF_THRESHOLD",
    "FRAME_MAX_SIDE",
    "FRAME_QUALITY",
    "MAX_CHAPTERS",
    "MIN_GAP_MS",
    "SAMPLE_INTERVAL_MS",
    "THUMB_MAX_SIDE",
    "THUMB_QUALITY",
    "ensure_chapters",
    "extract_chapters",
    "extract_frame_bytes",
    "extract_frame_jpeg",
    "meeting_lock",
]
