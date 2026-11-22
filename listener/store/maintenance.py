"""Manutenção do banco SQLite (F6, U-010, CP3): projeção de espaço em disco, backup online com progresso e
cancelamento cooperativo, e mudança segura da pasta do banco (copia validada + ponteiro atômico; nunca apaga a origem).

Privacidade (D-053): nenhum caminho de pasta do usuário vai para o log — só contagens, tamanhos e estados."""
from __future__ import annotations

import shutil
import sqlite3
from collections.abc import Callable
from contextlib import closing, suppress
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from ..config import bootstrap
from ..log import get_logger
from ..model import MeetingStatus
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
    return dst


def _collect_db_files(store: Store) -> list[str]:
    names = [MAIN_FILE, *store.audio_files(), *store.screen.files()]
    seen: set[str] = set()
    out: list[str] = []
    for name in names:
        if name not in seen and (store.base_dir / name).exists():
            seen.add(name)
            out.append(name)
    return out


def _backup_one(src_path: Path, tmp_path: Path, *, idx: int, total_files: int, name: str,
                on_progress: ProgressCallback | None, cancelled: CancelCheck | None) -> None:
    _check_cancelled(cancelled)
    total_units = max(1, total_files * 100)

    def _progress(_status: int, remaining: int, total: int) -> None:
        _check_cancelled(cancelled)
        if on_progress is not None:
            frac = (total - remaining) / total if total > 0 else 1.0
            done = min(total_units, max(0, round((idx + frac) * 100)))
            on_progress(done, total_units, name)

    with closing(sqlite3.connect(str(src_path), timeout=5.0)) as src_conn, closing(sqlite3.connect(str(tmp_path))) as dst_conn:
        src_conn.backup(dst_conn, pages=BACKUP_PAGES, progress=_progress)
    if on_progress is not None:
        on_progress((idx + 1) * 100, total_units, name)


def _verify_main_copy(main_copy: Path) -> int:
    with closing(sqlite3.connect(str(main_copy))) as conn:
        check = conn.execute("PRAGMA quick_check").fetchall()
        if check != [("ok",)]:
            raise RuntimeError("A cópia do banco principal falhou na verificação de integridade.")
        return int(conn.execute("SELECT COUNT(*) FROM meetings").fetchone()[0])


def _cleanup_temps(paths: list[Path]) -> None:
    for p in paths:
        for suffix in ("", "-wal", "-shm"):
            with suppress(OSError):
                Path(str(p) + suffix).unlink()


def backup_db(store: Store, dest_dir: Path, *, on_progress: ProgressCallback | None = None,
              cancelled: CancelCheck | None = None) -> BackupResult:
    """Faz backup online de `listener.db` e de cada arquivo mensal (`audio` e `screen`) para `dest_dir`."""
    dst = _validate_dest(store.base_dir, dest_dir)
    dst.mkdir(parents=True, exist_ok=True)
    files = _collect_db_files(store)
    if not files:
        raise RuntimeError("Nenhum arquivo do banco encontrado para backup.")
    staged: list[tuple[str, Path]] = []
    temps: list[Path] = []
    try:
        for idx, name in enumerate(files):
            tmp_path = dst / f".{name}.backup.tmp"
            _cleanup_temps([tmp_path])
            temps.append(tmp_path)
            _backup_one(store.base_dir / name, tmp_path, idx=idx, total_files=len(files), name=name,
                        on_progress=on_progress, cancelled=cancelled)
            staged.append((name, tmp_path))
        _check_cancelled(cancelled)
        main_tmp = next(p for name, p in staged if name == MAIN_FILE)
        meetings_count = _verify_main_copy(main_tmp)
        for name, tmp_path in staged:
            target = dst / name
            tmp_path.replace(target)
            for sidecar in (Path(f"{target}-wal"), Path(f"{target}-shm")):
                with suppress(OSError):
                    sidecar.unlink()
        temps.clear()
    except _BackupCancelledError:
        _cleanup_temps(temps)
        log.info("backup do banco cancelado pelo usuário")
        return BackupResult(dest_dir=dst, files_copied=(), total_bytes=0, meetings_count=0, cancelled=True)
    except BaseException:
        _cleanup_temps(temps)
        raise
    copied = tuple(name for name, _ in staged)
    total_bytes = sum((dst / name).stat().st_size for name in copied)
    log.info("backup do banco concluído: %d arquivo(s), %d byte(s), %d reunião(ões)", len(copied), total_bytes, meetings_count)
    return BackupResult(dest_dir=dst, files_copied=copied, total_bytes=total_bytes, meetings_count=meetings_count)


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
