"""Testes F6.9 (Critério 1): migração v15 (`screen_chapters`), downgrade v15->v14, extração por MAD em CPU pura e quadro sob demanda."""
from __future__ import annotations

import io
import sqlite3
from pathlib import Path

import numpy as np
from PIL import Image

from listener.media.screen_chapters import (
    ensure_chapters,
    extract_chapters,
    extract_frame_bytes,
    extract_frame_jpeg,
)
from listener.screen_rec.segment import SegmentEncoder
from listener.store import Store
from listener.store import downgrade as down
from listener.store.screen_chapters import ScreenChapterInsert
from listener.store.schema import MAIN_SCHEMA_VERSION


def _slide_bgra(width: int, height: int, bg: tuple[int, int, int], bar: tuple[int, int, int] | None = None) -> np.ndarray:
    """Cria um quadro BGRA sintético de alto contraste para simular troca de slide."""
    arr = np.zeros((height, width, 4), dtype=np.uint8)
    arr[:, :, 0], arr[:, :, 1], arr[:, :, 2], arr[:, :, 3] = bg[2], bg[1], bg[0], 255
    if bar is not None:
        arr[height // 4 : (3 * height) // 4, width // 6 : (5 * width) // 6, :3] = (bar[2], bar[1], bar[0])
    return arr


def _encode_frames(frames: list[tuple[int, np.ndarray]], *, width: int = 320, height: int = 180) -> bytes:
    enc = SegmentEncoder(width, height, max_side=width, fps=1)
    for t_ms, bgra in frames:
        enc.add(bgra, t_ms)
    seg = enc.close(t_end_ms=frames[-1][0] + 1000)
    assert seg is not None
    return seg.data


def _seed_screen_meeting(store: Store) -> int:
    mid = store.create_meeting("Demo visual", "teams", None, None)
    store.finish_meeting(mid, 95_000)
    store.screen.ensure_file(mid)
    s1 = _slide_bgra(320, 180, (20, 30, 40))
    s1_blink = s1.copy()
    s1_blink[0:4, 0:4, :3] = (255, 255, 255)   # piscada mínima de cursor -> ignorada
    s2 = _slide_bgra(320, 180, (235, 235, 240), bar=(30, 80, 200))
    s3 = _slide_bgra(320, 180, (15, 110, 60), bar=(240, 210, 40))
    mp4_0 = _encode_frames([(0, s1), (4000, s1), (6000, s1_blink), (10_000, s2), (14_000, s2)])
    mp4_1 = _encode_frames([(80_000, s3), (86_000, s3)])
    store.screen.insert_chunk(mid, idx=0, t_start_ms=0, t_end_ms=15_000, frames=5, width=320, height=180, codec="libx264", data=mp4_0)
    store.screen.insert_chunk(mid, idx=1, t_start_ms=80_000, t_end_ms=87_000, frames=2, width=320, height=180, codec="libx264", data=mp4_1)
    return mid


def test_v15_migration_downgrade_reupgrade_and_meeting_cascade(tmp_path: Path) -> None:
    """Critério 1: tabela `screen_chapters` criada na v15, removida no downgrade v14, recriada ao reabrir e limpa em cascata."""
    db_dir = tmp_path / "db"
    with Store(db_dir) as s:
        assert s.schema_version() == MAIN_SCHEMA_VERSION >= 15
        mid = s.create_meeting("Teste v15", None, None, None)
        s.screen_chapters.replace_for_meeting(
            mid, [ScreenChapterInsert(0, 0, 0, 320, 180, 1.0, b"\xff\xd8\xff\xe0jpeg")],
        )
        assert s.screen_chapters.has_chapters(mid) and len(s.screen_chapters.list_for_meeting(mid)) == 1
        assert s.screen_chapters.get_thumb(mid, 0) == b"\xff\xd8\xff\xe0jpeg"
        s.delete_meeting(mid)
        assert not s.screen_chapters.has_chapters(mid)

    assert down.downgrade(db_dir, 14) == list(range(MAIN_SCHEMA_VERSION, 14, -1))
    with sqlite3.connect(db_dir / "listener.db") as conn:
        tables = {str(r[0]) for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert "screen_chapters" not in tables

    with Store(db_dir) as s2:
        assert s2.schema_version() == MAIN_SCHEMA_VERSION
        mid2 = s2.create_meeting("Após re-upgrade", None, None, None)
        assert s2.screen_chapters.replace_for_meeting(
            mid2, [ScreenChapterInsert(0, 1000, 0, 160, 90, 0.5, b"\xff\xd8\xff\xd9")],
        ) == 1


def test_extract_chapters_detects_slide_changes_ignores_cursor_and_skips_corrupt(tmp_path: Path) -> None:
    """Detecta slide inicial, mudança real, novo trecho após lacuna; ignora piscada pequena e pula pedaço corrompido."""
    with Store(tmp_path / "db") as s:
        mid = _seed_screen_meeting(s)
        s.screen.insert_chunk(
            mid, idx=2, t_start_ms=88_000, t_end_ms=92_000, frames=1, width=320, height=180, codec="libx264", data=b"corrupt-mp4",
        )
        chapters = ensure_chapters(s, mid)
        assert [c["t_ms"] for c in chapters] == [0, 10_000, 80_000]
        assert [c["idx"] for c in chapters] == [0, 1, 2]
        assert chapters[0]["diff_score"] == 1.0 and chapters[1]["diff_score"] >= 0.065
        thumb = s.screen_chapters.get_thumb(mid, 1)
        assert thumb is not None and thumb.startswith(b"\xff\xd8")
        with Image.open(io.BytesIO(thumb)) as im:
            assert max(im.size) <= 480


def test_extract_chapters_respects_max_chapters_and_extract_frame_bytes(tmp_path: Path) -> None:
    """Teto `max_chapters` preserva primeiro, último e maiores mudanças; `extract_frame_*` devolve JPEG/PNG válidos."""
    with Store(tmp_path / "db") as s:
        mid = s.create_meeting("Capítulos densos", "teams", None, None)
        s.screen.ensure_file(mid)
        colors = [(10, 10, 10), (240, 240, 240), (20, 40, 220), (230, 200, 20), (15, 180, 70)]
        frames = [(i * 6000, _slide_bgra(320, 180, col)) for i, col in enumerate(colors)]
        s.screen.insert_chunk(
            mid, idx=0, t_start_ms=0, t_end_ms=30_000, frames=len(frames), width=320, height=180, codec="libx264",
            data=_encode_frames(frames),
        )
        capped = extract_chapters(s, mid, max_chapters=3)
        assert len(capped) == 3
        assert [c.idx for c in capped] == [0, 1, 2]
        assert capped[0].t_ms == 0 and capped[-1].t_ms == 24_000

        jpg = extract_frame_jpeg(s, mid, 12_000, max_side=200)
        assert jpg is not None and jpg[0].startswith(b"\xff\xd8") and max(jpg[1], jpg[2]) <= 200
        png = extract_frame_bytes(s, mid, 12_000, fmt="png", max_side=None)
        assert png is not None and png[0].startswith(b"\x89PNG") and (png[1], png[2]) == (320, 180)
        assert extract_frame_jpeg(s, mid, 50_000) is None


def test_replace_for_deleted_meeting_and_orphan_chapters_without_chunks(tmp_path: Path) -> None:
    """Corridas B2: `replace_for_meeting` em reunião apagada devolve 0; capítulos órfãos sem chunks são ignorados."""
    from listener.llm.jobconfig import LlmJobConfig
    from listener.pipeline import minutes_visual

    with Store(tmp_path / "db") as s:
        mid = _seed_screen_meeting(s)
        assert len(ensure_chapters(s, mid)) == 3
        s.screen.delete_for_meeting(mid)
        assert s.screen_chapters.has_chapters(mid)
        assert ensure_chapters(s, mid) == []
        assert minutes_visual.select_visual_frames(s, mid, 4) == ()
        s.providers.update_provider("gemini", api_key="chave-b2-1234567890", fast_model="gemini-2.5-flash", strong_model="gemini-2.5-pro")
        s.providers.set_active("gemini", llm=True)
        assert minutes_visual.estimate_visual_count(s, mid, LlmJobConfig.from_store(s)) == 0
        s.delete_meeting(mid)
        assert s.screen_chapters.replace_for_meeting(mid, [ScreenChapterInsert(0, 0, 0, 160, 90, 1.0, b"\xff\xd8\xff\xd9")]) == 0
