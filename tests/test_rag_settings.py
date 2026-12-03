"""F5 L5: a estimativa do "reindexar" (trechos sem vetor do modelo ativo, tokens pelos caracteres ÷ 4, custo pela tabela,
minutos pelos lotes de 64 e pela latência medida ou 2 s) e o `--check` do G5 só leitura: o bloco `rag` por reunião, o
objeto geral no fim (cobertura, FTS, buscas fixas, U-027, custo por `llm_calls`) e o banco em v7 ("esquema anterior à F5")."""
from __future__ import annotations

import hashlib
import math

import pytest

from listener.__main__ import main
from listener.llm.fake import FakeProvider
from listener.llm.types import LlmTask
from listener.model import JobStatus, LlmCallStatus
from listener.rag import chat_global, chunker, index, search
from listener.store import Store
from listener.store.llm_calls import LlmCallInsert
from listener.store.schema import MAIN_SCHEMA_VERSION
from tests.test_main_check import _reports
from tests.test_rag_chat import QUESTION, _llm_ready
from tests.test_rag_index import MODEL, _meeting, _people, _pipeline_job, _ready
from tests.test_rag_search import _other_meeting


@pytest.fixture(autouse=True)
def fresh_caches():
    search.clear_caches()
    yield
    search.clear_caches()


def _two(store: Store, vectors_for_first: bool = False) -> tuple[int, int]:
    who = _people(store) | {"carla": store.people.create_person("Carla", role="Gerente")}
    a, _job = _meeting(store, who)
    b = _other_meeting(store, who)
    _ready(store)
    for mid in (a, b):
        index.sync_text(store, mid)
    if vectors_for_first:
        index.fill_vectors(store, a, provider=FakeProvider())
    return a, b


def _call(store: Store, latency_ms: int, strategy: str) -> None:
    store.llm_calls.insert(LlmCallInsert(None, None, str(LlmTask.RAG_EMBED), "gemini", "gemini-embedding-001", None, None, 10, 0, 0, 0,
                                         0.0, latency_ms, LlmCallStatus.OK, None, strategy), store_payloads=False)


def test_reindex_estimate_counts_tokens_cost_and_minutes(store):
    a, b = _two(store)
    est = index.reindex_estimate(store)
    chars = 0
    for mid in (a, b):
        date = str(store.get_meeting(mid)["started_at"])[:10]
        chars += sum(len(chunker.embed_input(str(c["kind"]), str(c["title"]), date, str(c["text"]))) for c in store.rag.list_chunks(mid))
    assert (est.model_key, est.ready, est.chunks, est.meetings, est.without_chunks) == (MODEL, True, store.rag.count_chunks(), 2, 0)
    assert est.tokens == math.ceil(chars / 4) and est.cost_usd == round(est.tokens * 0.15 / 1_000_000, 6)    # gemini-embedding-001
    assert (est.batches, est.seconds, est.measured) == (2, 4.0, False)                     # um lote por reunião, 2 s cada
    text = est.text()
    assert f"{est.chunks} trechos sem vetor em 2 reuniões" in text and "tokens" in text and "US$" in text and "2 s por lote" in text
    _call(store, 3000, "batch:5")
    _call(store, 100, "query")                                                            # o vetor da consulta não entra na média
    assert (index.reindex_estimate(store).seconds, index.reindex_estimate(store).measured) == (6.0, True)
    index.fill_vectors(store, a, provider=FakeProvider())
    after = index.reindex_estimate(store)
    assert (after.chunks, after.meetings) == (store.rag.count_chunks(b), 1)
    empty = store.create_meeting("sem trechos", None, None, None)
    store.finish_meeting(empty, 1000)
    _pipeline_job(store, empty)
    assert "1 reunião ainda sem trechos" in index.reindex_estimate(store).text()
    store.providers.update_provider("gemini", api_key="")
    blocked = index.reindex_estimate(store)
    assert not blocked.ready and "sem chave" in blocked.reason and blocked.model_key == MODEL


def _contents(db) -> dict[str, str]:
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in db.iterdir()
            if p.name.endswith((".db", ".db-wal")) and p.stat().st_size}


