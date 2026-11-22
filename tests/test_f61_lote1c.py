"""F6.1 Lote 6.1C (D-122, U-193, U-194): resumos de tela na ata (direta e hierárquica por janela de bloco),
reconciliação de ações abertas entre reuniões (sem fechar automaticamente, CP3), faixa de confirmação/descarte em
`ActionsTab` e aviso explícito de busca lexical (`hybrid=False`) no agente semântico."""
from __future__ import annotations

import json
from typing import Any

import pytest

from listener.llm import chat_task
from listener.llm.fake import FakeProvider
from listener.llm.prompts import minutes as minutes_prompt
from listener.llm.prompts import rag_sql
from listener.llm.prompts.common import Line, MeetingCtx, Person
from listener.llm.prompts.rag_chat import ExcerptLine, MeetingBlock
from listener.llm.registry import RetryingProvider
from listener.llm.schema import check_strict, validate
from listener.llm.types import LlmTask, Request
from listener.model import ActionStatus, JobKind, JobStatus, SuggestMode, SuggestStatus, SummaryKind
from listener.pipeline import llm_hierarchical, llm_steps
from listener.pipeline.action_reconcile import (OpenActionRef, ignore_proposal, load_open_actions, pending_proposals,
                                                validate_resolved_actions)
from listener.pipeline.llm_steps import LlmJobRunner
from listener.rag import agent, agent_results, dictionary, index, search, semantic
from listener.store import Store
from listener.store.actions import ActionInsert
from listener.store.segments import SegmentInsert
from listener.store.suggestions import SuggestionInsert
from listener.store.summaries import SummaryInsert


def _setup_provider(store: Store) -> None:
    store.providers.update_provider("gemini", api_key="AIzaSy-teste-f61c", fast_model="fake-fast", strong_model="fake-strong")
    store.providers.set_price("gemini", "fake-fast", 0.30, 2.50, 0.075)
    store.providers.set_price("gemini", "fake-strong", 1.25, 10.0, 0.31)


def _meeting_with_segments(store: Store, title: str, segments: list[tuple[int, int, str, int | None]], *,
                           started_at: str = "2026-10-10T10:00:00.000-03:00",
                           expected_ids: list[int] | None = None) -> tuple[int, int, list[int]]:
    mid = store.create_meeting(title, "meeting", None, None)
    store._x("UPDATE meetings SET started_at = ? WHERE id = ?", (started_at, mid))
    if expected_ids is not None:
        store._x("UPDATE meetings SET expected_people_json = ? WHERE id = ?", (json.dumps(expected_ids), mid))
    job_id = store.jobs.enqueue(mid, JobKind.MEETING)
    store.jobs.claim(pid=1, kinds=("meeting",))
    store.jobs.finish(job_id, JobStatus.DONE)
    rows = [SegmentInsert(mid, job_id, "R", t0, t1, txt, "pyannote", "final", person_id=pid) for t0, t1, txt, pid in segments]
    store.segments.insert_segments(rows)
    seg_ids = [int(s["id"]) for s in store.segments.list_segments(mid, job_id)]
    return mid, job_id, seg_ids


def _add_suggestion_screen(store: Store, mid: int, t_ms: int, screen_summary: str | None) -> int:
    return store.suggestions.insert(SuggestionInsert(
        mid, t_ms, str(SuggestMode.SPEAK), None, None, 0, 0, t_ms, False, 10, 10, None, None, None,
        "gemini", "fake-fast", "suggest/1.1", None, None, False, 10, 20, SuggestStatus.OK, None, screen_summary,
    ))


