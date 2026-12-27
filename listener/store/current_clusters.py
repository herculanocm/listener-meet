"""População comum ao relatório de identidade e ao painel local, sem carregar o runner."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..model import PIPELINE_JOB_KINDS, JobStatus
from .jobs import ACTIVE

if TYPE_CHECKING:
    from .db import Store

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


def current_clusters(store: Store, cols: str, user_cluster: str) -> list[dict[str, Any]]:
    """Somente projeções constantes dos relatórios internos."""
    sql = _OVERALL_SQL.format(cols=cols)
    params = (str(JobStatus.DONE), *PIPELINE_JOB_KINDS, *ACTIVE, *PIPELINE_JOB_KINDS, user_cluster)
    return [dict(r) for r in store._q(sql, params)]
