"""Manutenção do banco SQLite (F6, U-010, CP3): projeção de espaço em disco, backup online com progresso e
cancelamento cooperativo, e mudança segura da pasta do banco (copia validada + ponteiro atômico; nunca apaga a origem).

Privacidade (D-053): nenhum caminho de pasta do usuário vai para o log — só contagens, tamanhos e estados."""
from __future__ import annotations

import os
import shutil
import sqlite3
import tempfile
from collections.abc import Callable
from contextlib import ExitStack, closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from ..config import bootstrap
from ..log import get_logger
from ..model import MeetingStatus
from ..platform.common.paths import synced_folder_name
from .backup_check import BackupError, verify
from .core import MAIN_FILE

if TYPE_CHECKING:
    from .db import Store

log = get_logger("store.maintenance")

BACKUP_PAGES = 64
MS_PER_HOUR = 3_600_000.0
SECONDS_PER_DAY = 86_400.0
type ProgressCallback = Callable[[int, int, str], None]
type CancelCheck = Callable[[], bool]


class _BackupCancelledError(Exception):
    """Sinal interno para interromper `sqlite3.Connection.backup` de forma cooperativa."""


def _check_cancelled(cancelled: CancelCheck | None) -> None:
    if cancelled is not None and cancelled():
        raise _BackupCancelledError


@dataclass(frozen=True, slots=True)
class StorageProjection:
    main_bytes: int
    audio_bytes: int
    screen_bytes: int
    total_bytes: int
    free_bytes: int
    meetings_count: int
    total_hours: float
    bytes_per_hour: float
    proj_30d_bytes: int
    proj_90d_bytes: int
    proj_365d_bytes: int


@dataclass(frozen=True, slots=True)
class BackupResult:
    dest_dir: Path
    files_copied: tuple[str, ...]
    total_bytes: int
    meetings_count: int
    cancelled: bool = False


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    return dt.astimezone()


def _disk_free(path: Path) -> int:
    try:
        return int(shutil.disk_usage(path).free)
    except OSError:
        return 0


def project_storage(store: Store) -> StorageProjection:
    """Mede o tamanho atual do banco (principal, áudio, tela), espaço livre e projeção de crescimento (30/90/365 dias)."""
    sizes = store.db_sizes()
    main_bytes = int(sizes.get("main", 0))
    audio_bytes = int(sizes.get("audio", 0))
    screen_bytes = int(sizes.get("screen", 0))
    total_bytes = main_bytes + audio_bytes + screen_bytes
    free_bytes = _disk_free(store.base_dir)
    row = store._q(
        "SELECT COUNT(*), COALESCE(SUM(COALESCE(duration_ms, 0)), 0), MIN(started_at), MAX(started_at) FROM meetings"
    )[0]
    meetings_count = int(row[0] or 0)
    total_ms = int(row[1] or 0)
    total_hours = total_ms / MS_PER_HOUR if total_ms > 0 else 0.0
    bytes_per_hour = (total_bytes / total_hours) if total_hours > 0.0 else 0.0
    if meetings_count <= 0 or total_bytes <= 0:
        return StorageProjection(
            main_bytes=main_bytes, audio_bytes=audio_bytes, screen_bytes=screen_bytes, total_bytes=total_bytes,
            free_bytes=free_bytes, meetings_count=meetings_count, total_hours=total_hours, bytes_per_hour=bytes_per_hour,
            proj_30d_bytes=0, proj_90d_bytes=0, proj_365d_bytes=0,
        )
    first_dt = _parse_iso(str(row[2]) if row[2] else None)
    last_dt = _parse_iso(str(row[3]) if row[3] else None)
    now_dt = datetime.now().astimezone()
    if first_dt is not None:
        end_dt = max(now_dt, last_dt) if last_dt is not None else now_dt
        span_days = max(1.0, (end_dt - first_dt).total_seconds() / SECONDS_PER_DAY)
    else:
        span_days = 1.0
    bytes_per_day = total_bytes / span_days
    return StorageProjection(
        main_bytes=main_bytes, audio_bytes=audio_bytes, screen_bytes=screen_bytes, total_bytes=total_bytes,
        free_bytes=free_bytes, meetings_count=meetings_count, total_hours=total_hours, bytes_per_hour=bytes_per_hour,
        proj_30d_bytes=round(bytes_per_day * 30.0),
        proj_90d_bytes=round(bytes_per_day * 90.0),
        proj_365d_bytes=round(bytes_per_day * 365.0),
    )


