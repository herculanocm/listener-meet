"""F6.1 Lote 1B (D-122, U-192): briefing pré-reunião local, glossário histórico e `WarmupBriefingCard` no `WarmupPane`."""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint

from listener.llm import briefing, glossary_task, prompts
from listener.llm.prompts.common import Person
from listener.model import ActionStatus, SummaryKind, SummaryStatus
from listener.store.actions import ActionInsert
from listener.store.summaries import SummaryInsert

pytest.importorskip("PySide6")
pytest.importorskip("pytestqt")

ROOT = Path(__file__).resolve().parent.parent
KEY = "sk-chave-de-teste-ABCDEFGH12345678"
PRIVATE_EMAIL = "privado.email@empresa.invalida"
PRIVATE_PERSON_NOTES = "NOTA-PRIVADA-DA-PESSOA-991"
PRIVATE_MEETING_NOTES = "NOTA-PRIVADA-DA-REUNIAO-882"


def _seed_history(store):
    """Cria duas pessoas (com email/notas privadas) e reuniões com ata, ações atrasadas/abertas e glossário."""
    ana = store.people.create_person("Ana Souza", email=PRIVATE_EMAIL, role="CFO", notes=PRIVATE_PERSON_NOTES)
    bruno = store.people.create_person("Bruno Lima", email="bruno@privado.local", role="CTO", notes="nota bruno")
    other = store.people.create_person("Carla Dias", email="carla@privado.local")

    m1 = store.create_meeting("Comitê FIDC Alfa", "teams", None, "Ana Souza", glossary="FIDC, SRM, Cetip",
                              expected_people_json=json.dumps([ana]))
    store.core.execute("UPDATE meetings SET notes = ?, started_at = ? WHERE id = ?",
                       (PRIVATE_MEETING_NOTES, "2026-01-10T10:00:00Z", m1))
    store.meetings.set_title_llm(m1, "Revisão Bacen e Pix")

    # Ata superada não deve aparecer
    old_sid = store.summaries.insert(SummaryInsert(
        m1, SummaryKind.MINUTES,
        json.dumps({"open_points": [{"text": "Ponto antigo superado", "segment_ids": []}],
                    "decisions": [{"text": "Decisão antiga superada", "segment_ids": []}]}),
        "ata velha", "gemini", "fake-strong", "minutes/2.0", None, None, "pt-BR",
    ))
    sid1 = store.summaries.insert(SummaryInsert(
        m1, SummaryKind.MINUTES,
        json.dumps({"open_points": [{"text": "Validar SLA do custodiante", "segment_ids": [1]}],
                    "decisions": [{"text": "Adotar DuckDB no pipeline", "segment_ids": [2]}]}),
        "ata atual", "gemini", "fake-strong", "minutes/2.0", None, None, "pt-BR",
    ))
    assert store.summaries.get(old_sid)["status"] == SummaryStatus.SUPERSEDED

    today = datetime.now(UTC).astimezone().date()
    yesterday = (today - timedelta(days=2)).isoformat()
    tomorrow = (today + timedelta(days=5)).isoformat()
    a_ids = store.actions.insert_many([
        ActionInsert(m1, sid1, "Enviar planilha de fluxo de caixa", "Ana Souza", ana, yesterday, 1000, None, None),
        ActionInsert(m1, sid1, "Revisar contrato com jurídico", "Bruno Lima", bruno, tomorrow, 2000, None, None),
        ActionInsert(m1, sid1, "Ação já concluída", "Ana Souza", ana, yesterday, 3000, None, None, ActionStatus.DONE),
    ])

    # Reunião de outra pessoa (não deve vazar para Ana)
    m_other = store.create_meeting("Sync Exclusivo Orion", "teams", None, "Carla Dias", glossary="OrionSecret",
                                   expected_people_json=json.dumps([other]))
    sid_other = store.summaries.insert(SummaryInsert(
        m_other, SummaryKind.MINUTES,
        json.dumps({"open_points": [{"text": "Pendência exclusiva de Carla", "segment_ids": []}],
                    "decisions": [{"text": "Decisão exclusiva de Carla", "segment_ids": []}]}),
        "ata carla", "gemini", "fake-strong", "minutes/2.0", None, None, "pt-BR",
    ))
    store.actions.insert_many([
        ActionInsert(m_other, sid_other, "Tarefa só de Carla", "Carla Dias", other, yesterday, 500, None, None),
    ])
    return ana, bruno, other, m1, a_ids


