"""F6.1 Lote 6.1A (D-122): exclusão de reunião em `SearchFilters` (SQL + vetores), micro-RAG local ao vivo (FTS-only),
dossiê vivo com `extra_person_ids` e `decisions`/`open_points` sem `email`/`notes`, recálculo assíncrono do dossiê em
`SuggestHost.on_caption` com guarda contra corridas, e "Me situar" (`SuggestMode.ORIENT`) sem buraco com amostragem
distribuída."""
from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any

import pytest

from listener.llm import prompts, suggest_memory
from listener.llm.fake import FakeProvider, bag_of_words
from listener.llm.prompts.common import Line, MeetingCtx, Person
from listener.llm.prompts.suggest import SuggestCtx
from listener.llm.suggest_compact import compact
from listener.llm.suggest_ctx import MAX_ANCHOR_CHARS, ORIENT_MAX_CHARS, Window, orient_sample, window
from listener.llm.suggest_dossier import DOSSIER_MAX_CHARS, dossier_text
from listener.llm.suggest_memory import extract_query, retrieve_memory
from listener.llm.suggest_task import Outcome, run_suggest
from listener.model import ActionStatus, SuggestMode, SummaryKind, SummaryStatus
from listener.rag import filters as rag_filters
from listener.rag import index, search
from listener.rag.search import QueryVector
from listener.store import Store
from listener.store.actions import ActionInsert
from listener.store.segments import SegmentInsert
from listener.store.summaries import SummaryInsert
from tests.test_live_partial import _caption, _ready
from tests.test_rag_index import MODEL, _meeting, _people, _pipeline_job
from tests.test_rag_index import _ready as _rag_ready
from tests.test_suggest_store import suggestion

MIN = 60_000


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


# ---------------------------------------------------------------- 1. exclude_meeting_ids (SQL + vetores)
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


# ---------------------------------------------------------------- 2. Micro-RAG local ao vivo
def test_extract_query_filters_stopwords_and_preserves_nudge_and_recent_captions() -> None:
    captions = [
        {"text": "Bom dia, tudo bem por aqui?"},
        {"text": "Falamos sobre servidor antigo e infraestrutura legada."},
        {"text": "Agora precisamos decidir o cronograma da auditoria fiscal de novembro."},
    ]
    q = extract_query(captions, nudge="perguntar sobre contrato acme", goal="fechar renovação", max_terms=8)
    terms = q.split()
    assert len(terms) == 8
    assert terms[:3] == ["perguntar", "contrato", "acme"]
    assert "cronograma" in terms and "auditoria" in terms
    assert all(len(t) >= 3 for t in terms)
    assert "sobre" not in terms and "bom" not in terms and "dia" not in terms
    assert len(extract_query(captions, nudge="perguntar sobre contrato acme", max_terms=4).split()) == 4
    assert extract_query([{"text": "ok sim não de a e o"}], nudge="", goal="") == ""


def test_retrieve_memory_is_fts_only_excludes_current_and_survives_fts_errors(store: Store, monkeypatch: Any, caplog: Any) -> None:
    ana = store.people.create_person("Ana Souza", role="CFO")
    old_id = _index_meeting(store, "Revisão ACME", "2026-10-15", ana,
                            [(0, 40, "Fechamos o reajuste contratual da ACME em quatro por cento com carência de noventa dias.")])
    cur_id = _index_meeting(store, "Reunião Atual", "2026-11-20", ana,
                            [(0, 40, "Estamos revisando o contrato da ACME e a carência hoje.")])

    def _forbid_embed(*_a: Any, **_kw: Any) -> Any:
        raise AssertionError("micro-RAG local nunca deve chamar embed_query nem rede")

    monkeypatch.setattr(search, "embed_query", _forbid_embed)
    captions = [{"text": "Qual foi a carência combinada no contrato da ACME?"}]
    mem = retrieve_memory(store, cur_id, captions, nudge="contrato acme", max_items=3, max_chars=900)
    assert mem is not None
    assert f"- [R{old_id} 15/10/2026]" in mem
    assert f"[R{cur_id} " not in mem
    assert "quatro por cento" in mem and len(mem) <= 900
    assert store.llm_calls.list_for_meeting(cur_id) == [] and store._q("SELECT id FROM llm_calls") == []

    short = retrieve_memory(store, cur_id, captions, nudge="contrato acme", max_items=1, max_chars=70)
    assert short is not None and len(short) <= 70 and short.startswith(f"- [R{old_id} 15/10/2026]")

    def _broken_fts(*_a: Any, **_kw: Any) -> Any:
        raise sqlite3.OperationalError("fts5 broken with SEGREDO_QUERY")

    monkeypatch.setattr(suggest_memory, "search", _broken_fts)
    with caplog.at_level("DEBUG", logger="listener"):
        assert retrieve_memory(store, cur_id, captions, nudge="SEGREDO_QUERY") is None
    assert "SEGREDO_QUERY" not in caplog.text


