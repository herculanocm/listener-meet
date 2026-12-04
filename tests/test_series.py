"""Testes unitários e de integração da F6.11: migração v14, CRUD de séries, briefing, reconciliação, busca e sandbox."""
from __future__ import annotations

import json
import logging
import sqlite3
from pathlib import Path

import numpy as np
import pytest

from listener.llm.briefing import build_briefing, collect_recent_terms
from listener.model import ActionStatus, Attribution, ClusterStatus, JobStatus, MeetingStatus, SegmentSource, SummaryKind, SummaryStatus
from listener.pipeline import action_reconcile, cooccurrence
from listener.rag import dictionary, filters as rag_filters, index as rag_index, search as rag_search, semantic, trace
from listener.store import Store
from listener.store import core as store_core
from listener.store import downgrade as down
from listener.store.actions import ActionInsert
from listener.store.rag import ChunkInsert, SearchFilters, VectorInsert
from listener.store.schema import MAIN_MIGRATIONS, MAIN_SCHEMA_VERSION
from listener.store.segments import ClusterInsert, SegmentInsert
from listener.store.series import SeriesNameConflictError
from listener.store.summaries import SummaryInsert


@pytest.fixture
def store(tmp_path: Path):
    s = Store(tmp_path)
    yield s
    s.close()


def _seed_indexed_meeting(store: Store, title: str, text: str, *, series_id: int | None = None) -> int:
    mid = store.create_meeting(title, "teams", None, None, series_id=series_id)
    store.finish_meeting(mid, 60_000, MeetingStatus.PROCESSED)
    jid = store.jobs.enqueue(mid)
    store.core.execute("UPDATE processing_jobs SET status = ? WHERE id = ?", (str(JobStatus.DONE), jid))
    store.segments.insert_segments([
        SegmentInsert(mid, jid, "L", 0, 5000, text, str(Attribution.CHANNEL),
                      str(SegmentSource.FINAL), None, None, None, None, None, None),
    ])
    cids = store.rag.insert_chunks([
        ChunkInsert(mid, "transcricao", 0, 5000, None, None, title, "Eu", (), text, f"h{mid}", jid),
    ])
    vec = np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32)
    store.rag.insert_vectors("local/fake@4", 4, [VectorInsert(cids[0], f"h{mid}", vec.tobytes(), b"\xff")])
    return mid


