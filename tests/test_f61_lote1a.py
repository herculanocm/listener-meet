"""F6.1 Lote 6.1A (D-122): exclusão de reunião em `SearchFilters` (paridade SQL + vetores)."""
from __future__ import annotations

from listener.llm.fake import FakeProvider, bag_of_words
from listener.rag import filters as rag_filters
from listener.rag import index, search
from listener.rag.search import QueryVector
from listener.store import Store
from listener.store.segments import SegmentInsert
from tests.test_rag_index import MODEL, _meeting, _people, _pipeline_job
from tests.test_rag_index import _ready as _rag_ready


def _index_meeting(store: Store, title: str, date_iso: str, person_id: int, lines: list[tuple[int, int, str]],
                   *, with_vectors: bool = False) -> int:
    mid = store.create_meeting(title, None, None, None)
    store._x("UPDATE meetings SET started_at = ? WHERE id = ?", (f"{date_iso}T10:00:00.000-03:00", mid))
    store.finish_meeting(mid, (lines[-1][1] if lines else 10) * 1000)
    job = _pipeline_job(store, mid)
    store.segments.insert_segments([SegmentInsert(mid, job, "R", t0 * 1000, t1 * 1000, txt, "pyannote", "final", person_id=person_id)
                                    for t0, t1, txt in lines])
    index.sync_text(store, mid)
    if with_vectors:
        index.fill_vectors(store, mid, provider=FakeProvider())
    return mid


def test_exclude_meeting_ids_has_sql_and_vector_parity(store: Store) -> None:
    search.clear_caches()
    who = _people(store) | {"carla": store.people.create_person("Carla")}
    a, _ = _meeting(store, who, title="Reunião A")
    store._x("UPDATE meetings SET started_at = ? WHERE id = ?", ("2026-09-10T10:00:00.000-03:00", a))
    b = _index_meeting(store, "Reunião B", "2026-10-12", who["carla"],
                       [(0, 30, "Revisão do orçamento e cronograma de auditoria externa.")])
    c = _index_meeting(store, "Reunião C", "2026-10-20", who["ana"],
                       [(0, 30, "Auditoria do orçamento anual e contratos pendentes.")])
    _rag_ready(store)
    for mid in (a, b, c):
        index.sync_text(store, mid)
        index.fill_vectors(store, mid, provider=FakeProvider())

    view = search.signature_cache(store, MODEL).view(store)
    cases = [
        search.SearchFilters(exclude_meeting_ids=(a,)),
        search.SearchFilters(exclude_meeting_ids=(a, b)),
        search.SearchFilters(exclude_meeting_ids=(a, b, c)),
        search.SearchFilters(meeting_ids=(a, b), exclude_meeting_ids=(a,)),
        search.SearchFilters(person_ids=(who["ana"],), exclude_meeting_ids=(a,)),
        search.SearchFilters(date_from="2026-10-01", exclude_meeting_ids=(c,)),
    ]
    for f in cases:
        assert f.active
        mask = rag_filters.vector_mask(f, view.filter_data)
        assert mask is not None and mask.shape == view.vids.shape
        want = set(store.rag.chunk_ids_where(f).tolist()) & set(view.chunk_ids.tolist())
        assert set(view.chunk_ids[mask].tolist()) == want, f
        assert store.rag.any_chunk_where(f) == bool(len(store.rag.chunk_ids_where(f)))

    qv = QueryVector(bag_of_words("auditoria orçamento", 768), MODEL)
    res = search.search(store, "auditoria orçamento", search.SearchFilters(exclude_meeting_ids=(a,)), query_vector=qv)
    assert res.hybrid and res.hits and all(h.meeting_id != a for h in res.hits)
    assert {h.meeting_id for h in res.hits} <= {b, c}
    empty = search.search(store, "auditoria orçamento", search.SearchFilters(exclude_meeting_ids=(a, b, c)), query_vector=qv)
    assert empty.hits == () and empty.hybrid