def test_suggest_prompt_and_run_suggest_inject_memory_and_keep_none_byte_identical(store: Store) -> None:
    meeting_ctx = MeetingCtx("Orçamento", "2026-11-08", "Ana", (Person(7, "Ana Souza", "CFO", "ACME"),), (), "pt-BR")
    me = Person(1, "Carla", "CTO", "Beta")
    lines = (Line(41, 65_000, "Ana Souza — CFO", "O corte é de oito por cento."),)
    base = SuggestCtx(meeting_ctx, me, SuggestMode.SPEAK, 3, "fechar o corte", "- Ação aberta: x", "Prefere perguntas.",
                      None, None, lines, (), "mais curta")
    with_none = prompts.suggest.build(base)
    assert "Memória de reuniões anteriores" not in with_none[1].text
    with_mem = prompts.suggest.build(SuggestCtx(meeting_ctx, me, SuggestMode.SPEAK, 3, "fechar o corte", "- Ação aberta: x",
                                                "Prefere perguntas.", None, None, lines, (), "mais curta",
                                                memory="- [R9 15/10/2026] Reajuste de 4%."))
    assert with_mem[0] == with_none[0]
    assert "Memória de reuniões anteriores (use só se ajudar):\n- [R9 15/10/2026] Reajuste de 4%." in with_mem[1].text

    store.upsert_me("Carla", role="CTO")
    _ready(store)
    ana = store.people.create_person("Ana Souza", role="CFO")
    old_id = _index_meeting(store, "Contrato ACME", "2026-10-15", ana,
                            [(0, 30, "O teto da renovação ACME ficou definido em cem mil reais.")])
    cur_id = store.create_meeting("Alinhamento", None, None, "Ana", goal="fechar renovação ACME")
    _caption(store, cur_id, 1000, "Precisamos confirmar o teto da renovação ACME hoje.")
    fake = FakeProvider()
    res = run_suggest(store, cur_id, mode=SuggestMode.SPEAK, t_ms=10_000, provider=fake)
    assert res.outcome == Outcome.DONE
    sent = fake.requests[-1].messages[1].text
    assert f"Memória de reuniões anteriores (use só se ajudar):\n- [R{old_id} 15/10/2026]" in sent


# ---------------------------------------------------------------- 3. Dossiê vivo + SuggestHost.on_caption
def test_dossier_combines_extra_people_and_recent_minutes_without_email_or_notes(store: Store) -> None:
    me = store.upsert_me("Carla", email="carla-secreto@corp.test", role="CTO")
    ana = store.people.create_person("Ana Souza", email="ana-secreto@corp.test", role="CFO", notes="NOTA_PRIVADA_ANA")
    bruno = store.people.create_person("Bruno Lima", email="bruno-secreto@corp.test", role="VP", notes="NOTA_PRIVADA_BRUNO")

    m1 = store.create_meeting("Comitê Outubro", None, None, None, expected_people_json=json.dumps([ana]))
    store._x("UPDATE meetings SET started_at = ? WHERE id = ?", ("2026-10-10T10:00:00.000-03:00", m1))
    m1_data = {
        "decisions": [{"text": "Aprovar verba de dados"}, {"text": "Postergar migração ERP"}],
        "open_points": [{"text": "Definir SLA do fornecedor"}, {"text": "Confirmar janela de deploy"}],
    }
    store.summaries.insert(SummaryInsert(m1, SummaryKind.MINUTES, json.dumps({"decisions": [{"text": "Decisão superada"}]}),
                                         "## Old", "fake", "m", "minutes/2.0", None, None, "pt-BR", SummaryStatus.SUPERSEDED))
    sid1 = store.summaries.insert(SummaryInsert(m1, SummaryKind.MINUTES, json.dumps(m1_data), "## Ata 1", "fake", "m",
                                                "minutes/2.0", None, None, "pt-BR"))
    store.actions.insert_many([
        ActionInsert(m1, sid1, "enviar orçamento", None, ana, "2026-11-01", 1000, None, None),
        ActionInsert(m1, sid1, "revisar cláusula", None, me, None, 2000, None, None),
    ])

    m2 = store.create_meeting("Sync Bruno", None, None, None, expected_people_json=json.dumps([bruno]))
    store._x("UPDATE meetings SET started_at = ? WHERE id = ?", ("2026-10-20T10:00:00.000-03:00", m2))
    m2_data = {
        "decisions": [{"text": "Congelar escopo do Q4"}, {"text": "Contratar consultoria extra"}],
        "open_points": [{"text": "Validar orçamento de nuvem"}, {"text": "Escolher líder técnico"}],
    }
    sid2 = store.summaries.insert(SummaryInsert(m2, SummaryKind.MINUTES, json.dumps(m2_data), "## Ata 2", "fake", "m",
                                                "minutes/2.0", None, None, "pt-BR"))
    store.actions.insert_many([
        ActionInsert(m2, sid2, "aprovar arquitetura", None, bruno, "2026-11-05", 1000, None, None),
        ActionInsert(m2, sid2, "tarefa encerrada", None, bruno, None, 2000, None, None, ActionStatus.DONE),
    ])

    cur = store.create_meeting("Atual", None, None, None, expected_people_json=json.dumps([ana]))
    store.summaries.insert(SummaryInsert(cur, SummaryKind.MINUTES,
                                         json.dumps({"decisions": [{"text": "DECISAO_REUNIAO_ATUAL"}]}),
                                         "## Atual", "fake", "m", "minutes/2.0", None, None, "pt-BR"))

    text = dossier_text(store, cur, extra_person_ids=(ana, bruno, bruno))
    assert len(text) <= DOSSIER_MAX_CHARS
    assert "enviar orçamento" in text and "revisar cláusula" in text and "aprovar arquitetura" in text
    assert "tarefa encerrada" not in text
    assert text.count("- Decisão recente:") == 3 and text.count("- Ponto em aberto:") == 3
    assert "Congelar escopo do Q4" in text and "Validar orçamento de nuvem" in text
    assert "Decisão superada" not in text and "DECISAO_REUNIAO_ATUAL" not in text
    for secret in ("ana-secreto@corp.test", "bruno-secreto@corp.test", "carla-secreto@corp.test",
                   "NOTA_PRIVADA_ANA", "NOTA_PRIVADA_BRUNO"):
        assert secret not in text


