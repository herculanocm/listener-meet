"""Testes unitários da F6.12: re-identificação retroativa (`voice_reid`) e saúde de referências (`voice_health`)."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from listener.model import Attribution, ClusterStatus, EmbeddingSource, JobStatus, MeetingStatus, SegmentSource
from listener.pipeline import voice_health, voice_reid
from listener.store import Store
from listener.store.segments import ClusterInsert, SegmentInsert

MODEL = "pyannote/test-emb"


@pytest.fixture
def store(tmp_path: Path):
    s = Store(tmp_path)
    yield s
    s.close()


def _basis(idx: int, dim: int = 8, jitter: float = 0.0) -> np.ndarray:
    v = np.zeros(dim, dtype=np.float32)
    v[idx % dim] = 1.0
    if jitter:
        v[(idx + 1) % dim] = jitter
    return v / np.linalg.norm(v)


def _blend(a: int, b: int, weight_a: float, dim: int = 8) -> np.ndarray:
    v = np.zeros(dim, dtype=np.float32)
    v[a] = weight_a
    v[b] = float(np.sqrt(max(0.0, 1.0 - weight_a * weight_a)))
    return v / np.linalg.norm(v)


def _done_meeting(store: Store, title: str) -> tuple[int, int]:
    mid = store.create_meeting(title, "ms-teams.exe", None, "")
    store.finish_meeting(mid, 60_000, MeetingStatus.PROCESSED)
    jid = store.jobs.enqueue(mid)
    store.core.execute("UPDATE processing_jobs SET status = ? WHERE id = ?", (str(JobStatus.DONE), jid))
    return mid, jid


def _add_cluster(store: Store, mid: int, jid: int, label: str, vec: np.ndarray, *,
                 status: ClusterStatus = ClusterStatus.UNNAMED, person_id: int | None = None,
                 speech_ms: int = 12_000) -> int:
    cid = store.segments.insert_clusters([
        ClusterInsert(mid, jid, "R", label, speech_ms, vec, MODEL, status, person_id, None, None),
    ])[label]
    store.segments.insert_segments([
        SegmentInsert(mid, jid, "R", 1000, 4000, "Fala de exemplo", str(Attribution.PYANNOTE),
                      str(SegmentSource.FINAL), label, cid, person_id, None, None, None),
    ])
    return cid


def test_retroactive_empty_state_and_person_filter(store: Store) -> None:
    assert voice_reid.scan_retroactive_matches(store) == ([], 0)
    assert voice_reid.refresh_pending_suggestions(store) == {"scanned": 0, "updated": 0, "meetings_touched": 0}
    ana = store.people.create_person("Ana")
    bruno = store.people.create_person("Bruno")
    m1, j1 = _done_meeting(store, "Reunião 1")
    _add_cluster(store, m1, j1, "SPK_0", _basis(0), status=ClusterStatus.UNNAMED)
    _add_cluster(store, m1, j1, "SPK_1", _basis(3), status=ClusterStatus.AMBIGUOUS)
    store.profiles.confirm(ana, MODEL, _basis(0), None, source=EmbeddingSource.ENROLL)
    store.profiles.confirm(bruno, MODEL, _basis(3), None, source=EmbeddingSource.ENROLL)
    only_ana, scanned = voice_reid.scan_retroactive_matches(store, person_id=ana)
    assert scanned == 2 and len(only_ana) == 1 and only_ana[0].suggested_person_id == ana


def test_retroactive_scan_refresh_and_confirm_respect_cp3_cp11(store: Store) -> None:
    ana = store.people.create_person("Ana", role="PM")
    bruno = store.people.create_person("Bruno", role="Dev")
    m1, j1 = _done_meeting(store, "Reunião antiga 1")
    m2, j2 = _done_meeting(store, "Reunião antiga 2")
    c_ana = _add_cluster(store, m1, j1, "SPK_0", _basis(0, jitter=0.05), status=ClusterStatus.UNNAMED)
    c_bruno = _add_cluster(store, m2, j2, "SPK_0", _basis(3, jitter=0.05), status=ClusterStatus.AMBIGUOUS)
    c_auto = _add_cluster(store, m1, j1, "SPK_1", _basis(0), status=ClusterStatus.AUTO, person_id=bruno)
    c_ign = _add_cluster(store, m1, j1, "SPK_2", _basis(0), status=ClusterStatus.IGNORED)
    store.segments.set_llm_suggestion(c_ana, bruno, "Bruno", 0.7, "[]")
    store.profiles.confirm(ana, MODEL, _basis(0), None, source=EmbeddingSource.ENROLL)
    store.profiles.confirm(bruno, MODEL, _basis(3), None, source=EmbeddingSource.ENROLL)

    ref = voice_reid.refresh_pending_suggestions(store)
    assert ref == {"scanned": 2, "updated": 2, "meetings_touched": 2}
    ca_row = store.segments.get_cluster(c_ana)
    assert ca_row is not None and ca_row["person_id"] == ana and ca_row["status"] == str(ClusterStatus.UNNAMED)
    assert ca_row["llm_person_id"] == bruno and ca_row["llm_name"] == "Bruno"
    assert store.segments.get_cluster(c_auto)["person_id"] == bruno
    assert store.segments.get_cluster(c_ign)["person_id"] is None

    res = voice_reid.apply_retroactive_confirmations(store, [(c_ana, ana), (c_auto, ana), (c_ign, ana)], learn=False)
    assert res["confirmed"] == 1 and res["skipped"] == 2 and res["affected_meetings"] == [m1]
    assert store.segments.get_cluster(c_ana)["status"] == str(ClusterStatus.CONFIRMED)
    assert store.profiles.profile_for(ana, MODEL)["n_samples"] == 1
    res2 = voice_reid.apply_retroactive_confirmations(store, [(c_bruno, bruno)], learn=True)
    assert res2["confirmed"] == 1 and store.profiles.profile_for(bruno, MODEL)["n_samples"] == 2


def test_voice_health_catches_two_contaminated_samples_and_relative_outlier(store: Store) -> None:
    ana = store.people.create_person("Ana")
    carla = store.people.create_person("Carla")
    m1, _ = _done_meeting(store, "Sprint 1")
    # 4 amostras boas da Ana + 2 amostras contaminadas da Carla (B2)
    for j in (0.0, 0.02, 0.03, 0.04):
        store.profiles.confirm(ana, MODEL, _basis(0, jitter=j), m1)
    store.profiles.confirm(ana, MODEL, _basis(5), m1)
    store.profiles.confirm(ana, MODEL, _basis(5, jitter=0.02), m1)
    store.profiles.confirm(carla, MODEL, _basis(5), m1)
    store.profiles.confirm(carla, MODEL, _basis(5, jitter=0.03), m1)

    alerts = voice_health.scan_voice_health(store, person_id=ana)
    cross = [a for a in alerts if a.reason == "mais_proxima_de_outra"]
    assert len(cross) == 2 and all(a.other_person_id == carla for a in cross)
    for a in cross:
        out = voice_health.invalidate_voice_sample(store, ana, a.embedding_id)
        assert out["invalidated"] is True
    assert voice_health.scan_voice_health(store, person_id=ana) == []

    # outlier moderado (cosseno ~0.60 contra 4 amostras coesas ~0.99): pego pela regra relativa >= 3
    store.profiles.confirm(ana, MODEL, _blend(0, 7, 0.60), m1)
    rel_alerts = voice_health.scan_voice_health(store, person_id=ana)
    assert len(rel_alerts) == 1 and rel_alerts[0].reason == "baixa_coesao"
    # auditoria + preservação de todas as linhas (CP3)
    rows = store._q("SELECT source FROM voice_embeddings WHERE profile_id = ?", (cross[0].profile_id,))
    assert len(rows) == 7 and sum(1 for r in rows if r["source"] == str(EmbeddingSource.INVALID)) == 2
    revs = store._q("SELECT after FROM revisions WHERE entity = 'voice_embedding' AND entity_id = ?", (cross[0].embedding_id,))
    assert len(revs) == 1 and revs[0]["after"] == str(EmbeddingSource.INVALID)


def test_invalidate_last_sample_and_error_guards(store: Store) -> None:
    diego = store.people.create_person("Diego")
    store.profiles.confirm(diego, MODEL, _basis(1), None, source=EmbeddingSource.ENROLL)
    samples = store.profiles.list_samples(diego)
    eid = int(samples[0]["id"])
    res = voice_health.invalidate_voice_sample(store, diego, eid)
    assert res["invalidated"] is True and res["remaining_samples"] == 0
    assert store.profiles.profile_for(diego, MODEL)["n_samples"] == 0
    assert store.people.get_person(diego) is not None
    with pytest.raises(ValueError, match="já foi invalidada"):
        voice_health.invalidate_voice_sample(store, diego, eid)
    with pytest.raises(KeyError):
        voice_health.invalidate_voice_sample(store, diego, 999_999)
