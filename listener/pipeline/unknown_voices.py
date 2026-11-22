"""Caixa de "Vozes desconhecidas" (F6, U-007): agrupa clusters `sem_nome` e `ambíguo` do job vigente de cada reunião por
similaridade de cosseno (`store.profiles.group_samples`) e permite atribuir o grupo inteiro em lote a uma pessoa."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

import numpy as np

from ..log import get_logger
from ..model import ClusterStatus, DecisionSource
from ..store import Store
from ..store.profiles import group_samples, normalize
from ..store.segments import ClusterRow
from . import review
from .profiles import voice_settings

log = get_logger("pipeline.unknown_voices")


@dataclass(frozen=True, slots=True)
class UnknownVoiceCluster:
    cluster_id: int
    meeting_id: int
    meeting_title: str
    channel: str
    label: str
    speech_ms: int
    status: str
    model: str


@dataclass(frozen=True, slots=True)
class UnknownVoiceGroup:
    group_id: int
    model: str
    clusters: tuple[UnknownVoiceCluster, ...]
    meeting_ids: tuple[int, ...]
    total_speech_ms: int
    representative_cluster_id: int

    @property
    def meeting_count(self) -> int:
        return len(self.meeting_ids)

    @property
    def cluster_ids(self) -> tuple[int, ...]:
        return tuple(c.cluster_id for c in self.clusters)


def _meeting_titles(store: Store, meeting_ids: set[int]) -> dict[int, str]:
    if not meeting_ids:
        return {}
    ids = sorted(meeting_ids)
    marks = ",".join("?" * len(ids))
    rows = store._q(f"SELECT id, title, title_llm FROM meetings WHERE id IN ({marks})", tuple(ids))  # noqa: S608
    return {int(r["id"]): str(r["title"] or r["title_llm"] or f"Reunião #{r['id']}") for r in rows}


def _valid_clusters(clusters: list[ClusterRow]) -> list[tuple[ClusterRow, np.ndarray]]:
    out: list[tuple[ClusterRow, np.ndarray]] = []
    for c in clusters:
        vec = c.get("centroid")
        if vec is None or not vec.size or not np.all(np.isfinite(vec)) or not np.any(vec):
            continue
        out.append((c, normalize(vec)))
    return out


def list_unknown_groups(store: Store, *, ref_cos: float | None = None) -> list[UnknownVoiceGroup]:
    """Agrupa clusters `sem_nome` e `ambíguo` do último job concluído de cada reunião por `(model, dim)` usando
    `group_samples(vectors, ref_cos, max_refs=None)`, ordenando pelos grupos com mais reuniões e mais tempo de fala."""
    rc = float(ref_cos) if ref_cos is not None else voice_settings(store)[0]
    valid = _valid_clusters(store.segments.list_unknown_clusters())
    if not valid:
        return []
    titles = _meeting_titles(store, {int(c["meeting_id"]) for c, _ in valid})
    by_space: dict[tuple[str, int], list[tuple[ClusterRow, np.ndarray]]] = defaultdict(list)
    for c, vec in valid:
        by_space[(str(c.get("model") or ""), int(vec.size))].append((c, vec))
    raw_groups: list[tuple[str, list[UnknownVoiceCluster]]] = []
    for (model, _dim), items in by_space.items():
        vectors = np.stack([v for _, v in items])
        labels = group_samples(vectors, rc, max_refs=None)
        buckets: dict[int, list[UnknownVoiceCluster]] = defaultdict(list)
        for (c, _), lab in zip(items, labels.tolist(), strict=True):
            mid = int(c["meeting_id"])
            buckets[int(lab)].append(UnknownVoiceCluster(
                int(c["id"]), mid, titles.get(mid, f"Reunião #{mid}"), str(c["channel"]), str(c["cluster"]),
                int(c.get("speech_ms") or 0), str(c["status"]), model,
            ))
        for lab in sorted(buckets):
            members = sorted(buckets[lab], key=lambda x: (-x.speech_ms, x.meeting_id, x.cluster_id))
            raw_groups.append((model, members))
    raw_groups.sort(key=lambda g: (-len({c.meeting_id for c in g[1]}), -sum(c.speech_ms for c in g[1]), g[1][0].cluster_id))
    return [
        UnknownVoiceGroup(
            idx + 1,
            model,
            tuple(members),
            tuple(sorted({c.meeting_id for c in members})),
            sum(c.speech_ms for c in members),
            members[0].cluster_id,
        )
        for idx, (model, members) in enumerate(raw_groups)
    ]


def _assign_without_learning(store: Store, cluster_id: int, person_id: int, role: str | None, author: str) -> int | None:
    c = store.segments.get_cluster(cluster_id)
    if c is None:
        return None
    mid = int(c["meeting_id"])
    with store.transaction():
        store.segments.update_cluster(cluster_id, status=ClusterStatus.CONFIRMED, person_id=person_id,
                                      decision_source=str(DecisionSource.USER))
        store.segments.set_segments_person(mid, cluster_id, person_id, role)
        store.add_revision("cluster", cluster_id, "person_id", c.get("person_id"), person_id, author)
    return mid


def assign_unknown_group(store: Store, cluster_ids: list[int], person_id: int, *, learn: bool = True,
                         author: str = "usuario") -> list[int]:
    """Atribui todos os clusters de um grupo de vozes desconhecidas a `person_id`, reaproveitando `review.confirm`
    quando `learn=True`. Devolve os `meeting_id`s afetados."""
    person_id = int(person_id)
    person = store.people.get_person(person_id)
    if person is None:
        raise ValueError(f"pessoa {person_id} não existe")
    role = str(person.get("role") or "") or None
    affected: set[int] = set()
    unique_ids = list(dict.fromkeys(int(cid) for cid in cluster_ids))
    for cid in unique_ids:
        c = store.segments.get_cluster(cid)
        if c is None:
            continue
        if learn:
            review.confirm(store, cid, person_id, author=author)
            affected.add(int(c["meeting_id"]))
        else:
            mid = _assign_without_learning(store, cid, person_id, role, author)
            if mid is not None:
                affected.add(mid)
    out = sorted(affected)
    log.info("grupo de %d voz(es) desconhecida(s) atribuído à pessoa %s (%d reunião(ões), aprender=%s)",
             len(unique_ids), person_id, len(out), "sim" if learn else "não")
    return out


__all__ = ["UnknownVoiceCluster", "UnknownVoiceGroup", "assign_unknown_group", "list_unknown_groups"]
