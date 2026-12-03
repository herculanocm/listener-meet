"""F6 Lote 6C: especificação do tema (`ui.theme` / `THEME_MODES`), `bootstrap.write_db_dir` atômico e manutenção do banco
(`project_storage`, `backup_db` + cancelamento + limpeza de sidecars `-wal`/`-shm`, `move_db`, U-010)."""
from __future__ import annotations

import logging
import os
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from listener.config import bootstrap
from listener.config.defaults import SPECS, THEME_MODES
from listener.model import JobKind
from listener.store.maintenance import backup_db, move_db, project_storage
from tests.log_privacy import ROOT, leaks


# ---------------------------------------------------------------- 1. Tema e bootstrap atômico
def test_theme_setting_spec_matches_theme_modes():
    spec = SPECS["ui.theme"]
    assert THEME_MODES == ("system", "light", "dark") and spec.default == "system" and spec.choices == frozenset(THEME_MODES)
    assert spec.value("dark") == "dark" and spec.error("roxo") is not None


def test_bootstrap_write_db_dir_is_atomic_and_cleans_up_temp_files(tmp_path, monkeypatch):
    cfg = tmp_path / "cfg"
    target = tmp_path / "meu-banco"
    replaced: list[tuple[Path, Path]] = []
    real_replace = os.replace

    def spy_replace(src: Any, dst: Any) -> None:
        replaced.append((Path(src), Path(dst)))
        real_replace(src, dst)

    monkeypatch.setattr(os, "replace", spy_replace)
    pointer = bootstrap.write_db_dir(cfg, target)
    assert bootstrap.read_db_dir(cfg) == target and len(replaced) == 1
    assert replaced[0][0].parent == pointer.parent and replaced[0][1] == pointer
    assert not list(cfg.glob("*.tmp"))

    def boom(_src: Any, _dst: Any) -> None:
        raise OSError("disco cheio")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError, match="disco cheio"):
        bootstrap.write_db_dir(cfg, tmp_path / "outro")
    assert bootstrap.read_db_dir(cfg) == target and not list(cfg.glob("*.tmp"))


# ---------------------------------------------------------------- 2. Manutenção do banco (U-010)
def test_project_storage_handles_empty_and_populated_database(store):
    empty = project_storage(store)
    assert empty.meetings_count == 0 and empty.total_hours == 0.0 and empty.bytes_per_hour == 0.0
    assert empty.proj_30d_bytes == 0 and empty.proj_90d_bytes == 0 and empty.proj_365d_bytes == 0
    assert empty.main_bytes > 0 and empty.total_bytes == empty.main_bytes + empty.audio_bytes + empty.screen_bytes
    assert empty.free_bytes > 0

    mid = store.create_meeting("Sprint", "teams", None, None)
    store.insert_chunk(mid, "L", 0, 0, 16000, 16000, 0, b"fLaC" + b"\x00" * 4096)
    store.screen.ensure_file(mid)
    store.screen.insert_chunk(mid, idx=0, t_start_ms=0, t_end_ms=5000, frames=5, width=640, height=360, codec="mp4v",
                             data=b"\x01" * 2048)
    store.finish_meeting(mid, 1_800_000)

    proj = project_storage(store)
    assert proj.meetings_count == 1 and proj.total_hours == pytest.approx(0.5)
    assert proj.audio_bytes > 0 and proj.screen_bytes > 0 and proj.bytes_per_hour > 0
    assert 0 < proj.proj_30d_bytes < proj.proj_90d_bytes < proj.proj_365d_bytes


def test_backup_db_copies_all_files_validates_rejects_conflicts_and_supports_cancel(store, tmp_path, caplog):
    mid = store.create_meeting("Planejamento", "zoom", None, None)
    store.insert_chunk(mid, "R", 0, 0, 16000, 16000, 0, b"fLaC" + b"\x02" * 2048)
    store.screen.ensure_file(mid)
    store.screen.insert_chunk(mid, idx=0, t_start_ms=0, t_end_ms=1000, frames=1, width=320, height=240, codec="mp4v",
                             data=b"\x03" * 1024)
    store.finish_meeting(mid, 60_000)

    with pytest.raises(ValueError, match="diferente"):
        backup_db(store, store.base_dir)
    with pytest.raises(ValueError, match="dentro"):
        backup_db(store, store.base_dir / "subpasta")

    ticks: list[tuple[int, int, str]] = []
    dest = tmp_path / "backup-ok"
    with caplog.at_level(logging.INFO, logger="listener.store.maintenance"):
        res = backup_db(store, dest, on_progress=lambda d, t, n: ticks.append((d, t, n)))
    assert not res.cancelled and res.meetings_count == 1 and res.total_bytes > 0
    assert len(res.files_copied) == 3 and all((dest / name).exists() for name in res.files_copied)
    assert ticks and ticks[-1][0] == ticks[-1][1]
    assert str(dest) not in caplog.text and str(store.base_dir) not in caplog.text
    with sqlite3.connect(str(dest / "listener.db")) as conn:
        assert conn.execute("PRAGMA quick_check").fetchall() == [("ok",)]
        assert conn.execute("SELECT title FROM meetings WHERE id = ?", (mid,)).fetchone() == ("Planejamento",)

    cancel_dir = tmp_path / "backup-cancel"
    calls = 0

    def cancel_after_first() -> bool:
        nonlocal calls
        calls += 1
        return calls >= 2

    cancelled = backup_db(store, cancel_dir, cancelled=cancel_after_first)
    assert cancelled.cancelled is True and cancelled.files_copied == ()
    assert not list(cancel_dir.glob("*"))


def test_backup_db_removes_stale_wal_and_shm_sidecars_in_destination(store, tmp_path):
    dest = tmp_path / "bkp"
    dest.mkdir()
    stale_wal = dest / "listener.db-wal"
    stale_shm = dest / "listener.db-shm"
    stale_wal.write_bytes(b"stale")
    stale_shm.write_bytes(b"stale")
    res = backup_db(store, dest)
    assert not res.cancelled and not stale_wal.exists() and not stale_shm.exists()


def test_move_db_refuses_active_work_copies_atomically_and_keeps_old_dir(store, tmp_path):
    cfg = tmp_path / "cfg"
    dest = tmp_path / "nova-pasta"
    mid = store.create_meeting("Em curso", "teams", None, None)
    with pytest.raises(RuntimeError, match="gravação"):
        move_db(store, cfg, dest)

    store.finish_meeting(mid, 30_000)
    jid = store.jobs.enqueue(mid, JobKind.MEETING)
    with pytest.raises(RuntimeError, match="fila"):
        move_db(store, cfg, dest)
    store.jobs.request_cancel(jid)

    res = move_db(store, cfg, dest)
    assert not res.cancelled and res.meetings_count == 1
    assert bootstrap.read_db_dir(cfg) == dest.resolve()
    assert (store.base_dir / "listener.db").exists() and (dest / "listener.db").exists()
    assert leaks(ROOT / "listener/store/maintenance.py") == []