# ---------------------------------------------------------------- 1. screen_summary na Ata
def test_all_screen_summaries_chronological_and_minutes_prompt_parity(store: Store):
    mid = store.create_meeting("Revisão de painel", None, None, None)
    _add_suggestion_screen(store, mid, 120_000, "Planilha de custos Q4")
    _add_suggestion_screen(store, mid, 30_000, "Slide de metas 2027")
    _add_suggestion_screen(store, mid, 60_000, None)
    _add_suggestion_screen(store, mid, 75_000, "   ")
    _add_suggestion_screen(store, mid, 30_000, "Gráfico de receita")

    got = store.suggestions.all_screen_summaries(mid)
    assert got == [(30_000, "Slide de metas 2027"), (30_000, "Gráfico de receita"), (120_000, "Planilha de custos Q4")]
    assert len(store.suggestions.all_screen_summaries(mid, limit=2)) == 2

    mctx = MeetingCtx("Revisão", "2026-10-10", None, (), (), "pt-BR")
    lines = (Line(1, 0, "Ana", "olá"),)
    people = (Person(1, "Ana"),)
    base = minutes_prompt.build(minutes_prompt.MinutesCtx(mctx, lines, people))
    empty = minutes_prompt.build(minutes_prompt.MinutesCtx(mctx, lines, people, screens=(), open_actions=()))
    assert base == empty

    with_screens = minutes_prompt.build(minutes_prompt.MinutesCtx(mctx, lines, people, screens=got))
    user_text = with_screens[1].text
    assert "Telas vistas durante a reunião (contexto visual):" in user_text
    assert "- [00:30] Slide de metas 2027" in user_text
    assert "- [02:00] Planilha de custos Q4" in user_text


def test_minutes_hierarchical_filters_screen_summaries_per_block(store: Store):
    _setup_provider(store)
    ana = store.people.create_person("Ana", role="CFO")
    # 3 trechos bem espaçados no tempo (> MINUTES_OVERLAP falas no meio) para cada bloco cobrir só sua janela
    segs = (
        [(i * 2_000, i * 2_000 + 1_500, "abertura " + ("detalhe " * 35), ana) for i in range(8)]
        + [(200_000 + i * 2_000, 200_000 + i * 2_000 + 1_500, "meio " + ("assunto " * 35), ana) for i in range(8)]
        + [(500_000 + i * 2_000, 500_000 + i * 2_000 + 1_500, "fechamento " + ("decisao " * 35), ana) for i in range(8)]
    )
    mid, parent, _ = _meeting_with_segments(store, "Longa", segs)
    _add_suggestion_screen(store, mid, 5_000, "Tela do bloco inicial")
    _add_suggestion_screen(store, mid, 505_000, "Tela do bloco final")
    _add_suggestion_screen(store, mid, 900_000, "Tela distante sem bloco")

    ctx = llm_steps.build_context(store, mid, parent)
    assert ctx.screens == ((5_000, "Tela do bloco inicial"), (505_000, "Tela do bloco final"), (900_000, "Tela distante sem bloco"))
    end_by_id = {int(s["id"]): int(s["t_end_ms"]) for s in ctx.segments}
    assert llm_hierarchical.block_screens(ctx.screens, ctx.lines[:8], end_by_id=end_by_id) == ((5_000, "Tela do bloco inicial"),)
    assert llm_hierarchical.block_screens(ctx.screens, ctx.lines[16:], end_by_id=end_by_id) == ((505_000, "Tela do bloco final"),)

    # Força modo hierárquico via janela pequena e verifica que os mapas recebem telas filtradas por bloco
    llm_job = llm_steps.enqueue_llm_job(store, mid, ["minutes"], parent_job_id=parent, requested=True)
    assert llm_job is not None
    job = store.jobs.claim(pid=2, config_json=llm_steps.llm_config_snapshot(store), kinds=("llm",))
    assert job is not None
    fake = FakeProvider(input_limit=14_000)
    runner = LlmJobRunner(store, job, provider=fake, heartbeat_thread=False)
    runner._window = lambda strong: 14_000  # type: ignore[method-assign]
    assert runner.run() == JobStatus.DONE
    calls = fake.calls(LlmTask.MINUTES)
    assert len(calls) >= 4  # >= 3 blocos mapa + 1 redução
    map_prompts = [c.messages[1].text for c in calls[:-1]]
    assert any("Tela do bloco inicial" in t and "Tela do bloco final" not in t for t in map_prompts)
    assert any("Tela do bloco final" in t and "Tela do bloco inicial" not in t for t in map_prompts)
    assert all("Tela distante sem bloco" not in t for t in map_prompts)


