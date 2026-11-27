"""Rotas de Revisão de Falantes inline (U-188) e Pessoas & Perfis de Voz (F6, U-191, U-007)."""
from __future__ import annotations

from typing import Any

import numpy as np

from ..model import ClusterStatus
from ..pipeline import llm_requests, review
from ..pipeline.voices import voice_names
from ..store.meetings import effective_title
from ..store.profiles import from_blob, normalize
from .runtime import ServiceRuntime, pcm_to_wav_bytes

UNKNOWN_COS_MIN = 0.72


# ---------------------------------------------------------------- revisão inline
def get_meeting_review(rt: ServiceRuntime, meeting_id: int) -> dict[str, Any]:
    items = review.review_items(rt.store, meeting_id)
    names = voice_names(rt.store, meeting_id)
    pending = review.pending(items)
    serialized: list[dict[str, Any]] = []
    for it in items:
        cid = it.cluster_id
        serialized.append({
            "cluster_id": cid,
            "label": it.label,
            "display_name": names.title(cid, it.title),
            "channel": it.channel,
            "status": str(it.status),
            "pending": it.pending and it.merged_into is None,
            "speech_ms": it.speech_ms,
            "minutes_text": it.minutes_text,
            "person_id": it.person_id,
            "person_name": it.person_name,
            "similarity": round(float(it.similarity), 4) if it.similarity is not None else None,
            "margin": round(float(it.margin), 4) if it.margin is not None else None,
            "merged_into": it.merged_into,
            "has_centroid": it.has_centroid,
            "learned": it.learned,
            "llm_person_id": it.llm_person_id,
            "llm_name": it.llm_name,
            "llm_confidence": round(float(it.llm_confidence), 4) if it.llm_confidence is not None else None,
            "llm_text": it.llm_text(),
            "llm_evidence": [{"segment_id": sid, "quote": q, "t_start_ms": t_ms} for sid, q, t_ms in it.llm_evidence],
            "summary": it.summary(),
        })
    return {"meeting_id": meeting_id, "pending_count": len(pending), "items": serialized}


def get_review_sample_wav(rt: ServiceRuntime, meeting_id: int, cluster_id: int) -> bytes:
    clip = review.clip_range(rt.store, cluster_id)
    if clip is None:
        return pcm_to_wav_bytes(np.zeros(0, dtype=np.float32), 16000)
    channel, t0_ms, t1_ms = clip
    samples, sr = review.decode_clip(rt.store, meeting_id, channel, t0_ms, t1_ms)
    return pcm_to_wav_bytes(samples, sr)


def confirm_voice(rt: ServiceRuntime, meeting_id: int, body: dict[str, Any]) -> dict[str, Any]:
    cluster_id = int(body["cluster_id"])
    mode = str(body.get("mode") or "confirm")
    if mode == "llm":
        pid = review.accept_llm(rt.store, cluster_id)
    elif mode == "new":
        pid = review.new_person(rt.store, cluster_id, str(body.get("name") or ""), role=str(body.get("role") or ""))
    else:
        raw_pid = body.get("person_id")
        pid = review.confirm(rt.store, cluster_id, int(raw_pid) if raw_pid is not None else None)
    rt.enqueue_index(meeting_id, "review")
    _release_deferred(rt, meeting_id)
    return {"person_id": pid, "review": get_meeting_review(rt, meeting_id)}


def merge_voice(rt: ServiceRuntime, meeting_id: int, body: dict[str, Any]) -> dict[str, Any]:
    review.merge(rt.store, int(body["cluster_id"]), int(body["into_cluster_id"]))
    rt.enqueue_index(meeting_id, "review")
    _release_deferred(rt, meeting_id)
    return get_meeting_review(rt, meeting_id)


def ignore_voice(rt: ServiceRuntime, meeting_id: int, body: dict[str, Any]) -> dict[str, Any]:
    review.ignore(rt.store, int(body["cluster_id"]))
    rt.enqueue_index(meeting_id, "review")
    _release_deferred(rt, meeting_id)
    return get_meeting_review(rt, meeting_id)


def finish_review(rt: ServiceRuntime, meeting_id: int) -> dict[str, Any]:
    review.finish(rt.store, meeting_id)
    rt.enqueue_index(meeting_id, "review", now=True)
    _release_deferred(rt, meeting_id, force=True)
    return get_meeting_review(rt, meeting_id)