def test_check_reports_the_g5_rag_blocks_readonly(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("LISTENER_LLM", "fake")
    db = tmp_path / "db"
    with Store(db) as store:
        a, b = _two(store, vectors_for_first=True)
        _llm_ready(store)
        for mid, status, info in ((a, JobStatus.DONE, {"chunks": 5, "vectors": 5, "note": ""}),
                                  (b, JobStatus.DONE, {"chunks": 4, "vectors": 0, "note": "4 trechos sem vetor: sem rede (x)"})):
            job = store.jobs.enqueue_index(mid, "pipeline")
            store.jobs.claim(pid=1, kinds=("index",))
            store.jobs.finish(job, status, timings={"index": info})
        first = chat_global.run_global_chat(store, None, QUESTION)
        second = chat_global.run_global_chat(store, first.thread_id, "e o prazo?")
        chat_global.rate_answer(store, first.message_id, 1)
        chat_global.rate_answer(store, second.message_id, 0)
        n_b, total = store.rag.count_chunks(b), store.rag.count_chunks()
        cited = {c["meeting_id"] for ans in (first, second) for c in ans.citations if c.get("meeting_id") is not None}
    before = _contents(db)
    assert main(["--check", str(db)]) == 0
    out = _reports(capsys.readouterr().out)
    by_meeting = {r["meeting"]: r for r in out if "meeting" in r}
    ra, rb = by_meeting[a]["rag"], by_meeting[b]["rag"]
    assert ra["chunks_total"] == 5 and ra["chunks"]["transcricao"] == 4 and ra["vectors"] == {MODEL: 5} and ra["missing_active"] == 0
    assert ra["active_model"] == MODEL and ra["last_index"]["status"] == "concluído" and ra["last_index"]["reason"] == "pipeline"
    assert rb["missing_active"] == n_b and rb["vectors"] == {} and rb["last_index"]["note"].startswith("4 trechos sem vetor: sem rede")
    overall = out[-1]["rag"]
    assert overall["schema"] == MAIN_SCHEMA_VERSION and overall["embedder"]["ready"]          # R-01 da F5.21: a constante, não o número
    assert overall["meetings"] == {"processed": 2, "indexed": 2, "pct": 100.0}
    assert overall["fts"] == {"docsize": total, "chunks": total, "ok": True} and overall["vectors"]["active"] == 5
    assert overall["vectors"]["missing_active"] == n_b and overall["vectors"]["by_model"] == {MODEL: 5}
    assert [p["query"] for p in overall["fts_probes"]] == ["reunião", "orçamento", "prazo", "decisão", "próximos passos"]
    assert all(p["ms"] >= 0 for p in overall["fts_probes"]) and overall["gate"]["fts_ms"]["ok"] is None   # menos de 50 reuniões
    u027 = overall["u027"]
    assert (u027["answers"], u027["rated"], u027["correct"], u027["pct"], u027["ok"]) == (2, 2, 1, 50.0, None)   # menos de 10
    assert u027["meetings_cited"] == len(cited) >= 1
    costs = overall["costs"]
    assert costs["chat"]["calls"] == 2 and costs["query"]["calls"] >= 1 and costs["total_usd"] == pytest.approx(
        costs["chat"]["usd"] + costs["query"]["usd"] + costs.get("index", {"usd": 0.0})["usd"])
    assert _contents(db) == before                                                        # --check não escreve nada


def test_check_on_a_v7_database_says_the_schema_is_before_f5(tmp_path, capsys):
    db = tmp_path / "db"
    with Store(db) as store:
        mid = store.create_meeting("antiga", None, None, None)
        store.finish_meeting(mid, 1000)
        with store.transaction() as c:
            c.execute("DELETE FROM schema_migrations WHERE version >= 8")             # F5.10: e a v9
            c.execute("PRAGMA user_version = 7")
    assert main(["--check", str(db)]) == 0
    out = _reports(capsys.readouterr().out)
    assert out[0]["meeting"] == mid and out[0]["rag"] == {"error": "esquema anterior à F5"}
    assert out[-1] == {"rag": {"error": "esquema anterior à F5"}}
