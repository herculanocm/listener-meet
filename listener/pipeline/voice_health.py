"""Diagnóstico de saúde dos perfis de voz e invalidação não-destrutiva de amostras (F6.12, U-223, CP3)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from ..log import get_logger
from ..model import EmbeddingSource
from ..store import Store
from ..store.meetings import effective_title
from ..store.profiles import CENTROID_SOURCES, ProfileSamples
from .profiles import ProfileRef, invalidate_profile_cache, load_profile_refs, person_scores, voice_settings

log = get_logger("pipeline.voice_health")

LOW_COHESION_ABS = 0.55
LOW_COHESION_FLOOR = 0.48
LOW_COHESION_DROP = 0.18
CROSS_MARGIN = 0.05
CROSS_MIN = 0.55


@dataclass(frozen=True, slots=True)
class SampleAlert:
    embedding_id: int
    profile_id: int
    person_id: int
    person_name: str
    model: str
    meeting_id: int | None
    meeting_title: str
    reason: str
    self_similarity: float
    other_person_id: int | None = None
    other_person_name: str | None = None
    other_similarity: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "embedding_id": self.embedding_id,
            "profile_id": self.profile_id,
            "person_id": self.person_id,
            "person_name": self.person_name,
            "model": self.model,
            "meeting_id": self.meeting_id,
            "meeting_title": self.meeting_title,
            "reason": self.reason,
            "self_similarity": round(self.self_similarity, 4),
            "other_person_id": self.other_person_id,
            "other_person_name": self.other_person_name,
            "other_similarity": round(self.other_similarity, 4) if self.other_similarity is not None else None,
        }


def _active_models(store: Store, person_id: int | None) -> list[str]:
    if person_id is None:
        rows = store._q("SELECT DISTINCT model FROM voice_profiles WHERE n_samples > 0 ORDER BY model")
    else:
        rows = store._q("SELECT DISTINCT model FROM voice_profiles WHERE person_id = ? AND n_samples > 0 ORDER BY model",
                        (int(person_id),))
    return [str(r["model"]) for r in rows if r["model"]]


def _people_names(store: Store) -> dict[int, str]:
    return {int(p["id"]): str(p.get("name") or f"Pessoa #{p['id']}") for p in store.people.list_people()}


def _best_other(ps: ProfileSamples, refs: list[ProfileRef]) -> tuple[np.ndarray, list[ProfileRef]]:
    others = [r for r in refs if r.person_id != ps.person_id and r.refs.shape[1] == ps.dim]
    if not others or not len(ps.vectors):
        return np.zeros((len(ps.vectors), 0), np.float32), []
    return person_scores(ps.vectors, others)[0], others


def _alerts_for_profile(ps: ProfileSamples, model: str, refs: list[ProfileRef], names: dict[int, str],
                        titles: dict[int, dict[str, Any]]) -> list[SampleAlert]:
    n = len(ps.vectors)
    if n < 2:
        return []
    gram = ps.vectors @ ps.vectors.T
    # cosseno médio leave-one-out contra o resto do perfil (F6.12)
    loo = (gram.sum(axis=1) - np.diag(gram)) / float(n - 1)
    rel_cutoff = max(LOW_COHESION_FLOOR, float(loo.mean()) - LOW_COHESION_DROP) if n >= 3 else LOW_COHESION_ABS
    other_mat, others = _best_other(ps, refs)
    pname = names.get(ps.person_id, f"Pessoa #{ps.person_id}")
    alerts: list[SampleAlert] = []
    for i in range(n):
        self_sim = float(loo[i])
        best_other_p: ProfileRef | None = None
        best_other_s: float | None = None
        if others:
            j = int(np.argmax(other_mat[i]))
            best_other_p = others[j]
            best_other_s = float(other_mat[i, j])
        mid = ps.meetings[i]
        mtitle = (effective_title(titles.get(mid, {})) or f"Reunião #{mid}") if mid is not None else "Cadastro sem reunião"
        if best_other_p is not None and best_other_s is not None and best_other_s >= CROSS_MIN and best_other_s >= self_sim + CROSS_MARGIN:
            alerts.append(SampleAlert(
                ps.ids[i], ps.profile_id, ps.person_id, pname, model, mid, mtitle, "mais_proxima_de_outra",
                self_sim, best_other_p.person_id, best_other_p.name or names.get(best_other_p.person_id), best_other_s,
            ))
        elif self_sim < LOW_COHESION_ABS or (n >= 3 and self_sim < rel_cutoff):
            alerts.append(SampleAlert(
                ps.ids[i], ps.profile_id, ps.person_id, pname, model, mid, mtitle, "baixa_coesao", self_sim,
            ))
    return alerts


def scan_voice_health(store: Store, *, person_id: int | None = None) -> list[SampleAlert]:
    """Detecta amostras suspeitas (baixa coesão interna ou mais próximas de outro perfil) em CPU pura."""
    models = _active_models(store, person_id)
    if not models:
        return []
    ref_cos, max_refs = voice_settings(store)
    names = _people_names(store)
    all_ps: list[tuple[str, ProfileSamples, list[ProfileRef]]] = []
    meeting_ids: set[int] = set()
    for model in models:
        samples = store.profiles.active_samples(model, (person_id,) if person_id is not None else None)
        if not samples:
            continue
        refs = load_profile_refs(store, model, ref_cos=ref_cos, max_refs=max_refs, include_names=True)
        for ps in samples:
            if len(ps.vectors) >= 2:
                all_ps.append((model, ps, refs))
                meeting_ids.update(m for m in ps.meetings if m is not None)
    titles = store.meetings.titles_for(meeting_ids) if meeting_ids else {}
    alerts: list[SampleAlert] = []
    for model, ps, refs in all_ps:
        alerts.extend(_alerts_for_profile(ps, model, refs, names, titles))
    alerts.sort(key=lambda a: (a.reason != "mais_proxima_de_outra", a.self_similarity, a.person_id, a.embedding_id))
    return alerts


def invalidate_voice_sample(store: Store, person_id: int, embedding_id: int, *, author: str = "usuario") -> dict[str, Any]:
    """Invalida uma amostra ativa (`source='invalidado'`, CP3), recalcula `voice_profiles` e grava auditoria."""
    rows = store._q(
        "SELECT e.id, e.profile_id, e.source, p.person_id FROM voice_embeddings e "
        "JOIN voice_profiles p ON p.id = e.profile_id WHERE e.id = ? AND p.person_id = ?",
        (int(embedding_id), int(person_id)),
    )
    if not rows:
        raise KeyError(f"amostra {embedding_id} não encontrada para a pessoa {person_id}")
    row = rows[0]
    prev_source = str(row["source"])
    if prev_source not in CENTROID_SOURCES:
        raise ValueError("esta amostra já foi invalidada ou não compõe o perfil")
    profile_id = int(row["profile_id"])
    ref_cos, max_refs = voice_settings(store)
    with store.transaction():
        changed = store.profiles.invalidate_embedding(profile_id, int(embedding_id), ref_cos, max_refs)
        if not changed:
            raise ValueError("esta amostra já foi invalidada ou não compõe o perfil")
        store.add_revision("voice_embedding", int(embedding_id), "source", prev_source, str(EmbeddingSource.INVALID), author)
    invalidate_profile_cache(store, (int(person_id),))
    prof = store.profiles.get_profile(profile_id)
    n_samples = int(prof["n_samples"]) if prof is not None else 0
    log.info("amostra %s invalidada na pessoa %s (perfil %s, restantes=%d)", embedding_id, person_id, profile_id, n_samples)
    return {
        "invalidated": True,
        "embedding_id": int(embedding_id),
        "person_id": int(person_id),
        "profile_id": profile_id,
        "remaining_samples": n_samples,
    }


__all__ = ["LOW_COHESION_ABS", "SampleAlert", "invalidate_voice_sample", "scan_voice_health"]
