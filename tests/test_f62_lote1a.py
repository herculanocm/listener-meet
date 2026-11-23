"""F6.2 Lote 6.2A (D-124, U-195): aprendizado de estilo da ata, termos corrigidos, `minutes.memo`,
campos opcionais em `minutes.py`/`title.py` e UI em `settings_prompts.py`."""
from __future__ import annotations

import logging
from typing import Any

import pytest

from listener.config import prompts as prompt_settings
from listener.config.defaults import SPECS
from listener.llm import feedback_learn as fl
from listener.llm import prompts
from listener.llm.fake import FakeProvider
from listener.llm.prompts.common import Line, MeetingCtx, Person
from listener.llm.prompts.minutes import MinutesCtx, ReduceCtx
from listener.llm.prompts.minutes_memo import MAX_MEMO, MinutesMemoCtx
from listener.llm.prompts.preview import MARK, preview
from listener.llm.prompts.title import TitleCtx
from listener.llm.schema import check_strict
from listener.llm.suggest_ctx import Outcome
from listener.llm.types import TASK_CLASS, LlmTask, ModelClass, Request
from listener.model import ActionStatus, SummaryKind
from listener.store import Store
from listener.store.actions import ActionInsert
from listener.store.summaries import SummaryInsert


def _meeting_ctx() -> MeetingCtx:
    return MeetingCtx("Comitê", "2026-11-22", "Ana, Bruno", (Person(1, "Ana", "CFO"),), (), "pt-BR")


def _seed_meeting(store: Store, *, title: str | None = None, title_llm: str | None = None) -> int:
    mid = store.create_meeting(title, "teams", None, None)
    if title_llm is not None:
        store.meetings.set_title_llm(mid, title_llm)
    return mid


def _seed_minutes(store: Store, mid: int, text_llm: str, text_edited: str | None = None) -> int:
    sid = store.summaries.insert(SummaryInsert(mid, SummaryKind.MINUTES, "{}", text_llm, "gemini", "m", "minutes/2.1", None, None, "pt-BR"))
    if text_edited is not None:
        store.summaries.set_text_edited(sid, text_edited)
    return sid


def _seed_action(store: Store, mid: int, sid: int, text: str, status: ActionStatus = ActionStatus.OPEN) -> int:
    aid = store.actions.insert_many([ActionInsert(mid, sid, text, None, None, None, 1000, None, None)])[0]
    if status != ActionStatus.OPEN:
        store.actions.set_status(aid, status)
    return aid


# ---------------------------------------------------------------- configurações e registro da tarefa
def test_minutes_memo_settings_and_task_registration(store: Store) -> None:
    assert SPECS["minutes.learn"].default is True and not SPECS["minutes.learn"].internal
    assert SPECS["minutes.memo"].default == "" and SPECS["minutes.memo"].internal
    assert SPECS["minutes.memo_at"].default == "" and SPECS["minutes.memo_at"].internal
    assert SPECS["minutes.memo_edits"].default == 0 and SPECS["minutes.memo_edits"].internal
    assert SPECS["minutes.memo_edits"].error("-1") is not None and SPECS["minutes.memo_edits"].error("3") is None
    assert store.get(SPECS["minutes.learn"]) is True and store.get(SPECS["minutes.memo_edits"]) == 0

    assert LlmTask.MINUTES_MEMO == "minutes_memo"
    assert TASK_CLASS[LlmTask.MINUTES_MEMO] == ModelClass.FAST
    assert LlmTask.MINUTES_MEMO in prompts.MODULES and LlmTask.MINUTES_MEMO in prompts.EDITABLE
    assert "minutes_memo" in prompt_settings.TASKS and prompt_settings.TASKS[-1] == "rag_chat"
    assert check_strict(prompts.minutes_memo.SCHEMA) == []
    rendered = preview(LlmTask.MINUTES_MEMO)
    assert MARK in rendered and '"memo"' in rendered and "{memorando atual}" in rendered


def test_minutes_memo_prompt_build_empty_and_filled() -> None:
    empty_msgs = prompts.minutes_memo.build(MinutesMemoCtx(None))
    assert "Memorando atual: nenhum" in empty_msgs[1].text
    assert "Atas editadas: nenhuma" in empty_msgs[1].text
    assert "Ações descartadas: nenhuma" in empty_msgs[1].text
    assert "Títulos editados: nenhum" in empty_msgs[1].text

    filled = prompts.minutes_memo.build(
        MinutesMemoCtx("Atas curtas.", (("Texto longo", "Texto direto"),), ("Enviar resumo genérico",),
                       (("Reunião geral", "Comitê FIDC Q4"),), "en"),
        instructions="Sintetize o estilo em {idioma}.",
    )
    assert "Sintetize o estilo em inglês." in filled[0].text
    assert "Memorando atual:\nAtas curtas." in filled[1].text
    assert "Antes: Texto longo" in filled[1].text and "Depois: Texto direto" in filled[1].text
    assert "- Enviar resumo genérico" in filled[1].text
    assert "- Reunião geral -> Comitê FIDC Q4" in filled[1].text