# ---------------------------------------------------------------- 2. Reconciliação de ações (U-193)
def test_list_open_for_people_filters_and_orders(store: Store):
    ana = store.people.create_person("Ana", role="CFO")
    bia = store.people.create_person("Bia", role="PM")
    carla = store.people.create_person("Carla", role="Dev")

    m1, j1, _ = _meeting_with_segments(store, "Sprint 1", [(0, 2000, "oi", ana)], started_at="2026-10-01T10:00:00.000-03:00")
    s1 = store.summaries.insert(SummaryInsert(m1, SummaryKind.MINUTES, "{}", "# Ata 1", "gemini", "m", "minutes/2.0", j1, None, "pt"))
    a1, a2, _a3 = store.actions.insert_many([
        ActionInsert(m1, s1, "Enviar planilha Q4", "Ana", ana, "2026-10-15", 1000, None, j1),
        ActionInsert(m1, s1, "Revisar escopo da equipe", "Sem dono", None, None, 2000, None, j1),
        ActionInsert(m1, s1, "Já concluída", "Ana", ana, "2026-10-05", 3000, None, j1, ActionStatus.DONE),
    ])
    m_other, j_other, _ = _meeting_with_segments(store, "Só Carla", [(0, 2000, "oi", carla)], started_at="2026-10-02T10:00:00.000-03:00")
    s_other = store.summaries.insert(SummaryInsert(m_other, SummaryKind.MINUTES, "{}", "# Ata C", "gemini", "m", "minutes/2.0",
                                                   j_other, None, "pt"))
    store.actions.insert_many([ActionInsert(m_other, s_other, "Deploy interno", "Carla", carla, "2026-10-12", 1000, None, j_other)])
    m2, _j2, _ = _meeting_with_segments(store, "Sprint 2", [(0, 2000, "oi", ana), (2000, 4000, "oi", bia)],
                                        started_at="2026-10-10T10:00:00.000-03:00")
    s2 = store.summaries.insert(SummaryInsert(m2, SummaryKind.MINUTES, "{}", "# Ata 2", "gemini", "m", "minutes/2.0", None, None, "pt"))
    store.actions.insert_many([ActionInsert(m2, s2, "Ação da própria reunião", "Ana", ana, "2026-10-11", 1000, None, None)])

    found = store.actions.list_open_for_people([ana, bia], exclude_meeting_id=m2)
    assert [int(r["id"]) for r in found] == [a1, a2]
    refs = load_open_actions(store, m2, {ana, bia})
    assert len(refs) == 2 and refs[0].action_id == a1 and refs[0].owner == "Ana" and refs[0].meeting_title == "Sprint 1"


