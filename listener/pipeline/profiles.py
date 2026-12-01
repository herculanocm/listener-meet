"""Casamento cluster <-> perfil (F2 item 7, D-F2-8), puro: `S` (voz x pessoa), `linear_sum_assignment(maximize=True)` sem
repetir pessoa; depois, por cluster: similaridade >= limiar do perfil (ou global) -> `auto`; margem (melhor menos segundo
da linha) abaixo de `margin` -> `ambíguo`, com a lista de participantes esperados como desempate (D-041 P4; não é LLM);
menos de 10 s de fala nunca é `auto` (Q5); abaixo do limiar -> `sem_nome` com a melhor sugestão guardada para a revisão.
Centroide do cluster: média dos embeddings normalizados dos turnos limpos (>= 1,5 s, sem sobreposição), no máximo 20.
F5.15 (item 4): a nota de uma voz para uma pessoa é o maior cosseno entre a voz e as referências dela (`person_scores`),
com uma coluna por pessoa (a margem segue entre pessoas); o limiar de cada célula vem da variante (`threshold_for`) e o
desempate pelos esperados confere o limiar do vencedor (A-10). `load_profile_refs`, a única função que lê o banco, monta as
referências e o limiar das amostras ativas, na carga (A-03), para o worker, o ao vivo e a revisão."""
from __future__ import annotations

import json
import threading
import time
from collections.abc import Collection, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING
from weakref import WeakKeyDictionary

import numpy as np

from ..config.defaults import SPECS
from ..log import get_logger
from ..model import ClusterStatus
from ..store.profiles import (CENTROID_SOURCES, THRESHOLD_VARIANT, THRESHOLD_VARIANTS, calibrate, centroid_of, group_samples, normalize,
                              references, threshold_for, unit_rows)
from .types import ClusterData, MatchResult, Overlaps, Turn

if TYPE_CHECKING:
    from ..store import Store
    from ..store.core import Core

log = get_logger("pipeline.profiles")

CLEAN_TURN_MS = 1500
MAX_TURNS_PER_CLUSTER = 20
MIN_AUTO_SPEECH_MS = 10_000
_SIG_SQL = (
    "SELECT p.id AS profile_id, p.person_id, p.dim, COUNT(e.id) AS n, MAX(e.id) AS max_id, SUM(e.id) AS sum_id, "
    "COALESCE(MAX(e.created_at), '') AS max_at, COALESCE(p.updated_at, '') AS updated_at "
    "FROM voice_profiles p JOIN voice_embeddings e ON e.profile_id = p.id "
    "WHERE p.model = ? AND p.person_id IS NOT NULL AND e.source IN (?, ?) "
    "AND (? IS NULL OR p.person_id IN (SELECT value FROM json_each(?))) "
    "GROUP BY p.id, p.person_id, p.dim ORDER BY p.id"
)
type _ProfileSig = tuple[int, int, int, int, int, str, str]
type _CacheKey = tuple[str, float, int | None, int]
type _CacheEntry = tuple[_ProfileSig, "ProfileRef | None", int]
_CACHE_LOCK = threading.Lock()
_PROFILE_CACHE: WeakKeyDictionary[Core, dict[_CacheKey, _CacheEntry]] = WeakKeyDictionary()


@dataclass(frozen=True, slots=True)
class ProfileRef:
    profile_id: int
    person_id: int
    refs: np.ndarray                     # (k, d) com as linhas normalizadas; um vetor 1-D vira (1, d)
    threshold: float | None = None       # o da pessoa (calibrado) ou None = global
    name: str = ""
    sizes: tuple[int, ...] = ()          # amostras de cada referência; vazio = desconhecido

    def __post_init__(self) -> None:
        refs = np.asarray(self.refs, dtype=np.float32)
        refs = normalize(refs).reshape(1, -1) if refs.ndim == 1 else unit_rows(refs)
        if self.sizes and len(self.sizes) != refs.shape[0]:
            raise ValueError(f"{len(self.sizes)} tamanhos para {refs.shape[0]} referências")
        object.__setattr__(self, "refs", refs)