def test_build_briefing_collects_actions_points_decisions_and_never_leaks_private_fields(store):
    ana, _bruno, _other, _m1, a_ids = _seed_history(store)
    lonely = store.people.create_person("Sem Histórico")

    assert briefing.build_briefing(store, []) is None
    assert briefing.build_briefing(store, [lonely]) is None

    res = briefing.build_briefing(store, [ana, ana])
    assert res is not None
    assert res.person_ids == (ana,)
    assert [a.action_id for a in res.overdue_actions] == [a_ids[0]]
    assert res.overdue_actions[0].overdue is True and res.overdue_actions[0].owner == "Ana Souza"
    assert [a.action_id for a in res.open_actions] == [a_ids[1]]   # mesma reunião da Ana, ainda aberta
    assert res.open_actions[0].overdue is False
    assert [p.text for p in res.open_points] == ["Validar SLA do custodiante"]
    assert [d.text for d in res.decisions] == ["Adotar DuckDB no pipeline"]
    assert len(res.recent_meetings) == 1 and "Comitê FIDC Alfa" in res.recent_meetings[0]

    # Objetivo sugerido determinístico, <= 160 chars, priorizando ação atrasada + ponto em aberto
    assert res.suggested_goal
    assert len(res.suggested_goal) <= briefing.GOAL_MAX_CHARS
    assert "Enviar planilha de fluxo de caixa" in res.suggested_goal
    assert "Validar SLA do custodiante" in res.suggested_goal

    # D-057: zero email, zero people.notes, zero meetings.notes e zero vazamento de outra pessoa
    blob = repr(res)
    for forbidden in (PRIVATE_EMAIL, PRIVATE_PERSON_NOTES, PRIVATE_MEETING_NOTES, "Ponto antigo superado",
                      "Ação já concluída", "Carla", "OrionSecret"):
        assert forbidden not in blob


def test_suggest_goal_truncates_safely_within_160_chars():
    a1 = briefing.BriefingAction(1, "A" * 120, "Ana", "2020-01-01", True, "M1")
    p1 = briefing.BriefingPoint("B" * 120, "M1")
    goal = briefing.suggest_goal((a1,), (), (p1,), ())
    assert goal.startswith("Alinhar pendências: ") and len(goal) <= briefing.GOAL_MAX_CHARS
    assert briefing.suggest_goal((), (), (), ()) == ""
    only_dec = briefing.suggest_goal((), (), (), (briefing.BriefingPoint("Migrar banco para WAL", "M1"),))
    assert only_dec == "Retomar decisões: Migrar banco para WAL"


def test_collect_recent_terms_from_glossary_and_titles_without_notes_or_email(store):
    ana, _bruno, _other, _m1, _a_ids = _seed_history(store)
    m2 = store.create_meeting("Alinhamento Q3 Kubernetes", "teams", None, "Ana Souza", glossary="srm, FastAPI",
                              expected_people_json=json.dumps([ana]))
    store.core.execute("UPDATE meetings SET notes = ?, started_at = ? WHERE id = ?",
                       ("NOTAS-PROIBIDAS-TERMO", "2026-02-10T10:00:00Z", m2))

    terms = briefing.collect_recent_terms(store, [ana], max_meetings=5, max_terms=12)
    # Glossário primeiro (mais recente antes), deduplicado case-insensitive, seguido de termos/siglas dos títulos
    assert terms[:4] == ("srm", "FastAPI", "FIDC", "Cetip")
    assert "Q3" in terms and "Kubernetes" in terms and "Alfa" in terms and "Bacen" in terms
    assert "Alinhamento" not in terms and "Comitê" not in terms
    joined = " ".join(terms)
    for forbidden in (PRIVATE_EMAIL, PRIVATE_PERSON_NOTES, PRIVATE_MEETING_NOTES, "NOTAS-PROIBIDAS-TERMO", "OrionSecret"):
        assert forbidden not in joined
    assert len(briefing.collect_recent_terms(store, [ana], max_terms=3)) == 3
    assert briefing.collect_recent_terms(store, []) == ()