# ---------------------------------------------------------------- termos corrigidos e glossário (CP3)
def test_extract_corrected_terms_and_promote_glossary_idempotent(store: Store) -> None:
    store.set_setting("pipeline.glossary", "LGPD, BACEN")
    m1 = _seed_meeting(store, title="Alinhamento FIDC e FastAPI", title_llm="Alinhamento fidec e fast api")
    _seed_minutes(
        store, m1,
        "O time decidiu revisar o fidec no cubernetes e publicar a api no bacen na reunião de hoje.",
        "O time aprovou revisar o FIDC no Kubernetes e publicar a API no BACEN na Reunião de hoje.",
    )
    m2 = _seed_meeting(store, title="Revisão FIDC trimestral", title_llm="Revisão fidec trimestral")
    _seed_minutes(store, m2, "Validar regras do fidec com o time.", "Validar regras do FIDC com o time.")

    before_glossary = store.get_setting("pipeline.glossary")
    found = fl.extract_corrected_terms(store, limit=10)
    assert store.get_setting("pipeline.glossary") == before_glossary               # CP3: jamais altera sozinho

    by_term = {item.term: item for item in found}
    assert "FIDC" in by_term and by_term["FIDC"].count == 4 and by_term["FIDC"].replaced == "fidec"
    assert "FastAPI" in by_term and by_term["FastAPI"].replaced == "fast api"
    assert "Kubernetes" in by_term and by_term["Kubernetes"].replaced == "cubernetes"
    assert "API" in by_term and by_term["API"].replaced == "api"
    assert "BACEN" not in by_term                                                  # já existe no glossário
    assert "aprovou" not in by_term and "Reunião" not in by_term                   # prosa comum / capitalização trivial
    assert found[0].term == "FIDC"                                                 # ordenado por frequência

    assert fl.promote_glossary_term(store, "FIDC") is True
    assert "FIDC" in store.get_setting("pipeline.glossary")
    assert fl.promote_glossary_term(store, "fidc") is False                        # idempotente case-insensitive
    assert fl.promote_glossary_term(store, "   ") is False
    assert all(item.term != "FIDC" for item in fl.extract_corrected_terms(store))


# ---------------------------------------------------------------- exemplos de título e ações descartadas
def test_recent_title_examples_and_discarded_actions(store: Store) -> None:
    m1 = _seed_meeting(store, title="Orçamento 2027 aprovado", title_llm="Reunião sobre orçamento")
    m2 = _seed_meeting(store, title="Igual", title_llm="Igual")
    m3 = _seed_meeting(store, title="Revisão SLA clientes", title_llm="Conversa de SLA")
    s1 = _seed_minutes(store, m1, "Ata 1")
    s3 = _seed_minutes(store, m3, "Ata 3")
    _seed_action(store, m1, s1, "Enviar ata por e-mail", ActionStatus.DISCARDED)
    _seed_action(store, m1, s1, "Agendar próxima reunião", ActionStatus.OPEN)
    _seed_action(store, m3, s3, "enviar ata por e-mail", ActionStatus.DISCARDED)   # duplicata case-insensitive
    _seed_action(store, m3, s3, "Marcar alinhamento genérico", ActionStatus.DISCARDED)
    _seed_action(store, m3, s3, "Fechar contrato", ActionStatus.DONE)
    assert m2 > 0

    titles = fl.recent_title_examples(store, limit=5)
    assert titles == (("Conversa de SLA", "Revisão SLA clientes"), ("Reunião sobre orçamento", "Orçamento 2027 aprovado"))
    assert fl.recent_title_examples(store, limit=1) == (("Conversa de SLA", "Revisão SLA clientes"),)

    discarded = fl.recent_discarded_actions(store, limit=8)
    assert discarded == ("Marcar alinhamento genérico", "enviar ata por e-mail")
    assert fl.recent_discarded_actions(store, limit=1) == ("Marcar alinhamento genérico",)