def person_scores(v: np.ndarray, profiles: Sequence[ProfileRef]) -> tuple[np.ndarray, np.ndarray]:
    """F5.15 item 4: a nota `(m, P)` de cada voz (`v`, linhas normalizadas) para cada pessoa é o maior cosseno entre a voz e
    as referências dela; o índice `(m, P)` diz qual referência venceu. Uma multiplicação sobre as referências empilhadas;
    cada perfil com ao menos uma referência."""
    m = len(v)
    if not profiles:
        return np.zeros((m, 0), np.float32), np.zeros((m, 0), np.intp)
    counts = [p.refs.shape[0] for p in profiles]
    starts = np.cumsum([0, *counts[:-1]])
    s = v @ np.concatenate([p.refs for p in profiles]).T                       # (m, K): uma coluna por referência
    win = np.stack([np.argmax(s[:, a:a + k], axis=1) for a, k in zip(starts.tolist(), counts, strict=True)], axis=1)
    return np.take_along_axis(s, win + starts, axis=1), win


def invalidate_profile_cache(store: Store, person_ids: Collection[int] | None = None) -> None:
    """F5.28: invalida o cache em memória de `ProfileRef` para o banco (todas as pessoas, ou só as indicadas)."""
    wanted = None if person_ids is None else {int(x) for x in person_ids}
    with _CACHE_LOCK:
        bucket = _PROFILE_CACHE.get(store.core)
        if not bucket:
            return
        if wanted is None:
            bucket.clear()
            return
        for key in [k for k, (sig, _, _) in bucket.items() if sig[0] in wanted]:
            bucket.pop(key, None)


def _profile_signatures(store: Store, model: str, person_ids: Collection[int] | None) -> list[tuple[int, _ProfileSig]]:
    """Assinatura barata (sem BLOBs nem `sqlite3.Row`) das amostras ativas por perfil."""
    wanted = None if person_ids is None else json.dumps(sorted({int(x) for x in person_ids}))
    cur = store.core.conn().cursor()
    cur.row_factory = None
    rows = cur.execute(_SIG_SQL, (model, *CENTROID_SOURCES, wanted, wanted)).fetchall()
    return [(int(r[0]), (int(r[1]), int(r[2]), int(r[3]), int(r[4]), int(r[5]), str(r[6]), str(r[7]))) for r in rows]


def _compute_missing(store: Store, model: str, missing_people: list[int], ref_cos: float,
                     max_refs: int | None) -> dict[int, tuple[ProfileRef | None, int]]:
    """Agrupa e calibra só os perfis cujas amostras mudaram, sempre a partir das amostras (F5.15 A-03)."""
    computed: dict[int, tuple[ProfileRef | None, int]] = {}
    for ps in store.profiles.active_samples(model, missing_people):
        if len(ps.vectors):
            labels = group_samples(ps.vectors, ref_cos, max_refs)
            refs, sizes = references(ps.vectors, labels)
            ref: ProfileRef | None = ProfileRef(ps.profile_id, ps.person_id, refs, calibrate(ps.vectors, labels).threshold, "", sizes)
        else:
            ref = None
        computed[ps.profile_id] = (ref, ps.skipped)
    return computed


def load_profile_refs(store: Store, model: str, *, ref_cos: float, max_refs: int | None,
                      person_ids: Collection[int] | None = None, include_names: bool = True) -> list[ProfileRef]:
    """F5.15 (item 3, A-03) + F5.28: referências e limiar calculados das amostras ativas (nunca da coluna `centroid`),
    com cache em memória por `(model, ref_cos, max_refs, profile_id)` validado pela assinatura sem BLOBs das amostras."""
    t0 = time.perf_counter()
    if person_ids is not None and not person_ids:
        return []
    names = {int(p["id"]): str(p.get("name") or "") for p in store.people.list_people()} if include_names else {}
    sigs = _profile_signatures(store, model, person_ids)
    rc = float(ref_cos)
    with _CACHE_LOCK:
        bucket = _PROFILE_CACHE.setdefault(store.core, {})
        hits: dict[int, tuple[ProfileRef | None, int]] = {}
        missing_people: list[int] = []
        for pid, sig in sigs:
            entry = bucket.get((model, rc, max_refs, pid))
            if entry is not None and entry[0] == sig:
                hits[pid] = (entry[1], entry[2])
            else:
                missing_people.append(sig[0])
    if missing_people:
        fresh = _compute_missing(store, model, missing_people, rc, max_refs)
        sig_by_id = dict(sigs)
        with _CACHE_LOCK:
            bucket = _PROFILE_CACHE.setdefault(store.core, {})
            for pid, (ref, skipped) in fresh.items():
                if pid in sig_by_id:
                    bucket[(model, rc, max_refs, pid)] = (sig_by_id[pid], ref, skipped)
                hits[pid] = (ref, skipped)
    out: list[ProfileRef] = []
    skipped_total = 0
    for pid, sig in sigs:
        ref, skipped = hits.get(pid, (None, 0))
        skipped_total += skipped
        if ref is not None:
            name = names.get(sig[0], "") if include_names else ""
            out.append(ref if ref.name == name else replace(ref, name=name))
    log.debug("perfis de voz (%s): %d pessoa(s), %d referência(s), %d amostra(s) ignorada(s), %.1f ms", model, len(out),
              sum(p.refs.shape[0] for p in out), skipped_total, 1000 * (time.perf_counter() - t0))
    return out