def test_minutes_schema_for_strict_mode_and_open_actions_prompt():
    refs = (OpenActionRef(10, "Enviar planilha Q4", "Ana", "2026-10-15", "2026-10-01", "Sprint 1"),)
    mctx = MeetingCtx("Sprint 2", "2026-10-10", None, (), (), "pt-BR")
    empty_ctx = minutes_prompt.MinutesCtx(mctx, (Line(1, 0, "Ana", "oi"),), (Person(1, "Ana"),))
    assert minutes_prompt.schema_for(empty_ctx) is minutes_prompt.SCHEMA
    assert minutes_prompt.schema_for(minutes_prompt.ReduceCtx(mctx, ("{}",), ())) is minutes_prompt.SCHEMA

    with_ctx = minutes_prompt.MinutesCtx(mctx, (Line(1, 0, "Ana", "oi"),), (Person(1, "Ana"),), open_actions=refs)
    schema = minutes_prompt.schema_for(with_ctx)
    assert schema is not minutes_prompt.SCHEMA
    assert "resolved_actions" not in minutes_prompt.SCHEMA["properties"]
    assert "resolved_actions" in schema["properties"] and "resolved_actions" in schema["required"]
    assert check_strict(schema) == []
    sample = {
        "context": "ok", "decisions": [], "actions": [], "highlights": [], "open_points": [], "next_steps": [],
        "resolved_actions": [{"action_id": 10, "status": "feita", "reason": "Ana confirmou envio", "segment_ids": [1]}],
    }
    assert validate(schema, sample)["resolved_actions"][0]["action_id"] == 10
    assert "- (#10) Enviar planilha Q4 [Ana, 2026-10-15, Sprint 1 (2026-10-01)]" in minutes_prompt.build(with_ctx)[1].text
    reduce_empty = minutes_prompt.build_reduce(minutes_prompt.ReduceCtx(mctx, ("{}",), (Person(1, "Ana"),)))
    reduce_with = minutes_prompt.build_reduce(minutes_prompt.ReduceCtx(mctx, ("{}",), (Person(1, "Ana"),), open_actions=refs))
    assert "Ações abertas de reuniões anteriores" not in reduce_empty[1].text
    assert "(#10) Enviar planilha Q4" in reduce_with[1].text


def test_validate_resolved_actions_filters_and_deduplicates():
    sent = [OpenActionRef(5, "Enviar planilha", "Ana", "2026-10-15", "2026-10-01", "Orçamento Anterior")]
    validated = validate_resolved_actions([
        {"action_id": 5, "status": "feita", "reason": "Ana disse que enviou", "segment_ids": [11, 99999]},
        {"action_id": 5, "status": "descartada", "reason": "duplicado", "segment_ids": [11]},
        {"action_id": 77777, "status": "feita", "reason": "id inventado", "segment_ids": [11]},
        {"action_id": 5, "status": "aberta", "reason": "status invalido", "segment_ids": []},
        {"action_id": 5, "status": "feita", "reason": "   ", "segment_ids": []},
    ], sent, {11})
    assert validated == [{
        "action_id": 5, "status": "feita", "reason": "Ana disse que enviou", "segment_ids": [11],
        "text": "Enviar planilha", "owner": "Ana", "meeting_title": "Orçamento Anterior",
    }]


def test_runner_persists_resolved_actions_without_closing_old_action(store: Store):
    _setup_provider(store)
    ana = store.people.create_person("Ana", role="CFO")
    m1, j1, _ = _meeting_with_segments(store, "Orçamento Anterior", [(0, 2000, "vamos enviar", ana)],
                                       started_at="2026-10-01T10:00:00.000-03:00")
    s1 = store.summaries.insert(SummaryInsert(m1, SummaryKind.MINUTES, "{}", "# Ata 1", "gemini", "m", "minutes/2.0", j1, None, "pt"))
    old_aid = store.actions.insert_many([ActionInsert(m1, s1, "Enviar planilha", "Ana", ana, "2026-10-15", 1000, None, j1)])[0]
    m2, j2, seg_ids = _meeting_with_segments(store, "Follow-up", [(0, 3000, "já enviei a planilha ontem", ana)],
                                             started_at="2026-10-10T10:00:00.000-03:00")

    def minutes_reply(req: Request) -> dict[str, Any]:
        assert req.json_schema is not None and "resolved_actions" in req.json_schema["required"]
        assert f"(#{old_aid}) Enviar planilha" in req.messages[1].text
        return {
            "context": "Follow-up rápido.", "decisions": [], "actions": [], "highlights": [], "open_points": [], "next_steps": [],
            "resolved_actions": [
                {"action_id": old_aid, "status": "feita", "reason": "Ana confirmou envio ontem", "segment_ids": [seg_ids[0], 999]},
                {"action_id": 123456, "status": "feita", "reason": "id inexistente", "segment_ids": [seg_ids[0]]},
            ],
        }

    assert llm_steps.enqueue_llm_job(store, m2, ["minutes"], parent_job_id=j2, requested=True) is not None
    job = store.jobs.claim(pid=2, config_json=llm_steps.llm_config_snapshot(store), kinds=("llm",))
    assert job is not None
    assert LlmJobRunner(store, job, provider=FakeProvider(scripts={LlmTask.MINUTES: minutes_reply}),
                        heartbeat_thread=False).run() == JobStatus.DONE
    assert (store.actions.get(old_aid) or {}).get("status") == ActionStatus.OPEN  # CP3: nunca fecha sozinho
    saved = json.loads(str((store.summaries.current(m2, SummaryKind.MINUTES) or {}).get("data_json") or "{}"))
    assert len(saved["resolved_actions"]) == 1 and saved["resolved_actions"][0]["segment_ids"] == [seg_ids[0]]
    assert len(pending_proposals(store, m2)) == 1