# ---------------------------------------------------------------- contagem, gatilho e execução do memorando
def test_minutes_memo_due_and_run_minutes_memo_with_fake_provider(store: Store, caplog: pytest.LogCaptureFixture) -> None:
    m1 = _seed_meeting(store, title=None, title_llm="Reunião semanal")
    s1 = _seed_minutes(store, m1, "Ata inicial longa.")
    store.summaries.set_text_edited(s1, "Ata direta e curta.")                     # edição 1
    _seed_action(store, m1, s1, "Ação genérica para descartar", ActionStatus.DISCARDED)  # edição 2
    assert fl.count_edits_since(store, "") == 2 and fl.minutes_memo_due(store) is False

    fake = FakeProvider()
    skipped = fl.run_minutes_memo(store, provider=fake)
    assert skipped.outcome == Outcome.DONE and skipped.memo is None and skipped.call_id is None

    store.meetings.update_title(m1, "Comitê FIDC: corte aprovado")                 # edição 3
    assert fl.count_edits_since(store, "") == 3 and fl.minutes_memo_due(store) is True

    store.set_setting("minutes.learn", False)
    assert fl.minutes_memo_due(store) is False
    store.set_setting("minutes.learn", True)
    assert fl.minutes_memo_due(store) is True

    with caplog.at_level(logging.INFO, logger="listener.llm.feedback"):
        res = fl.run_minutes_memo(store, provider=fake)
    assert res.outcome == Outcome.DONE and res.memo == "Atas objetivas e diretas, sem ações genéricas."
    assert res.edits_used == 3 and res.call_id is not None
    call = store.llm_calls.get(res.call_id)
    assert call is not None and call["meeting_id"] is None and call["task"] == "minutes_memo"
    assert store.get_setting("minutes.memo") == res.memo
    assert store.get_setting("minutes.memo_at") != ""
    assert store.get_setting("minutes.memo_edits") == "3"
    assert fl.minutes_memo_due(store) is False                                     # nenhuma edição nova após memo_at
    assert "Atas objetivas" not in caplog.text and "Comitê FIDC" not in caplog.text  # D-053: sem conteúdo no log


def test_run_minutes_memo_clamps_long_memo_and_handles_no_provider_and_cancel(store: Store) -> None:
    m1 = _seed_meeting(store, title_llm="Original")
    s1 = _seed_minutes(store, m1, "Texto A")
    store.summaries.set_text_edited(s1, "Texto B")
    _seed_action(store, m1, s1, "Ação 1", ActionStatus.DISCARDED)
    store.meetings.update_title(m1, "Título editado")

    no_prov = fl.run_minutes_memo(store)                                           # sem provedor ativo com chave
    assert no_prov.outcome == Outcome.NO_PROVIDER

    def _long_memo(_req: Request) -> dict[str, Any]:
        return {"memo": "Z" * (MAX_MEMO + 80)}

    cancelled = fl.run_minutes_memo(store, cancelled=lambda: True, provider=FakeProvider(delay_s=0.5))
    assert cancelled.outcome == Outcome.CANCELLED and cancelled.memo is None

    res = fl.run_minutes_memo(store, provider=FakeProvider(scripts={LlmTask.MINUTES_MEMO: _long_memo}))
    assert res.outcome == Outcome.DONE and res.memo is not None and len(res.memo) == MAX_MEMO
    assert len(store.get_setting("minutes.memo")) == MAX_MEMO


# ---------------------------------------------------------------- prompts opcionais (byte-a-byte idênticos quando vazios)
def test_minutes_and_title_prompts_stay_byte_identical_when_optional_fields_empty() -> None:
    m = _meeting_ctx()
    lines = (Line(1, 0, "Ana", "Aprovamos o orçamento."),)
    people = (Person(1, "Ana", "CFO"),)

    assert prompts.minutes.PROMPT_VERSION == "2.2" and prompts.title.PROMPT_VERSION == "2.1"

    base_min = prompts.minutes.build(MinutesCtx(m, lines, people))
    empty_min = prompts.minutes.build(MinutesCtx(m, lines, people, memo=None, discarded_actions=()))
    blank_min = prompts.minutes.build(MinutesCtx(m, lines, people, memo="   ", discarded_actions=("", "  ")))
    assert base_min == empty_min == blank_min

    filled_min = prompts.minutes.build(
        MinutesCtx(m, lines, people, memo="Atas objetivas em tópicos.", discarded_actions=("Enviar e-mail genérico",)),
    )
    assert "Preferências de estilo da ata" in filled_min[1].text
    assert "Atas objetivas em tópicos." in filled_min[1].text
    assert "Enviar e-mail genérico" in filled_min[1].text

    base_red = prompts.minutes.build_reduce(ReduceCtx(m, ('{"context": "x"}',), people))
    empty_red = prompts.minutes.build_reduce(ReduceCtx(m, ('{"context": "x"}',), people, memo=None, discarded_actions=()))
    assert base_red == empty_red
    filled_red = prompts.minutes.build_reduce(
        ReduceCtx(m, ('{"context": "x"}',), people, memo="Estilo conciso.", discarded_actions=("Agendar café",)),
    )
    assert "Estilo conciso." in filled_red[1].text and "Agendar café" in filled_red[1].text

    base_title = prompts.title.build(TitleCtx(m, "Resumo da reunião."))
    empty_title = prompts.title.build(TitleCtx(m, "Resumo da reunião.", memo=None, examples=()))
    blank_title = prompts.title.build(TitleCtx(m, "Resumo da reunião.", memo="  ", examples=(("", "x"),)))
    assert base_title == empty_title == blank_title

    filled_title = prompts.title.build(
        TitleCtx(m, "Resumo da reunião.", memo="Títulos curtos com sigla.", examples=(("Reunião geral", "Comitê FIDC Q4"),)),
    )
    assert "Títulos curtos com sigla." in filled_title[1].text
    assert "- Reunião geral -> Comitê FIDC Q4" in filled_title[1].text


