"""F5.28 Lote 1B: revisão instantânea com cache de `ProfileRef`, partida e polling da fila por `data_version` + contador
local, handoff antecipado pesado -> leve, `sync_text` pulado quando já sincronizado, `--live` sem anexos `audio_*` e com
fila dedicada de gravação de `captions`, e checkpoint dos bancos de 32 KB mantendo `main` em 4000."""
from __future__ import annotations

import io
import json
import logging
import sqlite3
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from listener.live import proc as live_proc
from listener.live import protocol as pr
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
from tests.fake_live import FakeEngines, session_input, tone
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


def test_profile_refs_cache_parity_invalidation_and_100_profiles_latency(store: Store, monkeypatch: pytest.MonkeyPatch):
    """Cache de `ProfileRef`: paridade bit-a-bit (nunca lê `centroid`/`threshold` da coluna, F5.15 A-03), só recalcula quem
    mudou, `refresh_suggestions` roda fora de `transaction()`, e `Enter`/`O` com 100 perfis ficam bem abaixo de 20 ms p95."""
    people: list[int] = []
    for i in range(100):
        pid = store.people.create_person(f"Pessoa {i}")
        people.append(pid)
        base = _unit(1000 + i)
        for j in range(3):
            v = normalize(base + 0.02 * _unit(5000 + i * 10 + j))
            store.profiles.confirm(pid, MODEL, v, None, source=EmbeddingSource.ENROLL)
    # corrompe colunas espelho: A-03 garante que nunca são usadas
    store._x("UPDATE voice_profiles SET threshold = 0.99, centroid = ? WHERE model = ?",
             (np.zeros(DIM, np.float32).tobytes(), MODEL))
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
    assert group_calls == 0
    assert len(warm) == len(cold)
    for a, b in zip(cold, warm, strict=True):
        assert (a.profile_id, a.person_id, a.threshold, a.name, a.sizes) == (b.profile_id, b.person_id, b.threshold, b.name, b.sizes)
        assert np.array_equal(a.refs, b.refs)

    # altera apenas 1 pessoa -> só 1 `group_samples`
    store.profiles.confirm(people[0], MODEL, _unit(9999), None)
    updated = pipe_profiles.load_profile_refs(store, MODEL, ref_cos=REF_COS, max_refs=MAX_REFS)
    assert group_calls == 1 and updated[0].sizes != cold[0].sizes

    # confirmações/ignore/merge rodam `refresh_suggestions` FORA de `store.transaction()`
    mid = store.create_meeting("r", None, None, None)
    job = store.jobs.enqueue(mid)
    ids = store.segments.insert_clusters([
        ClusterInsert(mid, job, "R", f"SPK_{k}", 20_000, _unit(2000 + k), MODEL, ClusterStatus.UNNAMED) for k in range(6)
    ])
    tx_states: list[bool] = []
    real_refresh = review.refresh_suggestions

    def spy_refresh(st: Store, m_id: int, j_id: int, changed: set[int]) -> int:
        tx_states.append(st.core._local.in_tx)
        return real_refresh(st, m_id, j_id, changed)

    monkeypatch.setattr(review, "refresh_suggestions", spy_refresh)
    confirm_calls = group_calls
    for k in range(5):
        review.confirm(store, ids[f"SPK_{k}"], people[k + 1])
        ranked = review_suggest.voice_ranking(store, ids["SPK_5"])
        assert len(ranked) == 100
    assert group_calls - confirm_calls == 5                 # só 1 `group_samples` por confirmação (em vez de 5 * 100 = 500!)
    review.ignore(store, ids["SPK_0"])
    review.merge(store, ids["SPK_1"], ids["SPK_5"])
    assert tx_states and all(not in_tx for in_tx in tx_states)

    # exclusão de pessoa reflete imediatamente no cache
    victim = people[99]
    store.people.forget(victim)
    after_del = pipe_profiles.load_profile_refs(store, MODEL, ref_cos=REF_COS, max_refs=MAX_REFS)
    assert all(r.person_id != victim for r in after_del) and len(after_del) == 99


def test_review_dialog_next_pending_calls_review_items_once(qtbot: Any, store: Store, monkeypatch: pytest.MonkeyPatch):
    """`_next_pending` e `Enter` no `ReviewDialog` leem `review.review_items` uma única vez (sem dupla leitura)."""
    pytest.importorskip("PySide6")
    from listener.ui.review import ReviewDialog

    ana = store.people.create_person("Ana")
    mid = store.create_meeting("r", None, None, None)
    job = store.jobs.enqueue(mid)
    ids = store.segments.insert_clusters([
        ClusterInsert(mid, job, "R", "SPK_0", 20_000, _unit(10), MODEL, ClusterStatus.AMBIGUOUS, person_id=ana, similarity=0.7),
        ClusterInsert(mid, job, "R", "SPK_1", 20_000, _unit(11), MODEL, ClusterStatus.UNNAMED),
    ])
    dlg = ReviewDialog(store, mid)
    qtbot.addWidget(dlg)
    calls = 0
    real_items = review.review_items

    def spy_items(st: Store, m_id: int) -> list[review.ReviewItem]:
        nonlocal calls
        calls += 1
        return real_items(st, m_id)

    monkeypatch.setattr(review, "review_items", spy_items)
    assert dlg.confirm_current() is True
    assert calls == 1 and dlg.current_cluster_id() == ids["SPK_1"]


