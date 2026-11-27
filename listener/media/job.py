"""O corpo da tarefa da exportação de áudio e vídeo (F5.19; A-24), sem Qt."""
from __future__ import annotations

import shutil
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..log import get_logger
from .audio import ExportCancelledError, Tick

if TYPE_CHECKING:
    from .audio import AudioPlan

log = get_logger("ui.media")

WAIT = "wait"
POLL_S = 0.25
MP3_BPS = 64_000
VIDEO_BPS = 200_000
SPACE_MARGIN = 1.25
SPACE_SLACK = 16 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class JobFailure:
    notice: str = ""
    dialog: str = ""


CANCELLED = JobFailure(notice="Exportação cancelada.")


def progress_tick(cancelled: Callable[[], bool], report: Callable[[Any], None], recording: Callable[[], bool],
                  sleep: Callable[[float], None] = time.sleep) -> Tick:
    last: list[tuple[str, int]] = [("", -1)]

    def send(item: tuple[str, int]) -> None:
        if item != last[0]:
            last[0] = item
            report(item)

    def tick(stage: str, fraction: float) -> bool:
        if cancelled():
            return True
        percent = min(100, int(fraction * 100))
        if recording():
            send((WAIT, percent))
            while recording() and not cancelled():
                sleep(POLL_S)
            if cancelled():
                return True
        send((stage, percent))
        return cancelled()

    return tick


def media_error_text(path: str | Path, error: OSError) -> str:
    if isinstance(error, PermissionError):
        return (f"Não consegui salvar o arquivo:\n{path}\n\nEle está aberto em outro programa (um player de áudio ou de vídeo) ou "
                "a pasta não aceita gravação. Feche o arquivo e tente de novo, ou salve com outro nome.")
    reason = error.strerror or "a gravação falhou"
    return f"Não consegui salvar o arquivo:\n{path}\n\n{reason}."


def estimate_bytes(video: bool, fmt: str, plan: AudioPlan) -> int:
    seconds = plan.duration_ms / 1000
    if video:
        return int(seconds * VIDEO_BPS / 8)
    if fmt in ("wav", "flac"):
        return plan.frames * 2 + 44
    return int(seconds * MP3_BPS / 8)


def space_problem(target: Path, need: int) -> str | None:
    try:
        free = shutil.disk_usage(target.parent).free
    except OSError:
        return None
    if free >= need * SPACE_MARGIN + SPACE_SLACK:
        return None
    return (f"Pouco espaço livre em {target.parent}: o arquivo deve ter cerca de {need / 1e6:.0f} MB e há {free / 1e6:.0f} MB "
            "livres. Libere espaço ou salve em outra pasta.")


def held_by_another(target: Path) -> bool:
    if not target.exists():
        return False
    try:
        with target.open("r+b"):
            return False
    except PermissionError:
        return True
    except OSError:
        return False


def run_job(kind: str, fmt: str, meeting_id: int, target: Path, make: Callable[[Tick], tuple[Path, int, int]],
            check: Callable[[], str | None], tick: Tick, seconds: float) -> Path | JobFailure:
    started = time.perf_counter()
    problem = check()
    if problem is not None:
        log.warning("reunião %s: exportação de %s sem o arquivo de áudio na pasta do banco", meeting_id, kind)
        return JobFailure(notice=problem)
    try:
        out, cues, frames = make(tick)
    except ExportCancelledError:
        log.info("reunião %s: exportação de %s cancelada em %.1f s", meeting_id, kind, time.perf_counter() - started)
        return CANCELLED
    except OSError as e:
        log.warning("reunião %s: exportar %s em %s falhou: %s", meeting_id, fmt, target.parent, type(e).__name__)
        return JobFailure(dialog=media_error_text(target, e))
    except Exception as e:
        log.error("reunião %s: gerar %s para %s falhou: %s\n%s", meeting_id, fmt, target.parent, type(e).__name__,  # noqa: TRY400
                  "".join(traceback.format_tb(e.__traceback__)))
        what = "o vídeo" if kind == "video" else "o áudio"
        return JobFailure(dialog=f"Não consegui gerar {what}:\n{target}\n\n{type(e).__name__}: {e}")
    try:
        size = out.stat().st_size
    except OSError:
        size = -1
    log.info("reunião %s: %s salvo em %s (%d bytes, %.1f s de áudio, %d legendas, %d quadros, %.1f s)", meeting_id, fmt,
             out.parent, size, seconds, cues, frames, time.perf_counter() - started)
    return out


__all__ = ["CANCELLED", "WAIT", "JobFailure", "estimate_bytes", "held_by_another", "media_error_text", "progress_tick",
           "run_job", "shutil", "space_problem"]
