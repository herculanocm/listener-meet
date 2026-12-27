"""F6.22. Conferência isolada da cópia, sem migrações, anexos automáticos ou escrita."""
from __future__ import annotations

import io
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

from ..model import MeetingStatus, SummaryKind, SummaryStatus
from .core import LEGACY_AUDIO_FILE, MAIN_FILE
from .screen_file import SCREEN_FILE_PREFIX


class BackupError(ValueError):
    """Mensagem segura para a interface, sem dados da base."""


def _sample_audio(db: sqlite3.Connection, mid: int, channel: str, idx: int) -> None:
    from ..capture.audio import decode_flac

    data, frames, rate = db.execute("SELECT flac, frames, sample_rate FROM audio_chunks WHERE meeting_id=? AND channel=? AND idx=?",
                                    (mid, channel, idx)).fetchone()
    samples, sr = decode_flac(data)
    if len(samples) != frames or sr != rate:
        raise BackupError("O trecho de áudio diverge da duração registrada.")


def _sample_screen(db: sqlite3.Connection, mid: int, idx: int) -> None:
    import av

    data, width, height = db.execute("SELECT mp4, width, height FROM screen_chunks WHERE meeting_id=? AND idx=?", (mid, idx)).fetchone()
    with av.open(io.BytesIO(data), mode="r", format="mp4") as video:
        frame = next(video.decode(video=0), None)
        if not frame or (frame.width, frame.height) != (width, height):
            raise BackupError("Não foi possível recuperar o quadro da tela.")


def _audio(db: sqlite3.Connection, expected: dict[int, int], sample: set[int], check: Callable[[], None]) -> None:
    last: dict[tuple[int, str], tuple[int, int]] = {}
    rows = db.execute("SELECT meeting_id, channel, idx, t_start_ms, frames, sample_rate, length(flac) FROM audio_chunks "
                      "ORDER BY meeting_id, channel, idx")
    for mid, channel, idx, start, frames, rate, size in rows:
        check()
        prev_idx, end = last.get((mid, channel), (-1, 0))
        if mid not in expected or channel not in ("L", "R") or idx != prev_idx + 1 or abs(start - end) > 50:
            raise BackupError("O áudio tem referência inválida ou trecho ausente.")
        if frames <= 0 or rate <= 0 or not size:
            raise BackupError("Trecho de áudio inválido.")
        last[mid, channel] = idx, start + round(1000 * frames / rate)
    for mid, duration in expected.items():
        for channel in ("L", "R"):
            idx, end = last.get((mid, channel), (-1, 0))
            if duration > 0 and (idx < 0 or abs(end - duration) > 50):
                raise BackupError("A cobertura dos canais diverge da duração da reunião.")
            if mid in sample and idx >= 0:
                for n in {0, idx}:
                    check()
                    _sample_audio(db, mid, channel, n)


def _screen(db: sqlite3.Connection, expected: dict[int, int], sample: set[int], check: Callable[[], None]) -> None:
    # Apagar a tela mantém a referência ao arquivo do mês, sem pedaços (D-113).
    last: dict[int, int] = {}
    rows = db.execute("SELECT meeting_id, idx, t_start_ms, t_end_ms, frames, length(mp4) FROM screen_chunks ORDER BY meeting_id, idx")
    for mid, idx, start, end, frames, size in rows:
        check()
        if mid not in expected or idx != last.get(mid, -1) + 1 or start < 0 or start >= end or frames <= 0 or not size:
            raise BackupError("A tela tem referência inválida ou trecho ausente.")
        last[mid] = idx
    for mid in sample.intersection(last):
        for n in {0, last[mid]}:
            check()
            _sample_screen(db, mid, n)


def _main(db: sqlite3.Connection, files: list[str]) -> tuple[int, dict[str, dict[int, int]], set[int]]:
    expected: dict[str, dict[int, int]] = {name: {} for name in files[1:]}
    rows = db.execute("SELECT id, audio_file, screen_file, duration_ms, status FROM meetings ORDER BY started_at, id").fetchall()
    recorded = []
    for mid, audio_file, screen, duration, status in rows:
        if status in (MeetingStatus.RECORDING, MeetingStatus.PAUSED):
            raise BackupError("Encerre a gravação antes de fazer o backup.")
        audio = audio_file or LEGACY_AUDIO_FILE
        if audio not in expected or audio.startswith(SCREEN_FILE_PREFIX):
            raise BackupError("Arquivo de áudio ausente ou incompatível.")
        expected[audio][mid] = duration or 0
        if screen:
            if screen not in expected or not screen.startswith(SCREEN_FILE_PREFIX):
                raise BackupError("Arquivo de tela ausente ou incompatível.")
            expected[screen][mid] = duration or 0
        if duration:
            recorded.append(mid)
    sample = set(recorded[:1] + recorded[-1:])
    for mid in sample:
        db.execute("SELECT COALESCE(text_edited, text_llm) FROM summaries WHERE meeting_id=? AND kind=? AND status=?",
                   (mid, SummaryKind.MINUTES, SummaryStatus.CURRENT)).fetchall()
    return len(rows), expected, sample


def verify(directory: Path, files: list[str], check: Callable[[], None], report: Callable[[str], None]) -> int:
    for name in files:
        check()
        with closing(sqlite3.connect((directory / name).as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
            db.set_progress_handler(lambda: _interrupt(check), 10000)
            try:
                if db.execute("PRAGMA quick_check").fetchall() != [("ok",)] or db.execute("PRAGMA foreign_key_check").fetchone():
                    raise BackupError("A cópia falhou na verificação de integridade.")
                if name == MAIN_FILE:
                    count, expected, sample = _main(db, files)
                elif name.startswith(SCREEN_FILE_PREFIX):
                    _screen(db, expected[name], sample, check)
                else:
                    _audio(db, expected[name], sample, check)
            except sqlite3.OperationalError:
                check()
                raise
        report(name)
    return count


def _interrupt(check: Callable[[], None]) -> int:
    from .maintenance import _BackupCancelledError

    try:
        check()
    except _BackupCancelledError:
        return 1
    return 0
