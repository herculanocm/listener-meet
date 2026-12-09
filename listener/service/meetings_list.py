"""Listagem em lote de reuniões do serviço local (extraído de `meetings_api.py`, F6.3 <= 20 SQL, F6.11 `series_id`)."""
from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from itertools import batched
from typing import Any, cast

from ..config.language import PT, default_language, output_code
from ..log import get_logger
from ..model import PIPELINE_JOB_KINDS, ClusterStatus, JobStatus, MeetingStatus, SummaryKind, SummaryStatus
from ..store import space
from ..store.jobs import ACTIVE
from ..store.meetings import effective_title
from ..store.segments import ClusterRow, resolve_person, role_of
from .runtime import ServiceRuntime

log = get_logger("service.meetings_list")

PERIOD_DAYS = {"7d": 7, "30d": 30, "90d": 90}
# Rótulo do cluster do canal L do usuário: o mesmo `pipeline.runner.USER_CLUSTER`, copiado para o serviço não importar
# o runner (que traz o scipy) ao subir; `test_user_cluster_label_matches_runner` prende os dois (0.22.1)
_USER_CLUSTER = "L"
_PENDING_STATUSES = frozenset({str(ClusterStatus.AMBIGUOUS), str(ClusterStatus.UNNAMED)})
_PROCESSED_STATUSES = frozenset({str(MeetingStatus.PROCESSED), str(MeetingStatus.REVIEWED)})


def period_dates(period: str | None) -> tuple[str | None, str | None]:
    if not period or period == "all":
        return None, None
    days = PERIOD_DAYS.get(period)
    if days is None:
        return None, None
    today = datetime.now().astimezone().date()
    return (today - timedelta(days=days)).isoformat(), today.isoformat()


def _query_in(rt: ServiceRuntime, sql_tpl: str, ids: list[int], prefix: tuple[Any, ...] = ()) -> list[Any]:
    rows: list[Any] = []
    for part in batched(ids, 500):
        marks = ",".join("?" * len(part))
        rows.extend(rt.store._q(sql_tpl.format(marks=marks), (*prefix, *part)))
    return rows


def _filter_overview(rt: ServiceRuntime, params: dict[str, str]) -> list[tuple[dict[str, Any], str]]:
    date_from, date_to = period_dates(params.get("period"))
    person_id = int(params["person_id"]) if params.get("person_id", "").isdigit() else None
    series_id = int(params["series_id"]) if params.get("series_id", "").isdigit() else None
    status_filter = params.get("status", "").strip()
    query = params.get("q", "").strip().lower()
    allowed_ids = set(rt.store.people.meetings_of(person_id)) if person_id is not None else None
    selected: list[tuple[dict[str, Any], str]] = []
    for row in rt.store.meetings.overview(date_from, date_to, series_id=series_id):
        mid = int(row["id"])
        if allowed_ids is not None and mid not in allowed_ids:
            continue
        if status_filter and str(row.get("status") or "") != status_filter:
            continue
        title = effective_title(row) or f"Reunião {mid}"
        if query and query not in title.lower():
            continue
        selected.append((row, title))
    return selected


def _batch_current_jobs(rt: ServiceRuntime, rows: list[dict[str, Any]]) -> dict[int, int | None]:
    done_s = str(JobStatus.DONE)
    done_max: dict[int, int] = {}
    active_min: dict[int, int] = {}
    j_sql = "SELECT meeting_id, status, id FROM processing_jobs WHERE kind IN (?, ?) AND status IN (?, ?, ?, ?) AND meeting_id IN ({marks})"
    for j in _query_in(rt, j_sql, [int(r["id"]) for r in rows], (*PIPELINE_JOB_KINDS, done_s, *ACTIVE)):
        jm, jid = int(j["meeting_id"]), int(j["id"])
        if str(j["status"]) == done_s:
            if jm not in done_max or jid > done_max[jm]:
                done_max[jm] = jid
        elif jm not in active_min or jid < active_min[jm]:
            active_min[jm] = jid
    out: dict[int, int | None] = {
        int(r["id"]): (done_max[int(r["id"])] if int(r["id"]) in done_max
                       else active_min[int(r["id"])] if int(r["id"]) in active_min
                       else (int(r["job_id"]) if r.get("job_id") is not None else None))
        for r in rows
    }
    missing = [mid for mid, jid in out.items() if jid is None]
    if missing:
        for sr in _query_in(rt, "SELECT meeting_id, MAX(job_id) AS jid FROM segments WHERE meeting_id IN ({marks}) GROUP BY meeting_id",
                            missing):
            if sr["jid"] is not None:
                out[int(sr["meeting_id"])] = int(sr["jid"])
    return out


