"""F6.26. Disponibilidade da base na pergunta, separada dos resultados e das citações."""

from __future__ import annotations

import sqlite3
from typing import Any

import pytest

from listener.llm.fake import FakeProvider
from listener.llm.types import LlmTask
from listener.model import ChatRole, JobKind, JobStatus
from listener.rag import coverage, index, search, trace
from listener.service import search_queue_api as api
from listener.service.runtime import ServiceRuntime
from listener.store.rag import SearchFilters
from tests.fake_platform import FakePlatform
from tests.test_rag_agent import ANA, Script, _ask, _provider, consult
from tests.test_rag_chat import _two_meetings
from tests.test_rag_index import MODEL, _meeting

ALL = ("SELECT reuniao_id FROM reunioes ORDER BY reuniao_id", (), "listar")


@pytest.fixture(autouse=True)
def fake_embeddings(monkeypatch):
    monkeypatch.setenv("LISTENER_LLM", "fake")
    search.clear_caches()
    yield
    search.clear_caches()


def test_two_series_count_meetings_before_reindex_and_keep_the_trace_on_reopen(store, monkeypatch, tmp_path):
    a, outside, who = _two_meetings(store)
    b, _ = _meeting(store, who)
    index.sync_text(store, b)
    empty = store.create_meeting("Sem falas", None, None, None)
    store.finish_meeting(empty, 1000)
    series = store.series.create("Obra")
    for mid in (a, b, empty):
        store.meetings.set_series(mid, series)
    store.meetings.set_series(outside, store.series.create("Outra"))
    job = store.jobs.enqueue(b, JobKind.INDEX)
    store.jobs.set_status(job, JobStatus.PAUSED)
    store.jobs.enqueue(b, JobKind.INDEX)
    store.jobs.enqueue(outside, JobKind.INDEX)
    store.jobs.enqueue(empty, JobKind.MEETING)
    _provider(
        monkeypatch, Script([consult(ALL, ANA, searches=(("auditoria", []),))], f"[R{a}] [R{a} 00:00] [R{b} 59:59] [R{outside}] [R999999]")
    )
    ans = _ask(store, SearchFilters(series_id=series))
    measured = ans.trace["cobertura"]
    assert measured == {
        "escopo": 3,
        "transcritas": 2,
        "indexadas": 2,
        "com_vetores": 1,
        "vetores_parciais": 0,
        "em_fila": 1,
        "citadas": 1,
        "modo": "hibrida",
        "sql": True,
        "busca_lexical": False,
        "modelo_vetores": MODEL,
        "parcial": True,
    }
    assert ans.trace["filtros"]["serie"] == series
    index.fill_vectors(store, b, provider=FakeProvider())
    index.sync_text(store, empty)
    assert store.rag.count_vectors(MODEL, b) > 0
    calls = store._q("SELECT id, cost_usd FROM llm_calls")
    rt = ServiceRuntime(store, FakePlatform(tmp_path / "plat"))
    try:
        saved = api.get_ask_thread(rt, ans.thread_id)["messages"][-1]
        assert saved["trace"] == ans.trace and saved["cost_usd"] == ans.cost_usd
        assert api.replay_ask_query(rt, {"sql": ALL[0], "series_id": series, "exclude_meeting_ids": [empty]})["rows"] == [[a], [b]]
        assert store._q("SELECT id, cost_usd FROM llm_calls") == calls
    finally:
        rt.shutdown()


def test_sql_counts_only_visible_meetings_and_links_and_never_requests_embeddings(store, monkeypatch):
    a, b, who = _two_meetings(store)
    day = "2026-12-20"
    store._x("UPDATE meetings SET started_at = ? WHERE id = ?", (day + "T19:00:00-03:00", a))
    c, _ = _meeting(store, who)
    d, _ = _meeting(store, who)
    store._x("UPDATE meetings SET started_at = ? WHERE id IN (?, ?)", (day + "T22:00:00-03:00", b, c))
    f = SearchFilters((who["ana"],), day, day, (a, b, c, d), (c,))
    _provider(monkeypatch, Script([consult(ALL)], f"[R{a}] [R{b}] [R{c}] [R{d}]"))
    before = len(store._q("SELECT id FROM llm_calls"))
    ans = _ask(store, f)
    assert len(store._q("SELECT id FROM llm_calls")) == before + 3
    assert trace.filters_of(ans.trace) == f
    assert ans.trace["cobertura"] == {
        "escopo": 1,
        "transcritas": 1,
        "indexadas": 1,
        "com_vetores": 1,
        "vetores_parciais": 0,
        "em_fila": 0,
        "citadas": 1,
        "modo": "sql",
        "sql": True,
        "busca_lexical": False,
        "modelo_vetores": MODEL,
        "parcial": False,
    }