def test_glossary_prompt_and_request_glossary_with_historical_terms(store, monkeypatch):
    ana, _bruno, _other, _m1, _a_ids = _seed_history(store)

    # Prompt: saída idêntica com recent_terms="" e linha extra quando preenchido
    base = prompts.glossary.GlossaryCtx("Título", "Ana", (), (Person(ana, "Ana Souza", "CFO", ""),), "", "pt-BR")
    with_recent = prompts.glossary.GlossaryCtx("Título", "Ana", (), (Person(ana, "Ana Souza", "CFO", ""),), "", "pt-BR",
                                               recent_terms="FIDC, SRM")
    m_base = prompts.glossary.build(base)
    m_recent = prompts.glossary.build(with_recent)
    assert m_recent[0] == m_base[0]
    assert "Termos de reuniões anteriores" not in m_base[1].text
    assert m_recent[1].text == f"{m_base[1].text}\nTermos de reuniões anteriores com estes participantes: FIDC, SRM"

    # Sem chave LLM: termos históricos ainda voltam localmente, mantendo erro "sem chave"
    no_key = glossary_task.request_glossary(store, "Pauta nova", "Ana Souza")
    assert no_key.error and no_key.error.startswith("sem chave")
    assert {"FIDC", "SRM", "Cetip"} <= set(no_key.terms)
    assert dict(no_key.people) == {"Ana Souza": ana}

    # Com chave LLM (fake): prompt recebe recent_terms e resultado preserva termos da LLM primeiro + históricos
    monkeypatch.setenv("LISTENER_LLM", "fake")
    store.providers.update_provider("gemini", api_key=KEY, fast_model="fake-fast")
    ok = glossary_task.request_glossary(store, "Projeto Phoenix", "Ana Souza")
    assert ok.error is None and ok.call_id is not None
    assert "Phoenix" in ok.terms and {"FIDC", "SRM", "Cetip"} <= set(ok.terms)
    assert ok.terms.index("Phoenix") < ok.terms.index("FIDC")
    assert len(ok.terms) <= glossary_task.MAX_TERMS
    req_payload, _resp = store.llm_calls.payloads(ok.call_id)
    assert "Termos de reuniões anteriores com estes participantes:" in req_payload[1]["text"]
    assert "FIDC" in req_payload[1]["text"]


def test_warmup_briefing_card_and_pane_suggest_goal_at_720px(qtbot, store, platform):
    from listener.ui.warmup_briefing import WarmupBriefingCard
    from listener.ui.warmup_pane import WarmupPane

    ana, _bruno, _other, _m1, _a_ids = _seed_history(store)

    # Teste isolado do WarmupBriefingCard
    card = WarmupBriefingCard()
    qtbot.addWidget(card)
    assert card.isHidden() and not card.collapsible.is_open()
    b = briefing.build_briefing(store, [ana])
    assert b is not None
    card.set_briefing(b)
    assert not card.isHidden() and not card.collapsible.is_open()
    assert "1 atrasada" in card.collapsible.header.text()
    assert "Validar SLA do custodiante" in card.items_label.text()
    emitted: list[str] = []
    card.goal_suggested.connect(emitted.append)
    card.collapsible.expand()
    card.btn_suggest_goal.click()
    assert emitted == [b.suggested_goal]
    card.set_briefing(None)
    assert card.isHidden() and not card.collapsible.is_open()

    # Integração no WarmupPane (offline, sem chave LLM): editingFinished atualiza briefing e 1 clique preenche goal_edit
    pane = WarmupPane(platform, store, show_cancel=False)
    qtbot.addWidget(pane)
    pane.resize(960, 720)
    pane.show()
    qtbot.waitExposed(pane)
    assert pane.briefing_card.isHidden() and not pane.more_options.is_open()
    assert pane.scroll_area.isAncestorOf(pane.briefing_card)

    pane.participants_edit.setText("Ana Souza")
    pane.participants_edit.editingFinished.emit()
    assert not pane.briefing_card.isHidden()
    assert not pane.briefing_card.collapsible.is_open()

    pane.briefing_card.collapsible.expand()
    pane.briefing_card.btn_suggest_goal.click()
    assert pane.live.goal_edit.text() == b.suggested_goal
    assert pane.goal_edit.text() == b.suggested_goal
    assert pane.more_options.is_open()

    # Botão Gravar continua completamente visível dentro de 720 px com briefing e Mais opções expandidos
    qtbot.wait(20)
    pos = pane.record_btn.mapTo(pane, QPoint(0, 0))
    assert pane.record_btn.isVisibleTo(pane)
    assert pos.y() >= 0 and pos.y() + pane.record_btn.height() <= pane.height()

    # Limpar participantes esconde o cartão novamente
    pane.participants_edit.setText("")
    pane.participants_edit.editingFinished.emit()
    assert pane.briefing_card.isHidden()
    pane.shutdown()


def test_lote1b_files_respect_400_line_limit():
    for rel in ("listener/llm/briefing.py", "listener/llm/glossary_task.py", "listener/llm/prompts/glossary.py",
                "listener/ui/warmup_briefing.py", "listener/ui/warmup_live.py", "listener/ui/warmup_pane.py"):
        lines = len((ROOT / rel).read_text(encoding="utf-8").splitlines())
        assert lines <= 400, f"{rel} tem {lines} linhas (limite 400)"
