"""F6.2 (Lote 6.2C): bloco `identity` do `--check` (medição do G3), somente leitura (`Store.open_readonly`).

Contabiliza os clusters vigentes (`merged_into IS NULL`, excluindo o canal L do usuário `L/L`), por `status` e por
`decision_source`, tratando o legado `status = 'auto' AND decision_source IS NULL` como `"auto"` e `confirmado` legado sem
origem como `"sem_origem"`. Calcula taxas derivadas (`auto_rate`, `llm_accept_rate`, `pyannote_accept_rate`) sem ler nem
expor nomes de pessoas, falas ou títulos (`D-053`).
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from ..model import PIPELINE_JOB_KINDS, ClusterStatus, DecisionSource, JobStatus
from ..store.jobs import ACTIVE
from .runner import USER_CLUSTER

if TYPE_CHECKING:
    from ..store import Store

CLUSTERS_SCHEMA = 4
DECISION_SCHEMA = 6
MISSING_SOURCE = "sem_origem"

_COLS_V6 = (
    "c.meeting_id, c.status, c.decision_source, c.similarity, c.llm_person_id, "
    "CASE WHEN TRIM(COALESCE(c.llm_name, '')) != '' THEN 1 ELSE 0 END AS has_llm_name"
)
_COLS_V4 = (
    "c.meeting_id, c.status, NULL AS decision_source, c.similarity, "
    "NULL AS llm_person_id, 0 AS has_llm_name"
)

_OVERALL_SQL = (
    "WITH done_jobs AS ("
    "  SELECT meeting_id, MAX(id) AS job_id FROM processing_jobs"
    "  WHERE status = ? AND kind IN (?, ?) GROUP BY meeting_id"
    "), active_jobs AS ("
    "  SELECT meeting_id, MIN(id) AS job_id FROM processing_jobs"
    "  WHERE status IN (?, ?, ?) AND kind IN (?, ?) GROUP BY meeting_id"
    "), latest_cluster_jobs AS ("
    "  SELECT meeting_id, MAX(job_id) AS job_id FROM clusters GROUP BY meeting_id"
    "), current_jobs AS ("
    "  SELECT lc.meeting_id, COALESCE(dj.job_id, aj.job_id, lc.job_id) AS job_id"
    "  FROM latest_cluster_jobs lc"
    "  LEFT JOIN done_jobs dj ON dj.meeting_id = lc.meeting_id"
    "  LEFT JOIN active_jobs aj ON aj.meeting_id = lc.meeting_id"
    ") "
    "SELECT {cols} FROM clusters c "
    "JOIN current_jobs cj ON cj.meeting_id = c.meeting_id AND cj.job_id = c.job_id "
    "WHERE c.merged_into IS NULL AND NOT (c.channel = 'L' AND c.cluster = ?)"
)


def _rate(part: int, whole: int) -> float | None:
    return round(part / whole, 4) if whole else None


def _cols_for(schema_version: int) -> str:
    return _COLS_V6 if schema_version >= DECISION_SCHEMA else _COLS_V4


def _meeting_rows(store: Store, meeting_id: int) -> list[dict[str, Any]]:
    ver = store.schema_version()
    if ver < CLUSTERS_SCHEMA:
        return []
    cols = _cols_for(ver)
    job_id = store.segments.current_job_id(meeting_id)
    if job_id is not None:
        rows = store._q(
            f"SELECT {cols} FROM clusters c WHERE c.meeting_id = ? AND c.job_id = ? "  # noqa: S608
            "AND c.merged_into IS NULL AND NOT (c.channel = 'L' AND c.cluster = ?)",
            (meeting_id, job_id, USER_CLUSTER),
        )
    else:
        rows = store._q(
            f"SELECT {cols} FROM clusters c WHERE c.meeting_id = ? "  # noqa: S608
            "AND c.merged_into IS NULL AND NOT (c.channel = 'L' AND c.cluster = ?)",
            (meeting_id, USER_CLUSTER),
        )
    return [dict(r) for r in rows]


def _overall_rows(store: Store) -> list[dict[str, Any]]:
    ver = store.schema_version()
    if ver < CLUSTERS_SCHEMA:
        return []
    sql = _OVERALL_SQL.format(cols=_cols_for(ver))
    params = (str(JobStatus.DONE), *PIPELINE_JOB_KINDS, *ACTIVE, *PIPELINE_JOB_KINDS, USER_CLUSTER)
    return [dict(r) for r in store._q(sql, params)]


def _summarize(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    by_status: dict[str, int] = {str(s): 0 for s in ClusterStatus}
    by_source: dict[str, int] = {str(d): 0 for d in DecisionSource}
    llm_reviewed = llm_accepted = pyannote_reviewed = pyannote_accepted = 0
    for r in rows:
        st = str(r["status"])
        by_status[st] = by_status.get(st, 0) + 1
        raw_src = r.get("decision_source")
        src = str(raw_src) if raw_src else None
        if st == ClusterStatus.AUTO:
            key = src or str(DecisionSource.AUTO)
            by_source[key] = by_source.get(key, 0) + 1
        elif st == ClusterStatus.CONFIRMED:
            key = src or MISSING_SOURCE
            by_source[key] = by_source.get(key, 0) + 1
            if r.get("llm_person_id") is not None or bool(r.get("has_llm_name")) or src == DecisionSource.USER_LLM:
                llm_reviewed += 1
                if src == DecisionSource.USER_LLM:
                    llm_accepted += 1
            if r.get("similarity") is not None or src == DecisionSource.USER_PYANNOTE:
                pyannote_reviewed += 1
                if src == DecisionSource.USER_PYANNOTE:
                    pyannote_accepted += 1
    total = len(rows)
    decided = by_status[str(ClusterStatus.AUTO)] + by_status[str(ClusterStatus.CONFIRMED)]
    pending = by_status[str(ClusterStatus.AMBIGUOUS)] + by_status[str(ClusterStatus.UNNAMED)]
    return {
        "total": total,
        "decided": decided,
        "pending": pending,
        "by_status": by_status,
        "by_decision_source": by_source,
        "auto_rate": _rate(by_status[str(ClusterStatus.AUTO)], total),
        "llm_accept_rate": _rate(llm_accepted, llm_reviewed),
        "pyannote_accept_rate": _rate(pyannote_accepted, pyannote_reviewed),
    }


def meeting_identity(store: Store, meeting_id: int) -> dict[str, Any] | None:
    """Bloco `identity` de uma reunião no `--check`; None se a reunião não tiver clusters vigentes."""
    rows = _meeting_rows(store, meeting_id)
    return _summarize(rows) if rows else None


def overall_identity(store: Store) -> dict[str, Any]:
    """Resumo agregado de identidade (`decision_source`, G3) em todo o banco, somente leitura."""
    rows = _overall_rows(store)
    meetings = len({int(r["meeting_id"]) for r in rows})
    return {"meetings_with_clusters": meetings, **_summarize(rows)}


__all__ = ["CLUSTERS_SCHEMA", "DECISION_SCHEMA", "MISSING_SOURCE", "meeting_identity", "overall_identity"]
