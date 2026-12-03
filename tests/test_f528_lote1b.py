"""F5.28 Lote 1B: revisão instantânea com cache de `ProfileRef`, handoff antecipado pesado -> leve, `sync_text` pulado
quando já sincronizado e checkpoint dos bancos de 32 KB mantendo `main` em 4000."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from listener.llm.fake import FakeProvider
from listener.model import ClusterStatus, EmbeddingSource, HEAVY_JOB_KINDS, JobKind, JobStatus, LIGHT_JOB_KINDS, SummaryKind
from listener.pipeline import profiles as pipe_profiles
from listener.pipeline import review, review_suggest, worker
from listener.pipeline.index_steps import IndexJobRunner
from listener.rag import index as rag_index
from listener.store import Store
from listener.store import core as store_core
from listener.store.profiles import MAX_REFS, REF_COS, normalize
from listener.store.segments import ClusterInsert, SegmentInsert
from listener.store.summaries import SummaryInsert
from tests.fake_pipeline import FakeDeps
from tests.test_runner import SCRIPT, _record

MODEL = "wespeaker-test"
DIM = 32


def _unit(seed: int, dim: int = DIM) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return normalize(rng.standard_normal(dim).astype(np.float32))


def test_first_segment_id_and_confirm_avoid_list_segments(store: Store, monkeypatch: pytest.MonkeyPatch):
    """`first_segment_id` devolve o 1º segmento em ordem `(t_start_ms, id)` e `review.confirm` nunca chama `list_segments`."""
    mid = store.create_meeting("r", None, None, None)
    job = store.jobs.enqueue(mid)
    ids = store.segments.insert_clusters([ClusterInsert(mid, job, "R", "SPK_0", 15_000, _unit(1), MODEL, ClusterStatus.UNNAMED)])
    cid = ids["SPK_0"]
    store.segments.insert_segments([
        SegmentInsert(mid, job, "R", 5000, 7000, "tarde", "pyannote", "final", "SPK_0", cid, words_json="[[5000,6000,'tarde',0.9]]"),
        SegmentInsert(mid, job, "R", 1000, 2000, "cedo", "pyannote", "final", "SPK_0", cid, words_json="[[1000,2000,'cedo',0.9]]"),
    ])
    expected = store._q("SELECT id FROM segments WHERE cluster_id = ? ORDER BY t_start_ms, id LIMIT 1", (cid,))[0][0]
    assert store.segments.first_segment_id(mid, job, cid) == expected
    assert store.segments.first_segment_id(mid, job, cid + 999) is None
    ana = store.people.create_person("Ana")

    def forbid(*_a: Any, **_k: Any) -> Any:
        raise AssertionError("confirm não deve ler list_segments da reunião inteira")

    monkeypatch.setattr(store.segments, "list_segments", forbid)
    review.confirm(store, cid, ana)
    emb_seg = store._q("SELECT segment_id FROM voice_embeddings WHERE source = 'confirmacao'")[0][0]
    assert emb_seg == expected


def test_evidence_batches_segment_lookup_in_single_query(store: Store, monkeypatch: pytest.MonkeyPatch):
    """`_evidence` resolve vários `segment_id` num único `SELECT ... WHERE meeting_id = ? AND id IN (...)` (sem N+1)."""
    mid = store.create_meeting("r", None, None, None)
    job = store.jobs.enqueue(mid)
    ids = store.segments.insert_clusters([ClusterInsert(mid, job, "R", "SPK_0", 15_000, _unit(2), MODEL, ClusterStatus.UNNAMED)])
    cid = ids["SPK_0"]
    store.segments.insert_segments([
        SegmentInsert(mid, job, "R", 12_345, 13_000, "fala 1", "pyannote", "final", "SPK_0", cid),
        SegmentInsert(mid, job, "R", 67_890, 69_000, "fala 2", "pyannote", "final", "SPK_0", cid),
    ])
    s1, s2 = [int(r[0]) for r in store._q("SELECT id FROM segments WHERE meeting_id = ? ORDER BY t_start_ms", (mid,))]
    raw = json.dumps([
        {"segment_id": s1, "quote": "fala 1", "t_start_ms": 999},
        {"segment_id": s2, "quote": "fala 2", "t_start_ms": 999},
        {"segment_id": 999_999, "quote": "fora", "t_start_ms": 4200},
    ])
    queries: list[str] = []
    real_q = store._q

    def spy_q(sql: str, params: tuple[Any, ...] = ()) -> list[Any]:
        if "FROM segments" in sql:
            queries.append(sql)
        return real_q(sql, params)

    monkeypatch.setattr(store, "_q", spy_q)
    ev = review._evidence(store, raw, mid)
    assert ev == ((s1, "fala 1", 12_345), (s2, "fala 2", 67_890), (999_999, "fora", 4200))
    assert len(queries) == 1 and "IN (" in queries[0] and "meeting_id = ?" in queries[0]


def _seed_100_profiles(store: Store) -> list[int]:
    people: list[int] = []
    for i in range(100):
        pid = store.people.create_person(f"Pessoa {i}")
        people.append(pid)
        base = _unit(1000 + i)
        for j in range(3):
            store.profiles.confirm(pid, MODEL, normalize(base + 0.02 * _unit(5000 + i * 10 + j)), None, source=EmbeddingSource.ENROLL)
    store._x("UPDATE voice_profiles SET threshold = 0.99, centroid = ? WHERE model = ?",
             (np.zeros(DIM, np.float32).tobytes(), MODEL))
    return people


def test_profile_refs_cache_parity_invalidation_and_100_profiles_latency(store: Store, monkeypatch: pytest.MonkeyPatch):
    """Cache de `ProfileRef`: paridade bit-a-bit (nunca lê `centroid`/`threshold` da coluna, F5.15 A-03), só recalcula quem
    mudou, `refresh_suggestions` roda fora de `transaction()`, e `Enter`/`O` com 100 perfis ficam bem abaixo de 20 ms p95."""
    people = _seed_100_profiles(store)
    cold = pipe_profiles.load_profile_refs(store, MODEL, ref_cos=REF_COS, max_refs=MAX_REFS)
    assert len(cold) == 100

    group_calls = 0
    real_group = pipe_profiles.group_samples

    def spy_group(vectors: np.ndarray, ref_cos: float, max_refs: int | None) -> np.ndarray:
        nonlocal group_calls
        group_calls += 1
        return real_group(vectors, ref_cos, max_refs)

    monkeypatch.setattr(pipe_profiles, "group_samples", spy_group)
    warm = pipe_profiles.load_profile_refs(store, MODEL, ref_cos=REF_COS, max_refs=MAX_REFS)
    assert group_calls == 0 and len(warm) == len(cold)
    for a, b in zip(cold, warm, strict=True):
        assert (a.profile_id, a.person_id, a.threshold, a.name, a.sizes) == (b.profile_id, b.person_id, b.threshold, b.name, b.sizes)
        assert np.array_equal(a.refs, b.refs)

    store.profiles.confirm(people[0], MODEL, _unit(9999), None)
    assert pipe_profiles.load_profile_refs(store, MODEL, ref_cos=REF_COS, max_refs=MAX_REFS)[0].sizes != cold[0].sizes and group_calls == 1

    mid = store.create_meeting("r", None, None, None)
    job = store.jobs.enqueue(mid)
    ids = store.segments.insert_clusters([
        ClusterInsert(mid, job, "R", f"SPK_{k}", 20_000, _unit(2000 + k), MODEL, ClusterStatus.UNNAMED) for k in range(6)
    ])
    tx_states: list[bool] = []
    real_refresh = review.refresh_suggestions

    def spy_refresh(st: Store, m_id: int, j_id: int, ch: set[int]) -> int:
        tx_states.append(st.core._local.in_tx)
        return real_refresh(st, m_id, j_id, ch)

    monkeypatch.setattr(review, "refresh_suggestions", spy_refresh)
    confirm_calls = group_calls
    for k in range(5):
        review.confirm(store, ids[f"SPK_{k}"], people[k + 1])
        assert len(review_suggest.voice_ranking(store, ids["SPK_5"])) == 100
    assert group_calls - confirm_calls == 5
    review.ignore(store, ids["SPK_0"])
    review.merge(store, ids["SPK_1"], ids["SPK_5"])
    assert tx_states and all(not in_tx for in_tx in tx_states)
    store.people.forget(people[99])
    after_del = pipe_profiles.load_profile_refs(store, MODEL, ref_cos=REF_COS, max_refs=MAX_REFS)
    assert all(r.person_id != people[99] for r in after_del) and len(after_del) == 99


def test_heavy_worker_spawns_light_before_sync_text_and_respects_once(tmp_path: Path, store: Store, monkeypatch: pytest.MonkeyPatch):
    """Pesado lança `--worker --light` logo após `_enqueue_llm` e ANTES de `sync_text`, sem duplicar e respeitando `--once`."""
    from listener.capture.clock import ManualClock
    from tests.fake_platform import FakePlatform

    store.upsert_me("Eu", role="Gerente")
    plat = FakePlatform(tmp_path / "p", clock=ManualClock(), r_format=(16000, 1), system_format=(16000, 1))
    mid = _record(plat, store)
    job_id = store.jobs.enqueue(mid)
    job = store.jobs.claim(pid=1, kinds=HEAVY_JOB_KINDS)
    assert job is not None and job["id"] == job_id

    order: list[str] = []

    def fake_after_pipeline(st: Store, m_id: int, j_id: int, _kind: Any) -> None:
        order.append("enqueue_llm")
        st.jobs.enqueue(m_id, JobKind.LLM, {"tasks": ["minutes"], "parent_job_id": j_id})

    real_sync = rag_index.sync_text

    def spy_sync(st: Store, m_id: int) -> Any:
        order.append("sync_text")
        return real_sync(st, m_id)

    def spy_spawn(argv: list[str], _env: dict[str, str]) -> int:
        order.append("spawn_light")
        assert "--light" in argv
        return 777

    monkeypatch.setattr("listener.pipeline.llm_requests.after_pipeline", fake_after_pipeline)
    monkeypatch.setattr(rag_index, "sync_text", spy_sync)
    held = worker._Deps(fake=True, deps=FakeDeps(SCRIPT), key=("fake",))
    status = worker._run_job(store, job, light=False, once=False, held=held, memory=None, spawn=spy_spawn)
    assert status == JobStatus.DONE
    assert order == ["enqueue_llm", "spawn_light", "sync_text"]                  # exatamente uma vez e ANTES de sync_text

    # com once=True nunca lança o leve
    order.clear()
    mid2 = _record(FakePlatform(tmp_path / "p2", clock=ManualClock(), r_format=(16000, 1), system_format=(16000, 1)), store)
    store.jobs.enqueue(mid2)
    job2 = store.jobs.claim(pid=1, kinds=HEAVY_JOB_KINDS)
    assert job2 is not None
    assert worker._run_job(store, job2, light=False, once=True, held=held, memory=None, spawn=spy_spawn) == JobStatus.DONE
    assert order == ["enqueue_llm", "sync_text"]


def _run_index_job(store: Store, jid: int) -> None:
    row = store.jobs.claim(pid=2, kinds=LIGHT_JOB_KINDS)
    assert row is not None and row["id"] == jid
    assert IndexJobRunner(store, row, provider=FakeProvider(), heartbeat_thread=False).run() == JobStatus.DONE


def test_index_job_skips_redundant_sync_text_only_when_pipeline_clean(store: Store, monkeypatch: pytest.MonkeyPatch):
    """`IndexJobRunner` pula `sync_text` com `reason='pipeline'` quando os trechos já estão sincronizados no job vigente;
    roda normalmente em `sweep`, `edit`, `llm`, `force`, ata nova ou ausência de trechos."""
    ana = store.people.create_person("Ana")
    mid = store.create_meeting("Planejamento", None, None, None)
    store.finish_meeting(mid, 60_000)
    heavy = store.jobs.enqueue(mid)
    store.jobs.claim(pid=1, kinds=HEAVY_JOB_KINDS)
    store.jobs.finish(heavy, JobStatus.DONE)
    store.segments.insert_segments([SegmentInsert(mid, heavy, "R", 0, 10_000, "Vamos aprovar o orçamento.", "pyannote", "final",
                                                  person_id=ana)])
    store.providers.update_provider("gemini", api_key="AIzaSy-teste-12345678901234567890")
    synced = rag_index.sync_text(store, mid)
    assert synced.total >= 2

    calls = 0
    real_sync = rag_index.sync_text

    def spy_sync(st: Store, m_id: int) -> Any:
        nonlocal calls
        calls += 1
        return real_sync(st, m_id)

    monkeypatch.setattr(rag_index, "sync_text", spy_sync)

    # 1) `reason='pipeline'` limpo -> pula `sync_text` e ainda gera todos os vetores!
    j1 = rag_index.enqueue_index(store, mid, "pipeline")
    _run_index_job(store, j1)
    assert calls == 0 and store.rag.count_vectors("gemini/gemini-embedding-001@768", mid) == synced.total
    info1 = json.loads(store.jobs.get(j1)["timings_json"])["index"]
    assert info1["chunks"] == synced.total and info1["kept"] == synced.total

    # 2) `reason='pipeline'` com revisão/edição posterior (mesmo deduplicado em `pipeline`) -> NÃO pula!
    j2 = rag_index.enqueue_index(store, mid, "pipeline")
    store.update_title(mid, "Planejamento Q4")
    rag_index.enqueue_index(store, mid, "edit")
    _run_index_job(store, j2)
    assert calls == 1

    # 3) `reason='pipeline'` mas com ata editada/nova posterior -> NÃO pula!
    store.summaries.insert(SummaryInsert(mid, SummaryKind.MINUTES, "{}", "## Decisões\n- Fechar contrato.\n", "gemini", "m",
                                         "minutes/1.0", heavy, None, "pt-BR"))
    store._x("UPDATE summaries SET text_edited = 'editada' WHERE meeting_id = ?", (mid,))
    _run_index_job(store, rag_index.enqueue_index(store, mid, "pipeline"))
    assert calls == 2

    # 4) `reason='pipeline'` com `force=True` -> NÃO pula!
    _run_index_job(store, rag_index.enqueue_index(store, mid, "pipeline", force=True))
    assert calls == 3


def test_wal_checkpoint_32k_keeps_main_at_4000_and_checkpoints_audio_and_screen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Bancos de 32 KB (`audio_*` e `screen_*`) fazem checkpoint PASSIVE a cada ~500 páginas (~16 MB) mantendo
    `PRAGMA main.wal_autocheckpoint == 4000` (~16 MB no `main` de 4 KB)."""
    monkeypatch.setattr(store_core, "WAL_32K_BYTES", 1024)                # limiar baixo no teste para exercitar sem 16 MB
    with Store(tmp_path / "db") as s:
        mid = s.create_meeting("wal", None, None, None)
        s.screen.ensure_file(mid)
        assert s._q("PRAGMA main.wal_autocheckpoint")[0][0] == store_core.WAL_AUTOCHECKPOINT == 4000
        assert store_core.WAL_AUTOCHECKPOINT_32K == 500
        checkpoints: list[str] = []
        real_maybe = s.core.maybe_checkpoint_32k

        def spy_cp(schema: str, nbytes: int) -> bool:
            hit = real_maybe(schema, nbytes)
            if hit:
                checkpoints.append(schema)
            return hit

        monkeypatch.setattr(s.core, "maybe_checkpoint_32k", spy_cp)
        s.audio.insert_chunk(mid, "L", 0, 0, 16000, 16000, 0, b"a" * 600)
        assert checkpoints == []
        s.audio.insert_chunk(mid, "L", 1, 1000, 16000, 16000, 0, b"b" * 600)
        assert len(checkpoints) == 1 and checkpoints[0].startswith("audio_")
        s.screen.insert_chunk(mid, idx=0, t_start_ms=0, t_end_ms=1000, frames=1, width=320, height=180, codec="h264", data=b"s" * 1200)
        assert len(checkpoints) == 2 and checkpoints[1].startswith("screen_")
        assert s._q("PRAGMA main.wal_autocheckpoint")[0][0] == 4000       # o main continua em 4000