def _validate_dest(src_dir: Path, dest_dir: Path) -> Path:
    src = src_dir.resolve()
    dst = dest_dir.expanduser().resolve()
    if dst == src:
        raise ValueError("A pasta de destino precisa ser diferente da pasta atual do banco.")
    if src in dst.parents:
        raise ValueError("A pasta de destino não pode ficar dentro da pasta atual do banco.")
    if synced_folder_name(dst) or synced_folder_name(dest_dir):
        raise BackupError("Escolha uma pasta fora dos serviços de sincronização.")
    if dst.exists() and (not dst.is_dir() or any(dst.iterdir())):
        raise BackupError("Destino ocupado. Escolha uma pasta vazia ou nova.")
    return dst


def _snapshots(store: Store, readers: ExitStack) -> dict[str, sqlite3.Connection]:
    # Prende a mesma versão dos bancos WAL. Libera os escritores antes de copiar as páginas.
    with ExitStack() as writers:
        sources = {}
        for name in [MAIN_FILE, *store.audio_files(), *store.screen.files()]:
            path = store.base_dir / name
            if not path.is_file() or path.is_symlink():
                raise BackupError("Arquivo da base ausente ou inválido.")
            uri = path.resolve().as_uri()
            lock = writers.enter_context(closing(sqlite3.connect(uri + "?mode=rw", uri=True, timeout=0)))
            lock.execute("BEGIN IMMEDIATE")
            source = readers.enter_context(closing(sqlite3.connect(uri + "?mode=ro", uri=True)))
            source.execute("BEGIN")
            source.execute("SELECT count(*) FROM sqlite_master").fetchone()
            sources[name] = source
        if store.meetings.list_by_status(MeetingStatus.RECORDING) or store.meetings.list_by_status(MeetingStatus.PAUSED):
            raise BackupError("Encerre a gravação antes de fazer o backup.")
    return sources


def _backup_one(src_conn: sqlite3.Connection, tmp_path: Path, *, idx: int, total_files: int, name: str,
                on_progress: ProgressCallback | None, cancelled: CancelCheck | None) -> None:
    _check_cancelled(cancelled)
    total_units = max(1, total_files * 200)

    def _progress(_status: int, remaining: int, total: int) -> None:
        _check_cancelled(cancelled)
        if on_progress is not None:
            frac = (total - remaining) / total if total > 0 else 1.0
            done = idx * 100 + (100 if remaining == 0 else min(99, max(1, round(frac * 100))))
            on_progress(done, total_units, name)

    with closing(sqlite3.connect(str(tmp_path))) as dst_conn:
        src_conn.backup(dst_conn, pages=BACKUP_PAGES, progress=_progress)
    if on_progress is not None:
        on_progress((idx + 1) * 100, total_units, name)


def _check_links(stage: Path, dst: Path, linked: list[str]) -> None:
    if dst.resolve() != dst or {p.name for p in dst.iterdir()} != set(linked):
        raise BackupError("O destino mudou durante a cópia.")
    for name in linked:
        target = dst / name
        if target.is_symlink() or not target.samefile(stage / name):
            raise BackupError("Um arquivo no destino mudou durante a cópia.")