def _batch_clusters(rt: ServiceRuntime, jobs_by_mid: dict[int, int | None]) -> tuple[dict[int, dict[int, ClusterRow]], dict[int, int]]:
    c_sql = ("SELECT id, meeting_id, job_id, channel, cluster, person_id, status, merged_into "
             "FROM clusters WHERE meeting_id IN ({marks}) ORDER BY meeting_id, id")
    clusters_by_mid: dict[int, dict[int, ClusterRow]] = {}
    pending_by_mid: dict[int, int] = {}
    for r in _query_in(rt, c_sql, list(jobs_by_mid)):
        mid = int(r["meeting_id"])
        jid = jobs_by_mid[mid]
        if jid is not None and int(r["job_id"]) != jid:
            continue
        clusters_by_mid.setdefault(mid, {})[int(r["id"])] = cast(ClusterRow, dict(r))
        if (not (r["channel"] == "L" and r["cluster"] == _USER_CLUSTER)
                and str(r["status"]) in _PENDING_STATUSES and r["merged_into"] is None):
            pending_by_mid[mid] = pending_by_mid.get(mid, 0) + 1
    return clusters_by_mid, pending_by_mid


def _batch_participants(rt: ServiceRuntime, jobs_by_mid: dict[int, int | None],
                        clusters_by_mid: dict[int, dict[int, ClusterRow]]) -> dict[int, list[str]]:
    people = {int(p["id"]): dict(p) for p in rt.store.people.list_people()}
    s_sql = (
        "WITH spk AS (SELECT DISTINCT meeting_id, job_id, person_id, cluster_id, role_at_time FROM segments "
        "WHERE meeting_id IN ({marks}) AND (person_id IS NOT NULL OR cluster_id IS NOT NULL)) "
        "SELECT spk.meeting_id, spk.job_id, spk.person_id, spk.cluster_id, spk.role_at_time, "
        "(SELECT s.t_start_ms FROM segments s WHERE s.meeting_id = spk.meeting_id AND s.job_id IS spk.job_id "
        "AND s.person_id IS spk.person_id AND s.cluster_id IS spk.cluster_id AND s.role_at_time IS spk.role_at_time "
        "ORDER BY s.t_start_ms LIMIT 1) AS first FROM spk"
    )
    seg_rows = sorted(_query_in(rt, s_sql, list(jobs_by_mid)), key=lambda r: (int(r["meeting_id"]), int(r["first"] or 0)))
    seen: dict[int, dict[str, None]] = {}
    for s in seg_rows:
        mid = int(s["meeting_id"])
        jid = jobs_by_mid[mid]
        if jid is not None and s["job_id"] != jid:
            continue
        pid, cid = s["person_id"], s["cluster_id"]
        clusters = clusters_by_mid.get(mid, {})
        if pid is None and cid is not None and int(cid) in clusters:
            pid = resolve_person(clusters[int(cid)], clusters)
        person = people.get(int(pid)) if pid is not None else None
        if person is not None:
            role = role_of({"role_at_time": s["role_at_time"]}, person)
            name = str(person["name"])
            seen.setdefault(mid, {}).setdefault(f"{name} — {role}" if role else name, None)
    return {mid: list(names) for mid, names in seen.items()}