def _seed_proposals(store: Store) -> tuple[int, int, int, int]:
    ana = store.people.create_person("Ana")
    m1, j1, _ = _meeting_with_segments(store, "Reunião 1", [(0, 1000, "oi", ana)])
    s1 = store.summaries.insert(SummaryInsert(m1, SummaryKind.MINUTES, "{}", "# Ata 1", "gemini", "m", "minutes/2.0", j1, None, "pt"))
    a_done, a_ignore, a_disc = store.actions.insert_many([
        ActionInsert(m1, s1, "Enviar relatório", "Ana", ana, "2026-10-15", 1000, None, j1),
        ActionInsert(m1, s1, "Falar com jurídico", "Ana", ana, "2026-10-16", 2000, None, j1),
        ActionInsert(m1, s1, "Abrir chamado antigo", "Ana", ana, None, 3000, None, j1),
    ])
    m2, j2, _ = _meeting_with_segments(store, "Reunião 2", [(0, 1000, "oi", ana)])
    data = {
        "context": "ok", "decisions": [], "actions": [], "highlights": [], "open_points": [], "next_steps": [],
        "resolved_actions": [
            {"action_id": a_done, "status": "feita", "reason": "Enviado por e-mail", "segment_ids": [],
             "text": "Enviar relatório", "owner": "Ana", "meeting_title": "Reunião 1"},
            {"action_id": a_ignore, "status": "feita", "reason": "Falso positivo", "segment_ids": [],
             "text": "Falar com jurídico", "owner": "Ana", "meeting_title": "Reunião 1"},
            {"action_id": a_disc, "status": "descartada", "reason": "Cancelado na reunião", "segment_ids": [],
             "text": "Abrir chamado antigo", "owner": "Ana", "meeting_title": "Reunião 1"},
        ],
    }
    store.summaries.insert(SummaryInsert(m2, SummaryKind.MINUTES, json.dumps(data, ensure_ascii=False), "# Ata 2",
                                         "gemini", "m", "minutes/2.0", j2, None, "pt"))
    return m2, a_done, a_ignore, a_disc