def voice_settings(store: Store) -> tuple[float, int]:
    """`pipeline.ref_cos` e `pipeline.max_refs` de agora (item 8: a revisão lê a cada ação)."""
    return float(store.get(SPECS["pipeline.ref_cos"])), int(store.get(SPECS["pipeline.max_refs"]))


def person_similarity(store: Store, model: str, vector: np.ndarray, person_id: int, ref_cos: float,
                      max_refs: int | None) -> float | None:
    """A nota de uma voz para uma pessoa: o maior cosseno com as referências dela (item 4); None sem perfil utilizável na
    dimensão da voz."""
    v = normalize(vector)
    found = [p for p in load_profile_refs(store, model, ref_cos=ref_cos, max_refs=max_refs, person_ids=[person_id],
                                          include_names=False) if p.refs.shape[1] == v.size]
    if not found or not np.any(v):
        return None
    return float(person_scores(v.reshape(1, -1), found[:1])[0][0, 0])


def clean_turns(turns: Sequence[Turn], overlap: Overlaps, min_ms: int = CLEAN_TURN_MS,
                limit: int = MAX_TURNS_PER_CLUSTER) -> dict[str, list[Turn]]:
    """Por rótulo, os turnos mais longos sem sobreposição e com pelo menos `min_ms`: os que valem um embedding."""
    out: dict[str, list[Turn]] = {}
    for t in turns:
        if t.duration_ms < min_ms or any(a < t.end_ms and b > t.start_ms for a, b in overlap):
            continue
        out.setdefault(t.speaker, []).append(t)
    return {k: sorted(v, key=lambda t: -t.duration_ms)[:limit] for k, v in out.items()}


def cluster_data(turns: Sequence[Turn], embeddings: dict[str, list[np.ndarray]]) -> list[ClusterData]:
    speech: dict[str, int] = {}
    count: dict[str, int] = {}
    for t in turns:
        speech[t.speaker] = speech.get(t.speaker, 0) + t.duration_ms
        count[t.speaker] = count.get(t.speaker, 0) + 1
    return [ClusterData(label, speech[label], centroid_of(embeddings.get(label, [])), count[label])
            for label in sorted(speech, key=lambda k: -speech[k])]


def expected_names(text: str | None) -> tuple[str, ...]:
    """'Ana, Bia; Carlos' -> ('ana', 'bia', 'carlos') (F2A-14)."""
    if not text:
        return ()
    return tuple(n.strip().lower() for n in text.replace(";", ",").split(",") if n.strip())


def expected_person_ids(raw: str | None) -> frozenset[int]:
    """`meetings.expected_people_json` (F3 item 4: participantes casados com `people` no warm-up) -> ids."""
    if not raw:
        return frozenset()
    try:
        data = json.loads(raw)
    except ValueError:
        return frozenset()
    if not isinstance(data, list):
        return frozenset()
    return frozenset(int(x) for x in data if isinstance(x, int | float | str) and str(x).lstrip("-").isdigit())