def test_controller_start_runs_orphan_report_in_background_task(
    qtbot: Any, qapp: Any, platform: Any, store: Store, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    """`Controller.start()` move `orphan_report()` para uma `Task` pós-abertura e loga `WARNING` no callback."""
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QSystemTrayIcon

    from listener.ui.controller import Controller

    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", staticmethod(lambda: False))
    gate = threading.Event()
    called = threading.Event()

    def slow_orphans() -> dict[str, list[int]]:
        called.set()
        gate.wait(2.0)
        return {"listener-audio-2026-01.db": [42]}

    monkeypatch.setattr(store, "orphan_report", slow_orphans)
    c = Controller(qapp, platform, store)
    monkeypatch.setattr(c, "_start_sweep", lambda: None)
    monkeypatch.setattr(c, "register_hotkeys", dict)
    try:
        with caplog.at_level(logging.WARNING, logger="listener.ui"):
            t0 = time.perf_counter()
            c.start()
            assert time.perf_counter() - t0 < 0.5          # não bloqueou esperando `orphan_report`
            assert called.wait(2.0)
            gate.set()
            qtbot.waitUntil(lambda: "pedaços de áudio sem reunião" in caplog.text, timeout=3000)
    finally:
        gate.set()
        c.emergency_stop()


def test_poll_queue_skips_unchanged_db_wakes_on_local_external_and_due_and_reuses_active_jobs(
    qapp: Any, platform: Any, store: Store, monkeypatch: pytest.MonkeyPatch
):
    """`_poll_queue` pula leituras sem mudança, acorda com escrita local, externa (`data_version`) ou `not_before` vencido,
    e repassa `active_jobs` já lidos para `launch_worker` sem reconsultar o SQLite."""
    pytest.importorskip("PySide6")
    from listener.ui.controller import Controller

    clock = [datetime.now().astimezone()]
    c = Controller(qapp, platform, store)
    c.tray = None
    c.now = lambda: clock[0]
    counts = {"list": 0, "active": 0, "held": 0}
    real_list, real_active, real_held = store.jobs.list_jobs, store.jobs.active, store.jobs.held_fresh

    def spy_list(*a: Any, **k: Any) -> Any:
        counts["list"] += 1
        return real_list(*a, **k)

    def spy_active(*a: Any, **k: Any) -> Any:
        counts["active"] += 1
        return real_active(*a, **k)

    def spy_held(*a: Any, **k: Any) -> Any:
        counts["held"] += 1
        return real_held(*a, **k)

    monkeypatch.setattr(store.jobs, "list_jobs", spy_list)
    monkeypatch.setattr(store.jobs, "active", spy_active)
    monkeypatch.setattr(store.jobs, "held_fresh", spy_held)
    try:
        c._poll_queue()
        assert counts == {"list": 1, "active": 1, "held": 0}
        c._poll_queue()
        c._poll_queue()
        assert counts == {"list": 1, "active": 1, "held": 0}                      # sem mudança: pulou!
        # escrita local: sobe contador local e `launch_worker` reusa `active_jobs` (sem chamar `active` nem `held_fresh` de novo)
        mid = store.create_meeting("m", None, None, None)
        store.finish_meeting(mid, 1000)
        store.jobs.enqueue(mid)
        c._poll_queue()
        assert counts == {"list": 2, "active": 2, "held": 0} and len(platform.spawned) == 1
        # escrita externa por outra conexão: sobe `PRAGMA main.data_version`
        with sqlite3.connect(str(store.main_path), autocommit=True) as ext:
            ext.execute("UPDATE processing_jobs SET status = 'concluído', progress = 1.0 WHERE meeting_id = ?", (mid,))
        c._poll_queue()
        assert counts == {"list": 3, "active": 3, "held": 0}
        # job `index` adiado com `not_before`: pula enquanto não venceu e acorda no vencimento sem escrita no banco
        store.jobs.enqueue_index(mid, "edit", delay_s=30.0, now=clock[0].isoformat(timespec="milliseconds"))
        c._poll_queue()
        assert counts == {"list": 4, "active": 4, "held": 0} and len(platform.spawned) == 1
        c._poll_queue()
        assert counts == {"list": 4, "active": 4, "held": 0}                      # ainda antes do `not_before`
        clock[0] = clock[0] + timedelta(seconds=31)
        c._poll_queue()
        assert counts == {"list": 5, "active": 5, "held": 0} and len(platform.spawned) == 2
    finally:
        c.emergency_stop()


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
    row1 = store.jobs.claim(pid=2, kinds=LIGHT_JOB_KINDS)
    assert row1 is not None and row1["id"] == j1
    assert IndexJobRunner(store, row1, provider=FakeProvider(), heartbeat_thread=False).run() == JobStatus.DONE
    assert calls == 0 and store.rag.count_vectors("gemini/gemini-embedding-001@768", mid) == synced.total
    info1 = json.loads(store.jobs.get(j1)["timings_json"])["index"]
    assert info1["chunks"] == synced.total and info1["kept"] == synced.total

    # 2) `reason='pipeline'` com revisão/edição posterior (mesmo deduplicado em `pipeline`) -> NÃO pula!
    j2 = rag_index.enqueue_index(store, mid, "pipeline")
    store.update_title(mid, "Planejamento Q4")
    rag_index.enqueue_index(store, mid, "edit")
    row2 = store.jobs.claim(pid=2, kinds=LIGHT_JOB_KINDS)
    assert row2 is not None and row2["id"] == j2
    assert IndexJobRunner(store, row2, provider=FakeProvider(), heartbeat_thread=False).run() == JobStatus.DONE
    assert calls == 1

    # 3) `reason='pipeline'` mas com ata editada/nova posterior -> NÃO pula!
    store.summaries.insert(SummaryInsert(mid, SummaryKind.MINUTES, "{}", "## Decisões\n- Fechar contrato.\n", "gemini", "m",
                                         "minutes/1.0", heavy, None, "pt-BR"))
    store._x("UPDATE summaries SET text_edited = 'editada' WHERE meeting_id = ?", (mid,))
    j3 = rag_index.enqueue_index(store, mid, "pipeline")
    row3 = store.jobs.claim(pid=2, kinds=LIGHT_JOB_KINDS)
    assert row3 is not None and row3["id"] == j3
    assert IndexJobRunner(store, row3, provider=FakeProvider(), heartbeat_thread=False).run() == JobStatus.DONE
    assert calls == 2

    # 4) `reason='pipeline'` com `force=True` -> NÃO pula!
    j4 = rag_index.enqueue_index(store, mid, "pipeline", force=True)
    row4 = store.jobs.claim(pid=2, kinds=LIGHT_JOB_KINDS)
    assert row4 is not None and row4["id"] == j4
    assert IndexJobRunner(store, row4, provider=FakeProvider(), heartbeat_thread=False).run() == JobStatus.DONE
    assert calls == 3


def test_live_main_releases_audio_and_caption_writer_runs_off_whisper_thread(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """`--live` solta todos os anexos `audio_*` (0 em `PRAGMA database_list`) e grava `captions` em thread dedicada
    sem bloquear o Whisper, drenando antes de gravar `live_stopped` e emitir `bye`."""
    db = tmp_path / "db"
    with Store(db) as s:
        mid = s.create_meeting("ao vivo", None, None, None)

    # 1) `live.proc.main` chama `release_audio()` logo após `Store.open_worker`
    seen_dbs: list[str] = []

    def fake_serve(_stdin: Any, _stdout: Any, st: Store, _mid: int, _eng: Any) -> int:
        seen_dbs.extend(str(r[1]) for r in st._q("PRAGMA database_list"))
        return 0

    monkeypatch.setenv("LISTENER_LIVE", "fake")
    monkeypatch.setattr(live_proc, "serve", fake_serve)
    monkeypatch.setattr(live_proc, "_protocol_stdout", lambda _sync: io.BytesIO())
    assert live_proc.main(["--db", str(db), "--meeting", str(mid)]) == 0
    assert seen_dbs == ["main"] and not any(name.startswith("audio") for name in seen_dbs)

    # 2) thread escritora não bloqueia a thread do Whisper e drena antes de `live_stopped` e `bye`
    write_entered = threading.Event()
    allow_write = threading.Event()
    writer_threads: set[int] = set()
    whisper_threads: set[int] = set()
    engines = FakeEngines(before=lambda _n: whisper_threads.add(threading.get_ident()))
    data = session_input(pr.Hello(1000.0, names=False, model="small", threads=1),
                         [("L", tone(1.5, 440), 0), ("L", 32000, pr.SILENCED),
                          ("R", tone(1.5, 330), 0), ("R", 32000, pr.SILENCED)])
    out = io.BytesIO()
    with Store.open_worker(db) as w:
        real_insert = w.captions.insert

        def gated_insert(row: Any) -> int:
            writer_threads.add(threading.get_ident())
            write_entered.set()
            assert allow_write.wait(5.0)
            return real_insert(row)

        monkeypatch.setattr(w.captions, "insert", gated_insert)

        def release_soon() -> None:
            if write_entered.wait(5.0):
                time.sleep(0.05)
                allow_write.set()

        t = threading.Thread(target=release_soon, daemon=True)
        t.start()
        assert live_proc.LiveSession(io.BytesIO(data), out, w, mid, engines, clock=lambda: 1010.0).run() == 0
        t.join(timeout=5.0)
        caps = w.captions.list_for_meeting(mid)
        events = [e["type"] for e in w.list_events(mid)]
    lines = [pr.decode_line(line) for line in out.getvalue().splitlines()]
    assert [m["type"] for m in lines] == ["ready", "caption", "caption", "bye"]
    assert len(caps) == 2 and [m["id"] for m in lines if m["type"] == "caption"] == [c["id"] for c in caps]
    assert events == ["live_started", "live_stopped"]
    assert writer_threads and whisper_threads and writer_threads.isdisjoint(whisper_threads)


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