def test_suggest_host_rebuilds_dossier_on_new_speaker_and_guards_race(qtbot: Any, store: Store, platform: Any,
                                                                      monkeypatch: Any) -> None:
    pytest.importorskip("PySide6")
    from listener.ui import suggest_host
    from tests.test_suggest_host import _bare

    bruno = store.people.create_person("Bruno Lima", role="VP")
    clara, davi = store.people.create_person("Clara Melo"), store.people.create_person("Davi")
    old = store.create_meeting("Reunião Bruno", None, None, None, expected_people_json=json.dumps([bruno]))
    sid = store.summaries.insert(SummaryInsert(old, SummaryKind.MINUTES,
                                               json.dumps({"decisions": [{"text": "Fechar escopo com Bruno"}]}),
                                               "## Ata", "fake", "m", "minutes/2.0", None, None, "pt-BR"))
    store.actions.insert_many([ActionInsert(old, sid, "trazer proposta comercial", None, bruno, None, 1000, None, None)])

    host, _notices = _bare(qtbot, store, platform, monkeypatch)
    qtbot.waitUntil(lambda: host.dossier_task is None, timeout=3000)
    assert host.dossier is None
    host.on_caption({"id": 10, "channel": "R", "person_id": bruno, "text": "Oi pessoal.", "t_end_ms": 5000})
    assert bruno in host._dossier_people
    qtbot.waitUntil(lambda: host.dossier_task is None and host.dossier is not None, timeout=3000)
    assert "trazer proposta comercial" in (host.dossier or "") and "Fechar escopo com Bruno" in (host.dossier or "")

    gate, started = threading.Event(), threading.Event()
    calls: list[tuple[int, ...]] = []
    real_dossier = suggest_host.dossier_text

    def gated(store_: Store, mid_: int, *, extra_person_ids: tuple[int, ...] = ()) -> str:
        calls.append(tuple(extra_person_ids))
        if len(calls) == 1:
            started.set()
            gate.wait(2.0)
        return real_dossier(store_, mid_, extra_person_ids=extra_person_ids)

    monkeypatch.setattr(suggest_host, "dossier_text", gated)
    host.on_caption({"id": 11, "channel": "R", "person_id": clara, "text": "Cheguei.", "t_end_ms": 6000})
    assert started.wait(2.0) and host.dossier_task is not None
    host.on_caption({"id": 12, "channel": "R", "person_id": davi, "text": "Também.", "t_end_ms": 7000})
    assert host._dossier_pending is True
    gate.set()
    qtbot.waitUntil(lambda: host.dossier_task is None and len(calls) == 2, timeout=3000)
    assert calls == [tuple(sorted((bruno, clara))), tuple(sorted((bruno, clara, davi)))] and not host._dossier_pending
    host.teardown()
    host.on_caption({"id": 13, "channel": "R", "person_id": 9999, "text": "Depois de fechar.", "t_end_ms": 8000})
    assert 9999 not in host._dossier_people and host.dossier_task is None