def _publish(stage: Path, dst: Path, files: list[str], cancelled: CancelCheck | None) -> None:
    if dst.resolve() != dst or stage.resolve() != stage:
        raise BackupError("O destino mudou durante a cópia.")
    _check_cancelled(cancelled)
    if not dst.exists():
        stage.rename(dst)
        return
    # Uma pasta vazia já existente não pode ser substituída no Windows.
    # O vínculo é exclusivo e a base principal só aparece depois dos anexos.
    if not dst.is_dir() or any(dst.iterdir()):
        raise BackupError("Destino ocupado. Escolha uma pasta vazia ou nova.")
    linked: list[str] = []
    complete = False
    try:
        for name in reversed(files):
            _check_links(stage, dst, linked)
            _check_cancelled(cancelled)
            os.link(stage / name, dst / name)
            linked.append(name)
        _check_links(stage, dst, linked)
        complete = True
    except OSError as exc:
        raise BackupError("Falha ao publicar. Escolha uma pasta nova em disco local.") from exc
    finally:
        if not complete and dst.resolve() == dst:
            for name in linked:
                target = dst / name
                if not target.is_symlink() and target.exists() and target.samefile(stage / name):
                    target.unlink()


def _copy(store: Store, stage: Path, progress: ProgressCallback | None, cancelled: CancelCheck | None) -> list[str]:
    with ExitStack() as readers:
        sources = _snapshots(store, readers)
        size = sum(db.execute("PRAGMA page_count").fetchone()[0] * db.execute("PRAGMA page_size").fetchone()[0]
                   for db in sources.values())
        if _disk_free(stage) < size:
            raise BackupError("Espaço insuficiente no destino.")
        for idx, (name, db) in enumerate(sources.items()):
            _backup_one(db, stage / name, idx=idx, total_files=len(sources), name=name, on_progress=progress, cancelled=cancelled)
    return list(sources)


def backup_db(store: Store, dest_dir: Path, *, on_progress: ProgressCallback | None = None,
              cancelled: CancelCheck | None = None) -> BackupResult:
    """F6.22. Publica somente após a restauração de teste em leitura."""
    dst = _validate_dest(store.base_dir, dest_dir)
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        _check_cancelled(cancelled)
        with tempfile.TemporaryDirectory(dir=dst.parent, prefix=".listener-backup-") as temp:
            stage = Path(temp) / "db"
            stage.mkdir()
            files = _copy(store, stage, on_progress, cancelled)
            verified = 0

            def report(name: str) -> None:
                nonlocal verified
                verified += 1
                if on_progress:
                    on_progress((len(files) + verified) * 100, len(files) * 200, name)

            count = verify(stage, files, lambda: _check_cancelled(cancelled), report)
            total = sum((stage / name).stat().st_size for name in files)
            _check_cancelled(cancelled)
            _publish(stage, dst, files, cancelled)
    except _BackupCancelledError:
        log.info("backup do banco cancelado pelo usuário")
        return BackupResult(dst, (), 0, 0, cancelled=True)
    log.info("backup verificado: %d arquivo(s), %d byte(s), %d reunião(ões)", len(files), total, count)
    return BackupResult(dst, tuple(files), total, count)


def move_db(store: Store, config_dir: Path, dest_dir: Path, *, on_progress: ProgressCallback | None = None,
            cancelled: CancelCheck | None = None) -> BackupResult:
    """Copia o banco validado para `dest_dir` e atualiza o ponteiro atomicamente; nunca apaga a pasta antiga (CP3)."""
    if store.meetings.list_by_status(MeetingStatus.RECORDING):
        raise RuntimeError("Não é possível mover o banco enquanto uma gravação está em andamento.")
    if store.jobs.active():
        raise RuntimeError("Não é possível mover o banco enquanto há tarefas ativas na fila de processamento.")
    expected_meetings = int(store._q("SELECT COUNT(*) FROM meetings")[0][0])
    result = backup_db(store, dest_dir, on_progress=on_progress, cancelled=cancelled)
    if result.cancelled:
        return result
    if result.meetings_count != expected_meetings:
        raise RuntimeError("A contagem de reuniões divergiu na cópia; a pasta atual do banco foi mantida.")
    bootstrap.write_db_dir(config_dir, result.dest_dir)
    log.info("pasta do banco alterada: %d arquivo(s), %d byte(s), %d reunião(ões)", len(result.files_copied),
             result.total_bytes, result.meetings_count)
    return result


__all__ = ["BACKUP_PAGES", "BackupResult", "StorageProjection", "backup_db", "move_db", "project_storage"]
