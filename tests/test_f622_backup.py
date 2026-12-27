"""F6.22. Restauração de teste, cobertura dos meses e proteção da origem."""
from __future__ import annotations

import sqlite3
import threading
from contextlib import closing
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from listener.capture.audio import encode_flac
from listener.model import SummaryKind
from listener.store import Store, maintenance
from listener.store.backup_check import BackupError
from listener.store.summaries import SummaryInsert
from tests.test_screen_chapters import _encode_frames, _slide_bgra
from tests.test_service_api import _req, svc  # noqa: F401


def add_media(store: Store, mid: int) -> None:
    data = encode_flac(np.zeros(16000, dtype=np.float32), 16000)
    for channel in ("L", "R"):
        store.insert_chunk(mid, channel, 0, 0, 16000, 16000, 0, data)
    store.screen.ensure_file(mid)
    mp4 = _encode_frames([(0, _slide_bgra(320, 180, (20, 30, 40)))])
    store.screen.insert_chunk(mid, idx=0, t_start_ms=0, t_end_ms=1000, frames=1, width=320, height=180, codec="libx264", data=mp4)


def test_two_months_restore_media_and_minutes_without_changing_source(store: Store, tmp_path: Path, monkeypatch: Any) -> None:
    from listener.store import meetings

    ids = []
    for month in ("01", "03"):
        monkeypatch.setattr(meetings, "_now", lambda: f"2026-{month}-10T10:00:00-03:00")  # noqa: B023
        mid = store.create_meeting("Teste", None, None, None)
        ids.append(mid)
        add_media(store, mid)
        store.finish_meeting(mid, 1000)
        store.summaries.insert(SummaryInsert(mid, SummaryKind.MINUTES, "{}", "Ata", "fake", "x", "1", None, None, "pt"))
    target = tmp_path / "copia"
    target.mkdir()
    result = maintenance.backup_db(store, target)
    assert result.meetings_count == 2 and len(result.files_copied) >= 5
    with closing(sqlite3.connect((target / "listener.db").as_uri() + "?mode=ro&immutable=1", uri=True)) as copy:
        for mid in ids:
            assert copy.execute("SELECT text_llm FROM summaries WHERE meeting_id=?", (mid,)).fetchone() == ("Ata",)
            audio, screen, duration = copy.execute(
                "SELECT audio_file, screen_file, duration_ms FROM meetings WHERE id=?", (mid,)).fetchone()
            assert duration == 1000 and (target / audio).is_file() and (target / screen).is_file()
            assert len(store.screen.list_chunks(mid)) == 1 and len(store.audio.list_chunks(mid)) == 2


def test_missing_month_disk_full_and_cancellation_never_publish(store: Store, tmp_path: Path, monkeypatch: Any) -> None:
    mid = store.create_meeting("Teste", None, None, None)
    store.finish_meeting(mid, 0)
    target = tmp_path / "copia"
    with pytest.raises(BackupError, match="sincronização"):
        maintenance.backup_db(store, tmp_path / "OneDrive" / "copia")
    with monkeypatch.context() as patch:
        patch.setattr(maintenance, "_disk_free", lambda path: 0)
        with pytest.raises(BackupError, match="Espaço"):
            maintenance.backup_db(store, target)
    stop = threading.Event()
    result = maintenance.backup_db(store, target, cancelled=stop.is_set,
                                   on_progress=lambda done, total, name: stop.set() if done > total // 2 else None)
    assert result.cancelled and not target.exists()
    store.core.execute("UPDATE meetings SET screen_file=? WHERE id=?", ("listener-screen-2020-01.db", mid))
    with pytest.raises(BackupError, match="tela ausente"):
        maintenance.backup_db(store, target)
    assert not target.exists() and store.get_meeting(mid)


def test_wrong_audio_duration_and_concurrent_write_refuse_backup(store: Store, tmp_path: Path) -> None:
    mid = store.create_meeting("Teste", None, None, None)
    target = tmp_path / "copia"
    with pytest.raises(BackupError, match="gravação"):
        maintenance.backup_db(store, target)
    add_media(store, mid)
    store.finish_meeting(mid, 2000)
    with store.core.transaction(), pytest.raises(sqlite3.OperationalError):
        maintenance.backup_db(store, target)
    with pytest.raises(BackupError, match="cobertura"):
        maintenance.backup_db(store, target)
    assert not target.exists() and store.get_meeting(mid)


def test_backup_excludes_recording_and_cancel_survives_reconnect(svc: Any, tmp_path: Path, monkeypatch: Any) -> None:  # noqa: F811
    server, rt, _ = svc
    entered, resume = threading.Event(), threading.Event()
    backup = maintenance._backup_one

    def pause(*args: Any, **kwargs: Any) -> None:
        entered.set()
        assert resume.wait(5)
        backup(*args, **kwargs)

    monkeypatch.setattr(maintenance, "_backup_one", pause)
    target = tmp_path / "copia"
    route = "/api/storage/backup"
    body = {"target_dir": str(target)}
    try:
        assert _req(server, "POST", route, body)[0] == 200 and entered.wait(3)
        assert _req(server, "POST", route, body)[0] == 400
        with pytest.raises(ValueError, match="backup"):
            rt._start_recording_impl({})
        active = _req(server, "GET", route)[1]
        assert _req(server, "POST", route + "/cancel", {"id": "anterior"})[0] == 400
        assert _req(server, "GET", route)[1]["status"] == "running"
        assert _req(server, "POST", route + "/cancel", {"id": active["id"]})[1]["status"] == "cancelling"
    finally:
        resume.set()
    rt.backup._thread.join(5)
    assert _req(server, "GET", route)[1]["status"] == "cancelled" and not target.exists()


@pytest.mark.parametrize("cancel", [True, False])
def test_interruption_during_publication_never_leaves_main(store: Store, tmp_path: Path, monkeypatch: Any, cancel: bool) -> None:
    target = tmp_path / "copia"
    target.mkdir()
    stop = threading.Event()
    link = maintenance.os.link

    def interrupt(src: Path, dst: Path) -> None:
        link(src, dst)
        if cancel:
            stop.set()
        else:
            dst.rename(tmp_path / "movido")

    monkeypatch.setattr(maintenance.os, "link", interrupt)
    if cancel:
        assert maintenance.backup_db(store, target, cancelled=stop.is_set).cancelled
    else:
        with pytest.raises(BackupError, match="mudou"):
            maintenance.backup_db(store, target)
    assert not list(target.iterdir())