def _release_deferred(rt: ServiceRuntime, meeting_id: int, *, force: bool = False) -> None:
    job_id = llm_requests.release(rt.store, meeting_id, "revisão no workspace", force=force)
    if job_id is not None:
        rt.launch_worker(light=True)


# ---------------------------------------------------------------- pessoas & perfis de voz (F6)
def list_people(rt: ServiceRuntime) -> dict[str, Any]:
    people = rt.store.people.list_people()
    profiles = _profile_stats(rt)
    out: list[dict[str, Any]] = []
    for p in people:
        pid = int(p["id"])
        meetings = rt.store.people.meetings_of(pid)
        prof = profiles.get(pid, {"samples": 0, "threshold": None, "sample_cluster_id": None, "sample_meeting_id": None})
        out.append({
            "id": pid,
            "name": str(p.get("name") or ""),
            "email": str(p.get("email") or ""),
            "role": str(p.get("role") or ""),
            "company": str(p.get("company") or ""),
            "notes": str(p.get("notes") or ""),
            "is_me": bool(p.get("is_me")),
            "meetings_count": len(meetings),
            "samples_count": int(prof["samples"]),
            "threshold": prof["threshold"],
            "sample_cluster_id": prof["sample_cluster_id"],
            "sample_meeting_id": prof["sample_meeting_id"],
            "created_at": p.get("created_at"),
        })
    return {"people": out, "total": len(out)}


def _profile_stats(rt: ServiceRuntime) -> dict[int, dict[str, Any]]:
    stats: dict[int, dict[str, Any]] = {}
    for row in rt.store._q("SELECT person_id, SUM(n_samples) AS n, MAX(threshold) AS th FROM voice_profiles GROUP BY person_id"):
        if row["person_id"] is not None:
            stats[int(row["person_id"])] = {
                "samples": int(row["n"] or 0),
                "threshold": round(float(row["th"]), 3) if row["th"] is not None else None,
                "sample_cluster_id": None,
                "sample_meeting_id": None,
            }
    for row in rt.store._q(
        "SELECT person_id, id AS cluster_id, meeting_id FROM clusters WHERE person_id IS NOT NULL "
        "AND status IN (?, ?) ORDER BY speech_ms DESC",
        (str(ClusterStatus.CONFIRMED), str(ClusterStatus.AUTO)),
    ):
        pid = int(row["person_id"])
        entry = stats.setdefault(pid, {"samples": 0, "threshold": None, "sample_cluster_id": None, "sample_meeting_id": None})
        if entry["sample_cluster_id"] is None:
            entry["sample_cluster_id"] = int(row["cluster_id"])
            entry["sample_meeting_id"] = int(row["meeting_id"])
    return stats


def create_person(rt: ServiceRuntime, body: dict[str, Any]) -> dict[str, Any]:
    name = str(body.get("name") or "").strip()
    if not name:
        raise ValueError("informe o nome da pessoa")
    pid = rt.store.people.create_person(
        name,
        email=str(body.get("email") or "").strip(),
        role=str(body.get("role") or "").strip(),
        company=str(body.get("company") or "").strip(),
        notes=str(body.get("notes") or "").strip(),
    )
    return {"id": pid, "person": dict(rt.store.people.get_person(pid) or {})}


def update_person(rt: ServiceRuntime, person_id: int, body: dict[str, Any]) -> dict[str, Any]:
    person = rt.store.people.get_person(person_id)
    if person is None:
        raise KeyError(f"pessoa {person_id} não encontrada")
    name = str(body.get("name") or person.get("name") or "").strip()
    if not name:
        raise ValueError("o nome não pode ficar vazio")
    rt.store.people.update_person(
        person_id,
        name,
        email=str(body.get("email", person.get("email") or "")).strip(),
        role=str(body.get("role", person.get("role") or "")).strip(),
        company=str(body.get("company", person.get("company") or "")).strip(),
    )
    return {"id": person_id, "person": dict(rt.store.people.get_person(person_id) or {})}


def delete_person(rt: ServiceRuntime, person_id: int) -> dict[str, Any]:
    meetings = rt.store.people.forget(person_id)
    for mid in meetings:
        rt.enqueue_index(mid, "edit")
    return {"deleted": True, "id": person_id, "affected_meetings": len(meetings)}


