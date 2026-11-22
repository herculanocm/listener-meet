"""F5.28: estado e filtros puros do polling da fila (`ui/controller.py`).

Evita leituras repetidas do SQLite a cada 2 s / 30 s quando `(PRAGMA main.data_version, escritas_locais)` não mudou nem
venceu prazo (`not_before`, cooldown de worker ou heartbeat expirado), e reusa `active_jobs` já lidos em `launch_worker`."""
from __future__ import annotations

from collections.abc import Collection, Sequence
from datetime import datetime, timedelta
from typing import Any

from ..store.jobs import HELD, STALE_S, JobRow
from ..store.jobs_sql import parse_params


def parse_iso(raw: Any) -> datetime | None:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    return dt.astimezone() if dt.tzinfo is None else dt


def _not_before(job: JobRow) -> datetime | None:
    return parse_iso(parse_params(job.get("params_json")).get("not_before"))


def due_jobs(active_jobs: Sequence[JobRow], kinds: Collection[str], now: datetime) -> list[JobRow]:
    """Mesmo critério de `JobsRepo.active(kinds=kinds, due_only=True)`, em memória sobre `active_jobs`."""
    wanted = {str(k) for k in kinds}
    out: list[JobRow] = []
    for j in active_jobs:
        if str(j.get("kind")) not in wanted:
            continue
        nb = _not_before(j)
        if nb is not None and nb > now:
            continue
        out.append(j)
    return out


def held_fresh_jobs(active_jobs: Sequence[JobRow], kinds: Collection[str], now: datetime,
                    stale_s: float = STALE_S) -> list[JobRow]:
    """Mesmo critério de `JobsRepo.held_fresh(kinds=kinds)`, em memória sobre `active_jobs`."""
    wanted = {str(k) for k in kinds}
    limit = now - timedelta(seconds=stale_s)
    out: list[JobRow] = []
    for j in active_jobs:
        if str(j.get("status")) not in HELD or str(j.get("kind")) not in wanted:
            continue
        hb = parse_iso(j.get("heartbeat_at"))
        if hb is not None and hb >= limit:
            out.append(j)
    return out


def next_due_at(active_jobs: Sequence[JobRow], now: datetime) -> datetime | None:
    """Menor `not_before` futuro dentre os jobs ativos (None se nenhum espera prazo)."""
    future = [nb for j in active_jobs if (nb := _not_before(j)) is not None and nb > now]
    return min(future) if future else None


def _next_recheck_mono(active_jobs: Sequence[JobRow], now: datetime, mono: float,
                       cooldown_until: float | None, stale_s: float = STALE_S) -> float | None:
    if not active_jobs:
        return None
    candidates: list[float] = []
    if cooldown_until is not None and cooldown_until > mono:
        candidates.append(cooldown_until)
    for j in active_jobs:
        if str(j.get("status")) not in HELD:
            continue
        hb = parse_iso(j.get("heartbeat_at"))
        if hb is not None:
            wait = (hb + timedelta(seconds=stale_s) - now).total_seconds()
            candidates.append(mono + max(0.0, wait))
    return min(candidates) if candidates else None


def queue_tip(done_count: int, active_count: int, running: JobRow | None, indexing: int) -> str:
    """Texto do tooltip da bandeja para o estado atual da fila."""
    if running is not None:
        pct = float(running["progress"] or 0) * 100
        tip = f"processando {done_count + 1}/{done_count + active_count} · {pct:.0f} %"
    elif active_count:
        tip = f"{active_count} na fila"
    else:
        tip = ""
    if indexing:
        tip = f"{tip} · índice {indexing}" if tip else f"índice {indexing}"
    return tip


class QueuePollGate:
    """Decide se `_poll_queue` pode pular o ciclo sem tocar `processing_jobs`."""

    def __init__(self) -> None:
        self.stamp: tuple[int, int] | None = None
        self.recording: bool | None = None
        self.due_at: datetime | None = None
        self.recheck_mono: float | None = None

    def should_skip(self, stamp: tuple[int, int], *, recording: bool, now: datetime, mono: float) -> bool:
        if self.stamp != stamp or self.recording != recording:
            return False
        if self.due_at is not None and now >= self.due_at:
            return False
        return not (self.recheck_mono is not None and mono >= self.recheck_mono)

    def record(self, stamp: tuple[int, int], *, recording: bool, active_jobs: Sequence[JobRow],
               now: datetime, mono: float, cooldown_until: float | None) -> None:
        self.stamp = stamp
        self.recording = recording
        self.due_at = next_due_at(active_jobs, now)
        self.recheck_mono = _next_recheck_mono(active_jobs, now, mono, cooldown_until)