# ---------------------------------------------------------------- 4. "Me situar" sem buraco
def test_orient_window_covers_from_zero_without_partial_and_closes_partial_gap(store: Store) -> None:
    mid = store.create_meeting("Longa", None, None, None)
    # Sem parcial e > window_min: SPEAK corta nos últimos 15 min, ORIENT cobre desde 0
    assert window(store, mid, 30 * MIN, 8, mode=SuggestMode.SPEAK) == Window(15 * MIN, True, MAX_ANCHOR_CHARS)
    assert window(store, mid, 30 * MIN, 8, mode=SuggestMode.ORIENT) == Window(0, True, ORIENT_MAX_CHARS)

    # Com parcial só até 10 min e agora em 30 min: ORIENT fecha o buraco (10..15 min)
    store.summaries.insert(SummaryInsert(mid, SummaryKind.PARTIAL,
                                         json.dumps({"summary": "Até 10 min", "decisions": [], "actions": [], "last_caption_id": 5}),
                                         "## Parcial", "fake", "m", "partial/2.0", None, None, "pt-BR", t_until_ms=10 * MIN))
    assert window(store, mid, 30 * MIN, 8, mode=SuggestMode.ORIENT) == Window(10 * MIN, True, ORIENT_MAX_CHARS)

    # Com parcial cobrindo até 20 min: não há buraco, volta à janela normal
    store.summaries.insert(SummaryInsert(mid, SummaryKind.PARTIAL,
                                         json.dumps({"summary": "Até 20 min", "decisions": [], "actions": [], "last_caption_id": 15}),
                                         "## Parcial", "fake", "m", "partial/2.0", None, None, "pt-BR", t_until_ms=20 * MIN))
    assert window(store, mid, 30 * MIN, 8, mode=SuggestMode.ORIENT) == Window(15 * MIN, True, MAX_ANCHOR_CHARS)

    # Sem parcial mas com sugestão recente cobrindo o intervalo: não re-lê desde 0
    mid2 = store.create_meeting("Recente", None, None, None)
    suggestion(store, mid2, 20 * MIN, anchored=True, t_until_ms=20 * MIN)
    assert window(store, mid2, 24 * MIN, 8, mode=SuggestMode.ORIENT).t_from_ms == 20 * MIN


def test_orient_sample_preserves_beginning_middle_and_end_within_budget(store: Store) -> None:
    rows = [{"id": i + 1, "t_start_ms": i * 30_000, "t_end_ms": i * 30_000 + 5_000, "channel": "R",
             "label": f"Falante {i % 3}", "text": f"Fala_{i:02d}_" + ("x" * 180)} for i in range(60)]
    comp = compact(rows, "Eu")
    assert comp.input_chars > 10_000
    sampled = orient_sample(comp, 3_000)
    assert sampled.input_chars <= 3_000
    texts = [ln.text for ln in sampled.lines]
    times = [ln.t_start_ms for ln in sampled.lines]
    assert times == sorted(times)
    assert any("Fala_00_" in t for t in texts)                      # início preservado
    assert any("Fala_59_" in t for t in texts)                      # final recente preservado
    assert any(f"Fala_{k:02d}_" in t for k in range(15, 45) for t in texts)   # fatias distribuídas do meio
    assert sampled.ids == frozenset(i for g in sampled.line_ids for i in g)

    # Ponta a ponta em run_suggest(ORIENT) aos 30 min sem parcial: início, meio e fim chegam ao prompt
    store.upsert_me("Carla", role="CTO")
    _ready(store)
    mid = store.create_meeting("Reunião longa", None, None, "Ana")
    for i in range(80):
        _caption(store, mid, i * 22_000, f"Marco_{i:02d} " + ("palavra " * 28), label=f"Pessoa {i % 2}")
    fake = FakeProvider()
    res = run_suggest(store, mid, mode=SuggestMode.ORIENT, t_ms=30 * MIN, provider=fake)
    assert res.outcome == Outcome.DONE
    prompt_text = fake.requests[-1].messages[1].text
    assert "Marco_00 " in prompt_text and "Marco_79 " in prompt_text
    assert any(f"Marco_{k:02d} " in prompt_text for k in range(20, 60))


def test_suggest_memory_module_never_leaks_text_to_logs() -> None:
    from tests.log_privacy import F510_ALLOWED_CALLS, F520_FORBIDDEN, leaks

    path = Path(__file__).resolve().parent.parent / "listener" / "llm" / "suggest_memory.py"
    assert leaks(path, F520_FORBIDDEN | frozenset({"query", "captions", "memory", "hit", "hits"}), F510_ALLOWED_CALLS) == []
