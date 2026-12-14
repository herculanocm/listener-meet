"""Os fragmentos SQL e os auxiliares puros da fila (`store/jobs.py`, que passava de 400 linhas na F5.18): os campos de
`params_json` lidos pelo SQL, as datas relativas ao `_now()`, a cláusula da classe do job e a seleção atômica do claim."""
from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Any

from ..model import JobKind, JobStatus

# campos de `params_json` lidos pelo SQL (só JSON válido; o resto vale nulo): o "não antes de" e o motivo do `index`
NOT_BEFORE_SQL = "julianday(CASE WHEN json_valid(params_json) THEN json_extract(params_json, '$.not_before') END)"
SWEEP_LAST_SQL = "COALESCE((CASE WHEN json_valid(params_json) THEN json_extract(params_json, '$.reason') END) = 'sweep', 0)"


def iso_before(now: str, seconds: float) -> str:
    return (datetime.fromisoformat(now) - timedelta(seconds=seconds)).isoformat(timespec="milliseconds")


def iso_after(now: str, seconds: float) -> str:
    return (datetime.fromisoformat(now) + timedelta(seconds=seconds)).isoformat(timespec="milliseconds")


def parse_params(raw: str | None) -> dict[str, Any]:
    try:
        data = json.loads(raw or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def kinds_clause(kinds: Iterable[JobKind | str] | None, negate: bool = False, *, alias: str = "") -> tuple[str, tuple[str, ...]]:
    """Cláusula `AND [alias]kind IN (...)` (ou `NOT IN`, com `negate`) e seus parâmetros; vazia quando a classe não é filtrada."""
    values = tuple(str(k) for k in kinds) if kinds is not None else ()
    if not values:
        return "", ()
    return f" AND {alias}kind {'NOT IN' if negate else 'IN'} ({','.join('?' * len(values))})", values


def reclaim_stale_jobs(c: sqlite3.Connection, *, now: str, limit: str, max_attempts: int, held: tuple[str, str], log: Any) -> None:
    """Devolve à fila jobs `rodando`/`pausado` com heartbeat vencido e encerra como `erro` os que esgotaram tentativas."""
    for r in c.execute("SELECT id, kind, worker_pid, heartbeat_at, attempts FROM processing_jobs WHERE status IN (?, ?) "
                       "AND (heartbeat_at IS NULL OR julianday(heartbeat_at) < julianday(?))", (*held, limit)).fetchall():
        log.warning("job %s (%s) devolvido à fila: o worker %s parou sem concluir (último heartbeat %s; tentativa %d de %d)",
                    r["id"], r["kind"], r["worker_pid"], r["heartbeat_at"], int(r["attempts"]) + 1, int(max_attempts))
    c.execute("UPDATE processing_jobs SET status = ?, attempts = attempts + 1, worker_pid = NULL, "
              "error = COALESCE(error, 'worker parou sem concluir') "
              "WHERE status IN (?, ?) AND (heartbeat_at IS NULL OR julianday(heartbeat_at) < julianday(?))",
              (JobStatus.PENDING, *held, limit))
    for r in c.execute("SELECT id, kind, attempts FROM processing_jobs WHERE status = ? AND attempts >= ?",
                       (JobStatus.PENDING, int(max_attempts))).fetchall():
        log.error("job %s (%s): tentativas esgotadas (%d); fica com erro", r["id"], r["kind"], r["attempts"])
    c.execute("UPDATE processing_jobs SET status = ?, finished_at = ?, error = COALESCE(error, '') || ' (tentativas esgotadas)' "
              "WHERE status = ? AND attempts >= ?", (JobStatus.ERROR, now, JobStatus.PENDING, int(max_attempts)))


def select_claimable_id(c: sqlite3.Connection, *, now: str, limit: str, max_attempts: int, kinds: Iterable[JobKind | str] | None,
                        held: tuple[str, str], max_running: int, distinct_meeting: bool) -> int | None:
    """F6.19: id do primeiro job pendente elegível na transação do claim, respeitando `max_running`, `distinct_meeting` e a
    faixa rápida de `embed_range` na fila pesada."""
    h_clause, h_params = kinds_clause(kinds, alias="h.")
    held_n = int(c.execute(
        f"SELECT COUNT(*) FROM processing_jobs h WHERE h.status IN (?, ?) AND h.heartbeat_at IS NOT NULL "  # noqa: S608
        f"AND julianday(h.heartbeat_at) >= julianday(?){h_clause}",
        (*held, limit, *h_params),
    ).fetchone()[0])
    if held_n >= max(1, int(max_running)):
        return None
    c_clause, c_params = kinds_clause(kinds, alias="c.")
    not_before = NOT_BEFORE_SQL.replace("params_json", "c.params_json")
    sweep_last = SWEEP_LAST_SQL.replace("params_json", "c.params_json")
    distinct_sql = ""
    distinct_params: tuple[Any, ...] = ()
    if distinct_meeting:
        distinct_sql = (
            " AND NOT EXISTS (SELECT 1 FROM processing_jobs h WHERE h.status IN (?, ?) AND h.heartbeat_at IS NOT NULL "  # noqa: S608
            f"AND julianday(h.heartbeat_at) >= julianday(?) AND h.meeting_id = c.meeting_id{h_clause})"
        )
        distinct_params = (*held, limit, *h_params)
    row = c.execute(
        f"SELECT c.id FROM processing_jobs c WHERE c.status = ? AND c.attempts < ?{c_clause} "  # noqa: S608
        f"AND NOT COALESCE({not_before} > julianday(?), 0){distinct_sql} "
        f"ORDER BY (c.kind != ?), (c.kind = ?), {sweep_last}, c.id LIMIT 1",
        (JobStatus.PENDING, int(max_attempts), *c_params, now, *distinct_params, JobKind.EMBED_RANGE, JobKind.INDEX),
    ).fetchone()
    return int(row[0]) if row is not None else None


__all__ = [
    "NOT_BEFORE_SQL", "SWEEP_LAST_SQL", "iso_after", "iso_before", "kinds_clause", "parse_params",
    "reclaim_stale_jobs", "select_claimable_id",
]