def test_v14_migration_on_delete_set_null_and_downgrade_reupgrade(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(store_core, "MAIN_MIGRATIONS", MAIN_MIGRATIONS[:13])
    monkeypatch.setattr(store_core, "MAIN_SCHEMA_VERSION", 13)
    with Store(tmp_path) as old:
        m_old = old.create_meeting("Reunião v13", None, None, None)
        assert old.schema_version() == 13
    monkeypatch.undo()

    with Store(tmp_path) as s:
        assert s.schema_version() == MAIN_SCHEMA_VERSION
        with caplog.at_level(logging.DEBUG, logger="listener"):
            sid = s.series.create("Projeto Café Secreto", description="Descrição sigilosa", glossary="Alpha, Beta",
                                  default_participants="Ana, Bia", minutes_template="tecnica")
        assert "Café Secreto" not in caplog.text and "sigilosa" not in caplog.text
        with pytest.raises(SeriesNameConflictError):
            s.series.create("projeto café secreto")
        assert s.meetings.set_series(m_old, sid) is True
        m_new = s.create_meeting("Nova da Série", "teams", None, None, series_id=sid)
        assert s.series.get(sid)["meetings_count"] == 2 and s.series.meeting_ids(sid) == [m_new, m_old]
        revs = s._q("SELECT before, after FROM revisions WHERE entity = 'meeting' AND field = 'series_id' AND entity_id = ?", (m_old,))
        assert [tuple(r) for r in revs] == [(None, str(sid))]

        # excluir série preserva reuniões com series_id=None (CP3)
        deleted, unlinked = s.series.delete(sid)
        assert deleted is True and set(unlinked) == {m_old, m_new}
        assert s.get_meeting(m_old)["series_id"] is None and s.get_meeting(m_new)["series_id"] is None

        # cria série ativa vinculada para provar downgrade v14 -> v13 com FK ativa e re-upgrade
        sid_active = s.series.create("Série Ativa")
        s.meetings.set_series(m_old, sid_active)

    assert down.downgrade(tmp_path, 13) == list(range(MAIN_SCHEMA_VERSION, 13, -1))
    with sqlite3.connect(tmp_path / "listener.db") as conn:
        cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(meetings)")}
        tables = {str(r[0]) for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert "series_id" not in cols and "series" not in tables
        assert conn.execute("SELECT COUNT(*) FROM meetings").fetchone()[0] == 2
    with Store(tmp_path) as reopened:
        assert reopened.schema_version() == MAIN_SCHEMA_VERSION and reopened.series.list_all() == []


def test_series_briefing_glossary_reconcile_and_cooccurrence(store: Store) -> None:
    ana = store.people.create_person("Ana")
    bia = store.people.create_person("Bia")
    sid = store.series.create("Arquitetura Core", glossary="WAL, PyAV")
    other_sid = store.series.create("Outro Projeto")
    m1 = store.create_meeting("Sprint 1", "teams", None, "Ana", glossary="SQLite", series_id=sid)
    m2 = store.create_meeting("Sprint Outro", "teams", None, "Bia", series_id=other_sid)
    m_cur = store.create_meeting("Sprint 2", "teams", None, None, series_id=sid)
    for mid, pid in ((m1, ana), (m2, bia)):
        store.finish_meeting(mid, 60_000, MeetingStatus.PROCESSED)
        jid = store.jobs.enqueue(mid)
        store.core.execute("UPDATE processing_jobs SET status = ? WHERE id = ?", (str(JobStatus.DONE), jid))
        store.segments.insert_clusters([
            ClusterInsert(mid, jid, "R", "SPK_0", 5000, None, "fake", ClusterStatus.CONFIRMED, pid, 0.9, 0.3),
        ])
        sum_id = store.summaries.insert(SummaryInsert(
            mid, SummaryKind.MINUTES,
            json.dumps({"open_points": [{"text": f"Pendência {mid}"}], "decisions": [{"text": f"Decisão {mid}"}]}),
            "ata", "fake", "fake", "minutes/2.2", jid, None, "pt", SummaryStatus.CURRENT,
        ))
        store.actions.insert_many([
            ActionInsert(mid, sum_id, f"Entregar relatório {mid}", "Ana" if mid == m1 else "Bia", pid,
                         "2026-01-01", 1000, None, jid, ActionStatus.OPEN),
        ])

    br = build_briefing(store, [], series_id=sid)
    assert br is not None
    assert [a.text for a in br.overdue_actions] == [f"Entregar relatório {m1}"]
    assert [p.text for p in br.open_points] == [f"Pendência {m1}"]
    terms = collect_recent_terms(store, [], series_id=sid)
    assert "WAL" in terms and "PyAV" in terms and "SQLite" in terms
    open_refs = action_reconcile.load_open_actions(store, m_cur, [], series_id=sid)
    assert [r.text for r in open_refs] == [f"Entregar relatório {m1}"]

    cands: list[tuple[int, str]] = [(ana, "Ana"), (bia, "Bia")]
    ranked, scores = cooccurrence.rank_candidates(
        store, cands, [], get_id=lambda p: p[0], get_name=lambda p: p[1], exclude_meeting_id=m_cur, series_id=sid,
    )
    assert scores.get(ana, 0) == 1 and scores.get(bia, 0) == 0 and ranked[0][0] == ana


def test_series_hybrid_search_vector_parity_and_cache_invalidation(store: Store) -> None:
    sid_a = store.series.create("Projeto Alpha", description="Migração de banco")
    sid_empty = store.series.create("Série Vazia")
    m_a = _seed_indexed_meeting(store, "Alpha 1", "orçamento aprovado para alpha", series_id=sid_a)
    m_b = _seed_indexed_meeting(store, "Avulsa", "orçamento aprovado para avulsa")
    store.rag.set_model("local/fake@4", 4, np.zeros(4, np.float32), 2)

    cache = rag_search.SignatureCache("local/fake@4")
    status = rag_index.EmbedderStatus(True, "", "local/fake@4", "local")
    qv = rag_search.QueryVector(np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32), "local/fake@4", "")
    view = cache.view(store)
    for flt in (SearchFilters(series_id=sid_a), SearchFilters(series_id=sid_empty)):
        sql_ids = set(store.rag.chunk_ids_where(flt).tolist())
        mask = rag_filters.vector_mask(flt, view.filter_data)
        assert mask is not None and sql_ids == set(view.chunk_ids[mask].tolist())

    res_a = rag_search.search(store, "orçamento", SearchFilters(series_id=sid_a), query_vector=qv, cache=cache, status=status)
    assert res_a.hybrid and {h.meeting_id for h in res_a.hits} == {m_a}
    res_empty = rag_search.search(store, "orçamento", SearchFilters(series_id=sid_empty), query_vector=qv, cache=cache, status=status)
    assert res_empty.hits == ()

    # set_series e series.delete invalidam o SignatureCache via bump_vector_version
    loads_before = cache.full_loads
    assert store.meetings.set_series(m_b, sid_a) is True
    res_both = rag_search.search(store, "orçamento", SearchFilters(series_id=sid_a), query_vector=qv, cache=cache, status=status)
    assert cache.full_loads > loads_before and {h.meeting_id for h in res_both.hits} == {m_a, m_b}

    loads_mid = cache.full_loads
    store.series.delete(sid_a)
    res_gone = rag_search.search(store, "orçamento", SearchFilters(series_id=sid_a), query_vector=qv, cache=cache, status=status)
    assert cache.full_loads > loads_mid and res_gone.hits == ()


def test_series_semantic_sandbox_dictionary_and_trace(store: Store) -> None:
    sid_a = store.series.create("Projeto Alpha", description="Migração de banco")
    sid_empty = store.series.create("Série Vazia")
    m_a = _seed_indexed_meeting(store, "Alpha 1", "orçamento alpha", series_id=sid_a)
    _seed_indexed_meeting(store, "Avulsa", "orçamento avulsa")

    fp1 = semantic.fingerprint(store)
    store.series.update(sid_a, name="Projeto Alpha v2")
    assert semantic.fingerprint(store) != fp1

    with semantic.open_sandbox(store, SearchFilters(series_id=sid_a)) as box:
        assert box.run("SELECT reuniao_id, serie_id, serie FROM reunioes ORDER BY reuniao_id", max_rows=50, timeout_s=3.0).rows == (
            (m_a, sid_a, "Projeto Alpha v2"),
        )
        assert box.run("SELECT serie_id, nome FROM series WHERE serie_id = ?", [str(sid_a)], max_rows=50, timeout_s=3.0).rows == (
            (sid_a, "Projeto Alpha v2"),
        )
        assert box.run("SELECT * FROM main.series", max_rows=50, timeout_s=3.0).error is not None
    with semantic.open_sandbox(store, SearchFilters(series_id=sid_empty)) as box:
        assert box.run("SELECT reuniao_id FROM reunioes", max_rows=50, timeout_s=3.0).rows == ()

    assert "series" in dictionary.DENIED and len(dictionary.render()) < 16_000
    steps = trace.build([], "resposta", 10.0, 0.0, False, SearchFilters(series_id=sid_a), "série Alpha", "fake")
    assert trace.filters_of(steps) == SearchFilters(series_id=sid_a)
