"""Re-identificação retroativa de vozes pendentes em reuniões antigas (F6.12, U-222, CP3, CP11).

Opera exclusivamente sobre os embeddings já gravados no SQLite (`numpy`, CPU pura, zero pyannote). Nunca altera
`status`, `decision_source` nem `llm_*` na atualização de sugestões; confirmações só ocorrem por seleção humana.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import batched
from typing import Any

import numpy as np

from ..log import get_logger
from ..model import ClusterStatus, DecisionSource
from ..store import Store
from ..store.meetings import effective_title
from ..store.profiles import THRESHOLD_VARIANT, normalize, threshold_for
from ..store.segments import ClusterRow
from . import review
from .profiles import ProfileRef, load_profile_refs, person_scores, voice_settings
from .review_suggest import FLOOR, PENDING

log = get_logger("pipeline.voice_reid")


@dataclass(frozen=True, slots=True)
class RetroactiveMatch:
    cluster_id: int
    meeting_id: int
    meeting_title: str
    started_at: str | None
    channel: str
    label: str
    speech_ms: int
    status: str
    current_person_id: int | None
    suggested_person_id: int
    suggested_person_name: str
    similarity: float
    margin: float
    threshold: float
    above_threshold: bool
    t_start_ms: int | None
    t_end_ms: int | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "cluster_id": self.cluster_id,
            "meeting_id": self.meeting_id,
            "meeting_title": self.meeting_title,
            "started_at": self.started_at,
            "channel": self.channel,
            "label": self.label,
            "speech_ms": self.speech_ms,
            "status": self.status,
            "current_person_id": self.current_person_id,
            "suggested_person_id": self.suggested_person_id,
            "suggested_person_name": self.suggested_person_name,
            "similarity": round(self.similarity, 4),
            "margin": round(self.margin, 4),
            "threshold": round(self.threshold, 4),
            "above_threshold": self.above_threshold,
            "t_start_ms": self.t_start_ms,
            "t_end_ms": self.t_end_ms,
        }


def _meeting_meta(store: Store, meeting_ids: set[int]) -> dict[int, tuple[str, str | None]]:
    if not meeting_ids:
        return {}
    out: dict[int, tuple[str, str | None]] = {}
    for chunk in batched(sorted(meeting_ids), 500):
        marks = ",".join("?" * len(chunk))
        for r in store._q(f"SELECT id, title, title_llm, started_at FROM meetings WHERE id IN ({marks})", tuple(chunk)):  # noqa: S608
            out[int(r["id"])] = (effective_title(dict(r)) or f"Reunião #{r['id']}", r["started_at"])
    return out


def _batch_clip_ranges(store: Store, cluster_ids: Sequence[int]) -> dict[int, tuple[int, int]]:
    """Lê o segmento mais longo (até 5 s) por cluster em lote sem carregar `words_json` (F6.12)."""
    if not cluster_ids:
        return {}
    best: dict[int, tuple[int, int, int]] = {}
    for chunk in batched(sorted(set(cluster_ids)), 500):
        marks = ",".join("?" * len(chunk))
        rows = store._q(
            f"SELECT cluster_id, t_start_ms, t_end_ms FROM segments WHERE cluster_id IN ({marks})",  # noqa: S608
            tuple(chunk),
        )
        for r in rows:
            cid = int(r["cluster_id"])
            t0, t1 = int(r["t_start_ms"]), int(r["t_end_ms"])
            dur = max(0, t1 - t0)
            prev = best.get(cid)
            if prev is None or dur > prev[0]:
                best[cid] = (dur, t0, min(t1, t0 + 5000))
    return {cid: (t0, t1) for cid, (_, t0, t1) in best.items()}


def _best_for_row(scores_row: np.ndarray, win_row: np.ndarray, profs: Sequence[ProfileRef],
                  global_th: float) -> tuple[ProfileRef, float, float, float]:
    best_i = int(np.argmax(scores_row))
    best_s = float(scores_row[best_i])
    second_s = float(np.partition(scores_row, -2)[-2]) if len(scores_row) > 1 else 0.0
    p = profs[best_i]
    win_idx = int(win_row[best_i])
    ref_size = int(p.sizes[win_idx]) if win_idx < len(p.sizes) else 1
    th = threshold_for(THRESHOLD_VARIANT, p.threshold, ref_size, global_th)
    return p, best_s, best_s - second_s, th


def _score_model_group(items: list[tuple[ClusterRow, np.ndarray]], refs: Sequence[ProfileRef],
                       meta: dict[int, tuple[str, str | None]], clips: dict[int, tuple[int, int]],
                       global_th: float, person_id: int | None, min_sim: float) -> list[RetroactiveMatch]:
    by_dim: dict[int, list[tuple[ClusterRow, np.ndarray]]] = defaultdict(list)
    for c, v in items:
        by_dim[int(v.size)].append((c, v))
    out: list[RetroactiveMatch] = []
    for dim, group in by_dim.items():
        profs = [p for p in refs if p.refs.shape[1] == dim]
        if not profs:
            continue
        mat = np.stack([v for _, v in group])
        scores, win_ref = person_scores(mat, profs)
        for idx, (c, _) in enumerate(group):
            best, sim, margin, th = _best_for_row(scores[idx], win_ref[idx], profs, global_th)
            if sim < min_sim or (person_id is not None and best.person_id != person_id):
                continue
            cid, mid = int(c["id"]), int(c["meeting_id"])
            title, started = meta.get(mid, (f"Reunião #{mid}", None))
            clip = clips.get(cid)
            raw_cur = c.get("person_id")
            out.append(RetroactiveMatch(
                cluster_id=cid, meeting_id=mid, meeting_title=title, started_at=started,
                channel=str(c["channel"]), label=str(c["cluster"]), speech_ms=int(c.get("speech_ms") or 0),
                status=str(c["status"]), current_person_id=int(raw_cur) if raw_cur is not None else None,
                suggested_person_id=best.person_id, suggested_person_name=best.name or f"Pessoa #{best.person_id}",
                similarity=sim, margin=margin, threshold=th, above_threshold=sim >= th,
                t_start_ms=clip[0] if clip is not None else None,
                t_end_ms=clip[1] if clip is not None else None,
            ))
    return out


def scan_retroactive_matches(store: Store, *, person_id: int | None = None, min_similarity: float = FLOOR,
                             include_clips: bool = True) -> tuple[list[RetroactiveMatch], int]:
    """Prévia pura de correspondências retroativas em vozes pendentes de todas as reuniões."""
    valid: list[tuple[ClusterRow, np.ndarray]] = []
    for c in store.segments.list_unknown_clusters():
        v = c.get("centroid")
        if c.get("model") and v is not None and v.size and np.all(np.isfinite(v)) and np.any(v):
            valid.append((c, normalize(v)))
    if not valid:
        return [], 0
    ref_cos, max_refs = voice_settings(store)
    global_th = store.get_float("pipeline.threshold") or 0.60
    meta = _meeting_meta(store, {int(c["meeting_id"]) for c, _ in valid})
    clips = _batch_clip_ranges(store, [int(c["id"]) for c, _ in valid]) if include_clips else {}
    by_model: dict[str, list[tuple[ClusterRow, np.ndarray]]] = defaultdict(list)
    for c, v in valid:
        by_model[str(c["model"])].append((c, v))
    matches: list[RetroactiveMatch] = []
    for model, items in sorted(by_model.items()):
        refs = load_profile_refs(store, model, ref_cos=ref_cos, max_refs=max_refs, include_names=True)
        if refs:
            matches.extend(_score_model_group(items, refs, meta, clips, global_th, person_id, min_similarity))
    matches.sort(key=lambda m: (not m.above_threshold, -m.similarity, -m.speech_ms, m.cluster_id))
    return matches, len(valid)


def refresh_pending_suggestions(store: Store, *, person_id: int | None = None) -> dict[str, int]:
    """Atualiza somente `person_id`, `similarity` e `margin` de clusters pendentes sob guarda atômica (CP11, CP3)."""
    matches, scanned = scan_retroactive_matches(store, person_id=person_id, min_similarity=FLOOR, include_clips=False)
    updated = 0
    touched: set[int] = set()
    if matches:
        with store.transaction():
            for m in matches:
                n = store.core.execute(
                    "UPDATE clusters SET person_id = ?, similarity = ?, margin = ? "
                    "WHERE id = ? AND status IN (?, ?) AND merged_into IS NULL "
                    "AND (person_id IS NOT ? OR ROUND(COALESCE(similarity, -9), 6) != ? "
                    "OR ROUND(COALESCE(margin, -9), 6) != ?)",
                    (m.suggested_person_id, m.similarity, m.margin, m.cluster_id, *PENDING,
                     m.suggested_person_id, round(m.similarity, 6), round(m.margin, 6)),
                )
                if n > 0:
                    updated += n
                    touched.add(m.meeting_id)
    log.info("re-id retroativa: %d varrido(s), %d sugestão(ões) atualizada(s) em %d reunião(ões)",
             scanned, updated, len(touched))
    return {"scanned": scanned, "updated": updated, "meetings_touched": len(touched)}


def _assign_without_learning(store: Store, cid: int, person_id: int, role: str | None, author: str) -> int | None:
    with store.transaction():
        fresh = store.segments.get_cluster(cid)
        if fresh is None or str(fresh["status"]) not in PENDING or fresh.get("merged_into") is not None:
            return None
        mid = int(fresh["meeting_id"])
        n = store.core.execute(
            "UPDATE clusters SET status = ?, person_id = ?, decision_source = ? "
            "WHERE id = ? AND status IN (?, ?) AND merged_into IS NULL",
            (str(ClusterStatus.CONFIRMED), person_id, str(DecisionSource.USER), cid, *PENDING),
        )
        if n == 0:
            return None
        store.segments.set_segments_person(mid, cid, person_id, role)
        store.add_revision("cluster", cid, "person_id", fresh.get("person_id"), person_id, author)
        return mid


def _confirm_with_learning(store: Store, cid: int, person_id: int, author: str) -> int | None:
    fresh = store.segments.get_cluster(cid)
    if fresh is None or str(fresh["status"]) not in PENDING or fresh.get("merged_into") is not None:
        return None
    review.confirm(store, cid, person_id, author=author)
    return int(fresh["meeting_id"])


def apply_retroactive_confirmations(store: Store, items: Sequence[tuple[int, int]], *,
                                    learn: bool = False, author: str = "usuario") -> dict[str, Any]:
    """Confirma explicitamente os pares `(cluster_id, person_id)` pendentes escolhidos pelo usuário (CP3, CP11)."""
    valid_cids = {int(c["id"]) for c in store.segments.list_unknown_clusters()}
    confirmed, skipped = 0, 0
    affected: set[int] = set()
    touched_people: set[int] = set()
    seen: set[int] = set()
    for raw_cid, raw_pid in items:
        cid, pid = int(raw_cid), int(raw_pid)
        person = store.people.get_person(pid) if cid not in seen and cid in valid_cids else None
        if person is None:
            skipped += 1
            continue
        seen.add(cid)
        role = str(person.get("role") or "") or None
        mid = _confirm_with_learning(store, cid, pid, author) if learn else _assign_without_learning(store, cid, pid, role, author)
        if mid is None:
            skipped += 1
            continue
        affected.add(mid)
        touched_people.add(pid)
        confirmed += 1
    log.info("confirmação retroativa: %d confirmada(s), %d ignorada(s), %d reunião(ões), aprender=%s",
             confirmed, skipped, len(affected), "sim" if learn else "não")
    return {"confirmed": confirmed, "skipped": skipped, "affected_meetings": sorted(affected), "person_ids": sorted(touched_people)}


__all__ = ["RetroactiveMatch", "apply_retroactive_confirmations", "refresh_pending_suggestions", "scan_retroactive_matches"]