# ---------------------------------------------------------------- UI Configurações -> Prompts (U-195)
@pytest.fixture
def platform(tmp_path: Any, clock: Any) -> Any:
    from tests.fake_platform import FakePlatform

    return FakePlatform(tmp_path, clock=clock, r_format=(16000, 1), system_format=(16000, 1))


def test_settings_prompts_minutes_memo_box_and_suggested_terms(qtbot: Any, store: Store, platform: Any) -> None:
    from listener.ui.settings_min import SettingsDialog
    from listener.ui.settings_prompts import TASKS

    assert TASKS[LlmTask.MINUTES_MEMO][0] == "Memorando da ata"
    store.set_setting("minutes.memo", "Atas curtas e objetivas.")
    store.set_setting("minutes.memo_at", "2026-11-22T15:30:00-03:00")
    store.set_setting("minutes.memo_edits", "5")
    store.set_setting("suggest.memo", "Prefere perguntas.")
    m1 = _seed_meeting(store, title="Revisão FIDC", title_llm="Revisão fidec")
    _seed_minutes(store, m1, "Analisar fidec.", "Analisar FIDC.")

    dlg = SettingsDialog(store, platform, {})
    qtbot.addWidget(dlg)
    dlg.prompt_page_shown(dlg.prompt_page)

    pane = dlg.select_prompt(LlmTask.MINUTES_MEMO)
    assert pane.memo is not None and pane.terms_box is not None
    assert pane.memo.edit.toPlainText() == "Atas curtas e objetivas."
    assert "22/11/2026 às 15:30 com 5 edições" in pane.memo.info.text()
    assert pane.memo.learn_box is not None and pane.memo.learn_box.isChecked() is True

    pane.memo.edit.setPlainText("x" * 601)
    problem = dlg.prompt_problem()
    assert problem is not None and problem[0].endswith("o memorando tem 601 caracteres; o limite é 600.")
    pane.memo.clear.click()
    assert pane.memo.edit.toPlainText() == "" and dlg.prompt_problem() is None
    pane.memo.edit.setPlainText("Atas em tópicos sem ações genéricas.")
    pane.memo.learn_box.setChecked(False)

    # CP3: promover termo corrigido exige clique explícito e sobrevive a `SettingsPane.save()` (`dlg._save()`)
    dlg.editors["pipeline.glossary"].show("TermoManual")
    assert "FIDC" in pane.terms_box.buttons and "FIDC" not in store.get_setting("pipeline.glossary")
    pane.terms_box.buttons["FIDC"].click()
    assert "FIDC" in store.get_setting("pipeline.glossary")
    assert "FIDC" in dlg.editors["pipeline.glossary"].raw() and "TermoManual" in dlg.editors["pipeline.glossary"].raw()
    assert "FIDC" not in pane.terms_box.buttons

    # suggest_memo segue funcionando em paralelo sem interferência
    sug_pane = dlg.select_prompt(LlmTask.SUGGEST_MEMO)
    assert sug_pane.memo is not None and sug_pane.memo.edit.toPlainText() == "Prefere perguntas."
    sug_pane.memo.edit.setPlainText("Opções curtas.")

    assert dlg._save() is True
    assert "FIDC" in store.get_setting("pipeline.glossary") and "TermoManual" in store.get_setting("pipeline.glossary")
    assert store.get_setting("minutes.memo") == "Atas em tópicos sem ações genéricas."
    assert store.get(SPECS["minutes.learn"]) is False
    assert store.get_setting("suggest.memo") == "Opções curtas."