def _batch_has_screen(rt: ServiceRuntime, meta_by_mid: dict[int, Any]) -> set[int]:
    """Confere em lote quais reuniões têm pedaços reais de tela gravada (`screen_chunks`) agrupadas por arquivo."""
    by_file: dict[str, list[int]] = {}
    for mid, meta in meta_by_mid.items():
        if raw := meta["screen_file"]:
            by_file.setdefault(str(raw), []).append(mid)
    if not by_file:
        return set()
    has_ids: set[int] = set()
    for fname, file_mids in by_file.items():
        path = rt.store.base_dir / fname
        if not path.is_file():
            continue
        try:
            with closing(space.open_audio(path, readonly=True)) as conn:
                for part in batched(file_mids, 500):
                    marks = ",".join("?" * len(part))
                    rows = conn.execute(
                        f"SELECT DISTINCT meeting_id FROM screen_chunks WHERE meeting_id IN ({marks})",  # noqa: S608
                        part,
                    ).fetchall()
                    has_ids.update(int(r[0]) for r in rows)
        except sqlite3.Error as exc:
            log.warning("serviço: falha ao conferir pedaços de tela (%s)", type(exc).__name__)
    return has_ids


def list_meetings(rt: ServiceRuntime, params: dict[str, str]) -> dict[str, Any]:
    """F6.3 (1A.2) + F6.11: lista reuniões em lote sem N+1 (<= 20 instruções SQL para 200 reuniões)."""
    selected = _filter_overview(rt, params)
    if not selected:
        return {"meetings": [], "total": 0}
    rows = [row for row, _ in selected]
    mids = [int(r["id"]) for r in rows]
    default_lang = default_language(rt.store)
    meta_sql = "SELECT id, platform, language, screen_file FROM meetings WHERE id IN ({marks})"
    meta_by_mid = {int(r["id"]): r for r in _query_in(rt, meta_sql, mids)}
    has_screen_ids = _batch_has_screen(rt, meta_by_mid)
    jobs_by_mid = _batch_current_jobs(rt, rows)
    clusters_by_mid, pending_by_mid = _batch_clusters(rt, jobs_by_mid)
    participants_by_mid = _batch_participants(rt, jobs_by_mid, clusters_by_mid)
    pre_sql = ("SELECT meeting_id, text_edited, text_llm FROM summaries "
               "WHERE kind = ? AND status = ? AND meeting_id IN ({marks}) ORDER BY meeting_id, id")
    pre_by_mid = {int(r["meeting_id"]): str(r["text_edited"] or r["text_llm"] or "")
                  for r in _query_in(rt, pre_sql, mids, (str(SummaryKind.PRE_SUMMARY), str(SummaryStatus.CURRENT)))}
    items: list[dict[str, Any]] = []
    for row, title in selected:
        mid = int(row["id"])
        meta = meta_by_mid.get(mid)
        code = meta["language"] if meta else None
        lang = output_code(str(code)) if code else (PT if str(row.get("status")) in _PROCESSED_STATUSES else default_lang)
        items.append({
            "id": mid, "title": title, "title_user": row.get("title"), "title_llm": row.get("title_llm"),
            "started_at": row.get("started_at"), "duration_ms": row.get("duration_ms"), "status": row.get("status"),
            "platform": meta["platform"] if meta else None, "language": lang, "cost_usd": float(row.get("cost_usd") or 0.0),
            "pending_voices": pending_by_mid.get(mid, 0), "participants": participants_by_mid.get(mid, []),
            "has_screen": mid in has_screen_ids, "pre_summary": pre_by_mid.get(mid, ""),
            "series_id": row.get("series_id"), "series_name": row.get("series_name"),
        })
    return {"meetings": items, "total": len(items)}


__all__ = ["PERIOD_DAYS", "_USER_CLUSTER", "list_meetings", "period_dates"]