def test_another_models_vectors_do_not_count_or_trigger_a_paid_search(store, monkeypatch):
    a, _, _ = _two_meetings(store)
    store.providers.update_provider("gemini", model="outro")
    _provider(monkeypatch, Script([consult(searches=(("auditoria", []),))], f"[R{a}]"))
    before = len(store._q("SELECT id FROM llm_calls"))
    cov = _ask(store, SearchFilters(meeting_ids=(a,))).trace["cobertura"]
    assert len(store._q("SELECT id FROM llm_calls")) == before + 3
    assert cov == {
        "escopo": 1,
        "transcritas": 1,
        "indexadas": 1,
        "com_vetores": 0,
        "vetores_parciais": 0,
        "em_fila": 0,
        "citadas": 1,
        "modo": "palavras",
        "sql": False,
        "busca_lexical": True,
        "modelo_vetores": "gemini/outro@768",
        "parcial": True,
    }


def test_search_cannot_widen_user_selection_and_an_empty_intersection_never_means_everyone(store, monkeypatch):
    a, b, _ = _two_meetings(store)
    fake = _provider(monkeypatch, Script([consult(searches=(("marketing", [b]), ("auditoria", [a, b])))], f"[R{a}] [R{b}]"))
    ans = _ask(store, SearchFilters(meeting_ids=(a,)))
    assert ans.trace["buscas"] == 1 and ans.trace["rodadas"][0]["itens"][0]["status"] == "nao_rodou"
    assert "Marketing digital" not in fake.calls(LlmTask.RAG_ANSWER)[0].messages[-1].text
    assert ans.trace["cobertura"]["citadas"] == 1 and ans.citations[1]["meeting_id"] is None


def test_one_aggregate_per_question_freezes_partial_vectors_before_answer(store, monkeypatch):
    a, _, _ = _two_meetings(store)
    store._x("UPDATE rag_vectors SET model = ? WHERE chunk_id = ?", ("outro", store.rag.list_chunks(a)[0]["id"]))
    agg = coverage._aggregate
    calls = []

    def counted(*args: Any) -> dict[str, int]:
        calls.append(1)
        return agg(*args)

    def change(n: int) -> None:
        if n == 2:
            store._x("UPDATE rag_vectors SET model = ? WHERE model = ?", (MODEL, "outro"))
            store.providers.update_provider("gemini", model="outro")

    monkeypatch.setattr(coverage, "_aggregate", counted)
    _provider(monkeypatch, Script([consult(ALL), consult(searches=(("auditoria", []),))], on_round=change))
    cov = _ask(store, SearchFilters(meeting_ids=(a,))).trace["cobertura"]
    assert calls == [1] and cov["modo"] == "hibrida" and cov["modelo_vetores"] == MODEL
    assert cov["com_vetores"] == cov["vetores_parciais"] == 1 and cov["parcial"]


def test_empty_scope_no_query_and_missing_measurement_are_distinct(store, monkeypatch):
    _two_meetings(store)
    _provider(monkeypatch, Script([]))
    cov = _ask(store, SearchFilters(meeting_ids=(999999,))).trace["cobertura"]
    assert cov["modo"] == "sem_consulta" and cov["escopo"] == 0 and not cov["parcial"]

    def busy(*args: Any) -> None:
        raise sqlite3.OperationalError("busy")

    monkeypatch.setattr(coverage, "_aggregate", busy)
    _provider(monkeypatch, Script([consult(ALL)]))
    ans = _ask(store)
    assert ans.message_id and "cobertura" not in ans.trace and ans.trace["linhas"] == 2
    assert store.chat.list_for_thread(ans.thread_id)[-1]["role"] == ChatRole.ASSISTANT


def test_meeting_added_between_rounds_stays_out_of_the_query_and_citations(store, monkeypatch):
    a, b, _ = _two_meetings(store)
    series = store.series.create("Primeira")
    store.meetings.set_series(a, series)

    def change(n: int) -> None:
        if n == 2:
            store.meetings.set_series(b, series)

    fake = _provider(monkeypatch, Script([consult(ALL), consult(searches=(("marketing", []),))], f"[R{b}]", on_round=change))
    ans = _ask(store, SearchFilters(series_id=series))
    assert "Marketing digital" not in fake.calls(LlmTask.RAG_ANSWER)[0].messages[-1].text
    assert ans.trace["cobertura"]["escopo"] == 1 and ans.citations[0]["meeting_id"] is None


@pytest.mark.parametrize("with_search", [False, True])
def test_unavailable_embedding_settings_keep_sql_lexical_search_and_exclusion_label(store, monkeypatch, with_search):
    a, b, _ = _two_meetings(store)
    original = store.providers.active_provider

    def busy(role: str = "llm") -> Any:
        if role == "embed":
            raise sqlite3.OperationalError("busy")
        return original(role)

    monkeypatch.setattr(store.providers, "active_provider", busy)
    _provider(monkeypatch, Script([consult(ALL, searches=(("auditoria", []),) if with_search else ())], f"[R{a}]"))
    ans = _ask(store, SearchFilters(exclude_meeting_ids=(b,)))
    assert ans.message_id and "cobertura" not in ans.trace and ans.trace["linhas"] == 1 and ans.linked == 1
    assert f"exceto reuniões {b}" in ans.text
    if with_search:
        item = ans.trace["rodadas"][0]["itens"][1]
        assert item["hibrida"] is False and item["trechos"] > 0