class ProfileMatcher:
    def __init__(self, threshold: float = 0.60, margin: float = 0.05, min_speech_ms: int = MIN_AUTO_SPEECH_MS,
                 expected: Sequence[str] = (), expected_ids: frozenset[int] = frozenset(), variant: str = THRESHOLD_VARIANT):
        if variant not in THRESHOLD_VARIANTS:
            raise ValueError(f"variante de limiar desconhecida: {variant!r} (A, P ou C)")
        self.threshold = float(threshold)
        self.margin = float(margin)
        self.min_speech_ms = int(min_speech_ms)
        self.expected = tuple(n.lower() for n in expected)
        self.expected_ids = frozenset(expected_ids)       # F3 item 4: ids casados no warm-up valem como nome na lista (D-041 P4)
        self.variant = variant                            # F5.15 item 5: A, P ou C

    def match(self, clusters: Sequence[ClusterData], profiles: Sequence[ProfileRef]) -> list[MatchResult]:
        usable = [(i, c) for i, c in enumerate(clusters) if c.centroid is not None and c.centroid.size]
        results: dict[int, MatchResult] = {}
        if usable and profiles:
            dim = usable[0][1].centroid.size  # type: ignore[union-attr]
            prof = [p for p in profiles if p.refs.shape[1] == dim and np.any(p.refs)]
            if prof:
                from scipy.optimize import linear_sum_assignment  # F6.3 (1A.3): import preguiçoso fora da carga de /api/meetings

                c_mat = np.stack([normalize(c.centroid) for _, c in usable])          # type: ignore[arg-type]
                s, win = person_scores(c_mat, prof)
                t = self._thresholds(prof, win)
                rows, cols = linear_sum_assignment(s, maximize=True)
                assigned = dict(zip(rows.tolist(), cols.tolist(), strict=True))
                for r, (i, c) in enumerate(usable):
                    taken = {j for rr, j in assigned.items() if rr != r}
                    results[i] = self._decide(c, s[r], t[r], prof, assigned.get(r), taken)
        return [results.get(i, MatchResult(c.label, ClusterStatus.UNNAMED)) for i, c in enumerate(clusters)]

    def _thresholds(self, prof: list[ProfileRef], win: np.ndarray) -> np.ndarray:
        """`T (m, P)`: o limiar de cada voz para cada pessoa, pela variante e pelo tamanho da referência vencedora."""
        t = np.empty(win.shape, np.float64)
        for (r, j), w in np.ndenumerate(win):
            p = prof[j]
            t[r, j] = threshold_for(self.variant, p.threshold, p.sizes[w] if p.sizes else None, self.threshold)
        return t

    def _decide(self, c: ClusterData, row: np.ndarray, t_row: np.ndarray, prof: list[ProfileRef], j: int | None,
                taken: set[int]) -> MatchResult:
        order = np.argsort(-row)
        best_j = int(order[0])
        best, second = float(row[best_j]), (float(row[order[1]]) if len(order) > 1 else 0.0)
        margin = best - second
        if j is None:                                            # mais clusters que perfis: este ficou sem par no LSA
            return MatchResult(c.label, ClusterStatus.UNNAMED, prof[best_j].person_id, prof[best_j].profile_id, best, margin,
                               float(t_row[best_j]))
        p = prof[j]
        sim = float(row[j])
        threshold = float(t_row[j])
        if sim < threshold:
            return MatchResult(c.label, ClusterStatus.UNNAMED, p.person_id, p.profile_id, sim, margin, threshold)
        if j != best_j:                                          # o LSA deu o 2º melhor (o melhor foi para outra voz): revisar (R2-16)
            return MatchResult(c.label, ClusterStatus.AMBIGUOUS, p.person_id, p.profile_id, sim, margin, threshold)
        if margin < self.margin:
            w = self._tie_winner(prof, order, row, t_row, j, taken)
            if w is None:
                return MatchResult(c.label, ClusterStatus.AMBIGUOUS, p.person_id, p.profile_id, sim, margin, threshold)
            p, sim, threshold = prof[w], float(row[w]), float(t_row[w])
        if c.speech_ms < self.min_speech_ms:                     # Q5: curto demais para nomear sozinho
            return MatchResult(c.label, ClusterStatus.AMBIGUOUS, p.person_id, p.profile_id, sim, margin, threshold)
        return MatchResult(c.label, ClusterStatus.AUTO, p.person_id, p.profile_id, sim, margin, threshold)

    def _tie_winner(self, prof: list[ProfileRef], order: np.ndarray, row: np.ndarray, t_row: np.ndarray, j: int,
                    taken: set[int]) -> int | None:
        """A coluna que vence o desempate pelos esperados, ou None (fica ambíguo): nenhum ou os dois na lista, a pessoa já
        dada a outra voz (nunca repetir pessoa) ou o vencedor abaixo do próprio limiar (A-10, como no ao vivo)."""
        winner = self._tie_break(prof[int(order[0])], prof[int(order[1])] if len(order) > 1 else None)
        if winner is None:
            return None
        w = prof.index(winner)
        if (w != j and w in taken) or row[w] < t_row[w]:
            return None
        return w

    def _tie_break(self, a: ProfileRef, b: ProfileRef | None) -> ProfileRef | None:
        """Participantes esperados decidem quando só um dos dois está na lista (P4): pelo id casado no warm-up ou pelo nome."""
        if (not self.expected and not self.expected_ids) or b is None:
            return None
        in_a = a.person_id in self.expected_ids or (bool(a.name) and a.name.lower() in self.expected)
        in_b = b.person_id in self.expected_ids or (bool(b.name) and b.name.lower() in self.expected)
        if in_a != in_b:
            return a if in_a else b
        return None