def test_actions_tab_proposals_confirm_and_ignore(qtbot: Any, store: Store):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QPushButton

    from listener.ui.actions_table import ActionsTab

    m2, a_done, a_ignore, a_disc = _seed_proposals(store)
    edited: list[bool] = []
    tab = ActionsTab(store, m2, on_edited=lambda: edited.append(True))
    qtbot.addWidget(tab)
    tab.show()
    tab.reload()
    assert tab.proposals_box.isVisible()

    btn_done = next(b for b in tab.proposals_box.findChildren(QPushButton)
                    if b.text() == "Marcar como feita" and b.property("proposal_action_id") == a_done)
    btn_done.click()
    assert (store.actions.get(a_done) or {}).get("status") == ActionStatus.DONE and edited == [True]

    btn_ign = next(b for b in tab.proposals_box.findChildren(QPushButton)
                   if b.text() == "Ignorar" and b.property("proposal_action_id") == a_ignore)
    btn_ign.click()
    assert (store.actions.get(a_ignore) or {}).get("status") == ActionStatus.OPEN

    btn_disc = next(b for b in tab.proposals_box.findChildren(QPushButton)
                    if b.text() == "Marcar como descartada" and b.property("proposal_action_id") == a_disc)
    btn_disc.click()
    assert (store.actions.get(a_disc) or {}).get("status") == ActionStatus.DISCARDED
    assert not tab.proposals_box.isVisible() and pending_proposals(store, m2) == []

    tab2 = ActionsTab(store, m2)
    qtbot.addWidget(tab2)
    tab2.reload()
    assert not tab2.proposals_box.isVisible() and ignore_proposal(store, m2, a_ignore) is False


# ---------------------------------------------------------------- 3. Agente semântico e hybrid=False (U-194)
def test_search_item_and_agent_warn_when_hybrid_false(store: Store, monkeypatch: pytest.MonkeyPatch):
    block = MeetingBlock("R1", 1, "Orçamento", "2026-10-01", "Ana", (ExcerptLine(0, "aprovamos o corte"),))
    s = agent_results.Search("redução de custos", "achar tema", ())

    item_hybrid = agent_results.search_item("1.1", s, [block], 4000, set(), 5.0, hybrid=True, reason="")
    assert "[só por palavras" not in item_hybrid.text

    item_lex = agent_results.search_item("1.2", s, [block], 4000, set(), 5.0, hybrid=False, reason="sem provedor de embeddings")
    assert "[só por palavras: sem provedor de embeddings; tente sinônimos ou termos exatos]" in item_lex.text

    item_lex_no_reason = agent_results.search_item("1.3", s, [block], 4000, set(), 5.0, hybrid=False)
    assert "[só por palavras; tente sinônimos ou termos exatos]" in item_lex_no_reason.text

    # Verifica propagação de got.reason em agent.py (sem embeddings no banco -> hybrid=False)
    _setup_provider(store)
    ana = store.people.create_person("Ana")
    mid, _j, _ = _meeting_with_segments(store, "Orçamento", [(0, 3000, "vamos cortar despesas do projeto", ana)])
    index.sync_text(store, mid)
    search.clear_caches()
    semantic.CACHE.clear()

    seen_prompts: list[str] = []
    rounds: list[dict[str, Any]] = [
        {"acao": "consultar", "consultas": [], "buscas": [{"texto": "despesas", "objetivo": "achar cortes", "reuniao_ids": []}],
         "nota": None},
        {"acao": "responder", "consultas": [], "buscas": [], "nota": None},
    ]

    def sql_script(req: Request) -> dict[str, Any]:
        seen_prompts.append(req.messages[-1].text)
        return rounds.pop(0)

    async def no_sleep(_s: float) -> None:
        return None

    fake = FakeProvider(scripts={LlmTask.RAG_SQL: sql_script, LlmTask.RAG_ANSWER: "Resposta final."})
    monkeypatch.setattr(chat_task, "build_provider", lambda _store, _pid: (RetryingProvider(fake, sleep=no_sleep), {}))
    ans = agent.run_agent(store, None, "O que cortamos?")
    assert ans.error is None and len(seen_prompts) == 2
    assert "[só por palavras:" in seen_prompts[1] and "tente sinônimos ou termos exatos]" in seen_prompts[1]

    # Verifica orientações semânticas no dicionário e no contrato do prompt rag_sql
    rendered = dictionary.render()
    assert "buscas" in rendered and "lexical exato" in rendered
    assert "[só por palavras]" in rag_sql.CONTRACT and "buscas" in rag_sql.CONTRACT and "trechos MATCH" in rag_sql.CONTRACT
