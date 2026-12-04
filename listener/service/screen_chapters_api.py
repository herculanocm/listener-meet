"""F6.9: rotas HTTP dos capítulos visuais da tela gravada (`/api/meetings/{id}/screen/chapters*`).

`GET /chapters` lê direto de `screen_chapters` quando em cache (zero import de `av`) ou extrai sob demanda sob lock
único por reunião; `GET /chapters/{idx}/thumb` serve a miniatura JPEG direto do SQLite com `ETag` e
`Cache-Control: no-store` (`CP9`, zero import de `av`).
"""
from __future__ import annotations

import hashlib
from collections.abc import Iterator
from typing import TYPE_CHECKING, Any

from .media_stream import STREAM_CHUNK_BYTES, StreamBody

if TYPE_CHECKING:
    from .runtime import ServiceRuntime


def list_meeting_screen_chapters(rt: ServiceRuntime, meeting_id: int) -> dict[str, Any]:
    """Lista metadados dos capítulos visuais (sem BLOB); confere `screen.list_chunks` antes de ler ou extrair."""
    if rt.store.get_meeting(meeting_id) is None:
        raise KeyError(f"reunião {meeting_id} não encontrada")
    if not rt.store.screen.list_chunks(meeting_id):
        rows = []
    elif rt.store.screen_chapters.has_chapters(meeting_id):
        rows = rt.store.screen_chapters.list_for_meeting(meeting_id)
    else:
        from ..media.screen_chapters import ensure_chapters

        rows = ensure_chapters(rt.store, meeting_id)
    chapters = [
        {
            "id": int(r["id"]),
            "idx": int(r["idx"]),
            "t_ms": int(r["t_ms"]),
            "chunk_idx": int(r["chunk_idx"]),
            "width": int(r["width"]),
            "height": int(r["height"]),
            "diff_score": float(r["diff_score"]),
        }
        for r in rows
    ]
    return {"meeting_id": meeting_id, "chapters": chapters}


def get_meeting_screen_chapter_thumb(rt: ServiceRuntime, meeting_id: int, idx: int) -> StreamBody:
    """Serve a miniatura JPEG de um capítulo direto do SQLite com `ETag` e `Cache-Control: no-store` (CP9)."""
    if rt.store.get_meeting(meeting_id) is None:
        raise KeyError(f"reunião {meeting_id} não encontrada")
    if not rt.store.screen.list_chunks(meeting_id):
        raise KeyError(f"capítulo de tela {idx} não encontrado")
    data = rt.store.screen_chapters.get_thumb(meeting_id, idx)
    if data is None:
        raise KeyError(f"capítulo de tela {idx} não encontrado")
    total = len(data)
    view = memoryview(data)
    digest = hashlib.blake2b(data, digest_size=6).hexdigest()

    def _iter_range(start: int, end: int) -> Iterator[bytes]:
        if start > end or total <= 0:
            return
        seg = view[start : end + 1]
        for off in range(0, len(seg), STREAM_CHUNK_BYTES):
            yield bytes(seg[off : off + STREAM_CHUNK_BYTES])

    return StreamBody(
        total=total,
        etag=f'"sc{meeting_id}-{idx}-{digest}"',
        content_type="image/jpeg",
        iter_range=_iter_range,
        cache_control="no-store",
    )


__all__ = ["get_meeting_screen_chapter_thumb", "list_meeting_screen_chapters"]