def merge_people(rt: ServiceRuntime, body: dict[str, Any]) -> dict[str, Any]:
    """F6: mescla `source_id` em `target_id`, transferindo clusters, segmentos, ações e amostras de voz."""
    source_id, target_id = int(body["source_id"]), int(body["target_id"])
    if source_id == target_id:
        raise ValueError("escolha duas pessoas diferentes")
    src = rt.store.people.get_person(source_id)
    dst = rt.store.people.get_person(target_id)
    if src is None or dst is None:
        raise KeyError("pessoa não encontrada")
    if src.get("is_me"):
        raise ValueError("o seu perfil principal não pode ser mesclado em outra pessoa")
    affected = rt.store.people.meetings_of(source_id)
    with rt.store.transaction():
        rt.store._x("UPDATE segments SET person_id = ?, role_at_time = COALESCE(role_at_time, ?) WHERE person_id = ?",
                    (target_id, dst.get("role") or None, source_id))
        rt.store._x("UPDATE clusters SET person_id = ? WHERE person_id = ?", (target_id, source_id))
        rt.store._x("UPDATE clusters SET llm_person_id = ? WHERE llm_person_id = ?", (target_id, source_id))
        rt.store._x("UPDATE captions SET person_id = ? WHERE person_id = ?", (target_id, source_id))
        rt.store._x("UPDATE action_items SET owner_person_id = ? WHERE owner_person_id = ?", (target_id, source_id))
        for prof in rt.store._q("SELECT id, model FROM voice_profiles WHERE person_id = ?", (source_id,)):
            target_prof = rt.store.profiles.profile_for(target_id, str(prof["model"]))
            if target_prof is not None:
                rt.store._x("UPDATE voice_embeddings SET profile_id = ? WHERE profile_id = ?",
                            (int(target_prof["id"]), int(prof["id"])))
                rt.store._x("DELETE FROM voice_profiles WHERE id = ?", (int(prof["id"]),))
            else:
                rt.store._x("UPDATE voice_profiles SET person_id = ? WHERE id = ?", (target_id, int(prof["id"])))
        rt.store._x("DELETE FROM people WHERE id = ?", (source_id,))
    for mid in affected:
        rt.enqueue_index(mid, "edit")
    return {"merged": True, "source_id": source_id, "target_id": target_id, "affected_meetings": len(affected)}


def list_unknown_voices(rt: ServiceRuntime) -> dict[str, Any]:
    """U-007 (F6): caixa de vozes desconhecidas de todas as reuniões, agrupadas por similaridade de cosseno."""
    rows = rt.store._q(
        "SELECT c.id, c.meeting_id, c.cluster, c.speech_ms, c.centroid, c.model, m.title, m.title_llm, m.started_at "
        "FROM clusters c JOIN meetings m ON m.id = c.meeting_id "
        "WHERE c.status IN (?, ?) AND c.merged_into IS NULL AND c.person_id IS NULL "
        "ORDER BY c.speech_ms DESC LIMIT 200",
        (str(ClusterStatus.UNNAMED), str(ClusterStatus.AMBIGUOUS)),
    )
    groups: list[dict[str, Any]] = []
    reps: list[np.ndarray] = []
    for r in rows:
        vec = normalize(from_blob(r["centroid"]))
        entry = {
            "cluster_id": int(r["id"]),
            "meeting_id": int(r["meeting_id"]),
            "meeting_title": effective_title(dict(r)) or f"Reunião {r['meeting_id']}",
            "started_at": r["started_at"],
            "label": str(r["cluster"]),
            "speech_ms": int(r["speech_ms"] or 0),
        }
        placed = False
        if vec.size:
            for idx, rep in enumerate(reps):
                if rep.size == vec.size and float(np.dot(rep, vec)) >= UNKNOWN_COS_MIN:
                    groups[idx]["clusters"].append(entry)
                    groups[idx]["total_speech_ms"] += entry["speech_ms"]
                    placed = True
                    break
        if not placed:
            reps.append(vec)
            groups.append({"group_id": len(groups) + 1, "total_speech_ms": entry["speech_ms"], "clusters": [entry]})
    return {"groups": groups, "total_clusters": len(rows)}
