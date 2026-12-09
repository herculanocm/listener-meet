"""F6.9: repositório de capítulos visuais da tela (`screen_chapters`, migração v15).

Guarda os metadados de cada mudança relevante da tela gravada e sua miniatura JPEG (`<= 480 px`) no SQLite (`CP9`).
Listagens nunca carregam o BLOB `jpeg`; a leitura da miniatura acontece por `(meeting_id, idx)`. O log leva apenas ids e
contagens, nunca conteúdo visual.
"""
from __future__ import annotations

import sqlite3
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, TypedDict, cast

from .core import Core, _now

if TYPE_CHECKING:
    from . import Store

SCREEN_CHAPTERS_MAIN_VERSION = 15
_META = "id, meeting_id, idx, t_ms, chunk_idx, width, height, diff_score, created_at"

_LOCKS_GUARD = threading.Lock()
_MEETING_LOCKS: dict[tuple[str, int], threading.Lock] = {}


def meeting_lock(store: Store, meeting_id: int) -> threading.Lock:
    """Lock único por `(banco, meeting_id)` para serializar extração de capítulos e exclusão da reunião/tela."""
    key = (str(store.main_path), int(meeting_id))
    with _LOCKS_GUARD:
        lock = _MEETING_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _MEETING_LOCKS[key] = lock
        return lock


class ScreenChapterRow(TypedDict):
    id: int
    meeting_id: int
    idx: int
    t_ms: int
    chunk_idx: int
    width: int
    height: int
    diff_score: float
    created_at: str


@dataclass(frozen=True, slots=True)
class ScreenChapterInsert:
    idx: int
    t_ms: int
    chunk_idx: int
    width: int
    height: int
    diff_score: float
    jpeg: bytes


class ScreenChaptersRepo:
    def __init__(self, core: Core):
        self.core = core

    def _ready(self) -> bool:
        return self.core.main_version >= SCREEN_CHAPTERS_MAIN_VERSION

    def has_chapters(self, meeting_id: int) -> bool:
        if not self._ready():
            return False
        rows = self.core.q("SELECT 1 FROM screen_chapters WHERE meeting_id = ? LIMIT 1", (int(meeting_id),))
        return bool(rows)

    def list_for_meeting(self, meeting_id: int) -> list[ScreenChapterRow]:
        """Metadados dos capítulos da reunião em ordem cronológica (`idx`), sem o BLOB JPEG."""
        if not self._ready():
            return []
        rows = self.core.q(f"SELECT {_META} FROM screen_chapters WHERE meeting_id = ? ORDER BY idx", (int(meeting_id),))  # noqa: S608
        return [cast(ScreenChapterRow, dict(r)) for r in rows]

    def get_thumb(self, meeting_id: int, idx: int) -> bytes | None:
        """Miniatura JPEG de um capítulo, ou `None` quando não existe."""
        if not self._ready():
            return None
        rows = self.core.q("SELECT jpeg FROM screen_chapters WHERE meeting_id = ? AND idx = ?", (int(meeting_id), int(idx)))
        return bytes(rows[0][0]) if rows else None

    def replace_for_meeting(self, meeting_id: int, rows: Sequence[ScreenChapterInsert]) -> int:
        """Substitui os capítulos da reunião numa única transação; retorna 0 sem `IntegrityError` se a reunião sumiu."""
        if not self._ready():
            return 0
        now = _now()
        mid = int(meeting_id)
        with self.core.transaction():
            if not self.core.q("SELECT 1 FROM meetings WHERE id = ?", (mid,)):
                return 0
            self.core.execute("DELETE FROM screen_chapters WHERE meeting_id = ?", (mid,))
            for r in rows:
                self.core.execute(
                    "INSERT INTO screen_chapters(meeting_id, idx, t_ms, chunk_idx, width, height, diff_score, jpeg, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (mid, int(r.idx), int(r.t_ms), int(r.chunk_idx), int(r.width), int(r.height), float(r.diff_score),
                     sqlite3.Binary(r.jpeg), now),
                )
        return len(rows)

    def delete_for_meeting(self, meeting_id: int) -> int:
        """Apaga todos os capítulos da reunião (chamado em `DELETE /screen`; exclusão de reunião vai por cascata)."""
        if not self._ready():
            return 0
        return self.core.execute("DELETE FROM screen_chapters WHERE meeting_id = ?", (int(meeting_id),))


__all__ = ["SCREEN_CHAPTERS_MAIN_VERSION", "ScreenChapterInsert", "ScreenChapterRow", "ScreenChaptersRepo", "meeting_lock"]
