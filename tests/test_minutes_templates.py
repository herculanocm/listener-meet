"""Testes unitários e de migração da F6.10: modelos de ata por tipo de reunião (`v13` e `minutes_templates`)."""
from __future__ import annotations

import json
import logging
import sqlite3
from pathlib import Path

import pytest

from listener.llm import minutes_templates
from listener.llm.fake import FakeProvider
from listener.llm.jobconfig import LlmJobConfig
from listener.llm.prompts import minutes as minutes_prompt
from listener.llm.types import LlmTask
from listener.model import Attribution, JobStatus, JobStep, MeetingStatus, SegmentSource, SummaryKind, SummaryStatus
from listener.pipeline import llm_steps
from listener.store import Store
from listener.store import core as store_core
from listener.store import downgrade as down
from listener.store.schema import MAIN_MIGRATIONS, MAIN_SCHEMA_VERSION
from listener.store.segments import SegmentInsert


@pytest.fixture
def store(tmp_path: Path):
    s = Store(tmp_path)
    yield s
    s.close()


def test_v13_migration_and_downgrade_keep_meetings_intact(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(store_core, "MAIN_MIGRATIONS", MAIN_MIGRATIONS[:12])
    monkeypatch.setattr(store_core, "MAIN_SCHEMA_VERSION", 12)
    with Store(tmp_path) as old:
        mid = old.create_meeting("Reunião v12", None, None, None)
        assert old.schema_version() == 12
    monkeypatch.undo()
    with Store(tmp_path) as s:
        assert s.schema_version() == MAIN_SCHEMA_VERSION
        assert s.get_meeting(mid)["minutes_template"] is None
        assert s.meetings.set_minutes_template(mid, "tecnica") is True
        assert s.get_meeting(mid)["minutes_template"] == "tecnica"
        assert s.meetings.set_minutes_template(mid, "tecnica") is False
        revs = s._q("SELECT before, after FROM revisions WHERE entity = 'meeting' AND field = 'minutes_template' AND entity_id = ?", (mid,))
        assert [tuple(r) for r in revs] == [(None, "tecnica")]
    assert down.downgrade(tmp_path, 12) == list(range(MAIN_SCHEMA_VERSION, 12, -1))
    with sqlite3.connect(tmp_path / "listener.db") as conn:
        cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(meetings)")}
        assert "minutes_template" not in cols
        assert conn.execute("SELECT title FROM meetings WHERE id = ?", (mid,)).fetchall() == [("Reunião v12",)]


def test_templates_customize_reset_and_inject_into_minutes_prompt_with_memo(store: Store) -> None:
    items = minutes_templates.list_templates(store)
    assert [i["id"] for i in items] == ["padrao", "one_on_one", "tecnica", "cliente", "entrevista"]
    assert minutes_templates.resolve_template(store, None).version_suffix == ""
    assert minutes_templates.resolve_template(store, "padrao").guidance == ""
    with pytest.raises(ValueError, match="modelo de ata desconhecido"):
        minutes_templates.normalize_template_id("invalido")
    with pytest.raises(ValueError, match="passam de"):
        minutes_templates.save_template_guidance(store, "tecnica", "x" * (minutes_templates.MAX_GUIDANCE_CHARS + 1))

    saved = minutes_templates.save_template_guidance(store, "tecnica", "Liste ADRs e riscos de latência.")
    assert saved["is_custom"] is True and saved["guidance"] == "Liste ADRs e riscos de latência."
    resolved = minutes_templates.resolve_template(store, "tecnica")
    assert resolved.version_suffix.startswith("+tpl:tecnica+u")

    # roda job llm de ata com modelo 'tecnica' + minutes.memo composto
    store.providers.update_provider("gemini", api_key="fake-key")
    store.set_setting("minutes.memo", "Seja direto em tópicos curtos.")
    mid = store.create_meeting("Arquitetura API", "teams", None, "Ana", minutes_template="tecnica")
    store.finish_meeting(mid, 60_000, MeetingStatus.PROCESSED)
    pjob = store.jobs.enqueue(mid)
    store.core.execute("UPDATE processing_jobs SET status = ? WHERE id = ?", (str(JobStatus.DONE), pjob))
    store.segments.insert_segments([
        SegmentInsert(mid, pjob, "L", 0, 5000, "Vamos adotar SQLite WAL para latência baixa.", str(Attribution.CHANNEL),
                      str(SegmentSource.FINAL), None, None, None, None, None, None),
    ])
    ljid = llm_steps.enqueue_llm_job(store, mid, [JobStep.MINUTES], pjob, requested=True)
    assert ljid is not None
    job = store.jobs.claim(pid=1, kinds=(store.jobs.get(ljid)["kind"],))
    assert job is not None
    fake = FakeProvider()
    runner = llm_steps.LlmJobRunner(store, job, config=LlmJobConfig.from_store(store), provider=fake, heartbeat_thread=False)
    assert runner.run() == JobStatus.DONE
    sent = fake.calls(LlmTask.MINUTES)[0].messages[1].text
    assert "Liste ADRs e riscos de latência." in sent and "Seja direto em tópicos curtos." in sent
    summary = store.summaries.current(mid, SummaryKind.MINUTES)
    assert summary is not None and "+tpl:tecnica+u" in str(summary["prompt_version"])
    assert json.loads(str(summary["data_json"]))["_template"] == "tecnica"

    reset = minutes_templates.reset_template_guidance(store, "tecnica")
    assert reset["is_custom"] is False and minutes_templates.resolve_template(store, "tecnica").version_suffix == "+tpl:tecnica"


def test_guidance_never_leaks_to_debug_logs_and_empty_restores_default(store: Store, caplog: pytest.LogCaptureFixture) -> None:
    sample_guidance = "CONFIDENCIAL-CLIENTE-JOAO-SILVA-CONTRATO-XPTO"
    with caplog.at_level(logging.DEBUG, logger="listener"):
        minutes_templates.save_template_guidance(store, "cliente", sample_guidance)
    assert sample_guidance not in caplog.text and "JOAO-SILVA" not in caplog.text
    # salvar vazio em modelo não-padrão restaura o padrão e remove a chave de settings
    restored = minutes_templates.save_template_guidance(store, "cliente", "   ")
    assert restored["is_custom"] is False
    assert restored["guidance"] == minutes_templates.TEMPLATES_BY_ID["cliente"].default_guidance
    assert store.core.q("SELECT value FROM settings WHERE key = ?", ("minutes_template.cliente",)) == []


def test_default_padrao_keeps_prompt_clean_and_regeneration_supersedes(store: Store) -> None:
    store.providers.update_provider("gemini", api_key="fake-key")
    mid = store.create_meeting("Semanal Produto", "teams", None, "Bia")
    store.finish_meeting(mid, 60_000, MeetingStatus.PROCESSED)
    pjob = store.jobs.enqueue(mid)
    store.core.execute("UPDATE processing_jobs SET status = ? WHERE id = ?", (str(JobStatus.DONE), pjob))
    store.segments.insert_segments([
        SegmentInsert(mid, pjob, "L", 0, 5000, "Vamos alinhar a entrega da sprint.", str(Attribution.CHANNEL),
                      str(SegmentSource.FINAL), None, None, None, None, None, None),
    ])

    def _run_minutes() -> FakeProvider:
        ljid = llm_steps.enqueue_llm_job(store, mid, [JobStep.MINUTES], pjob, requested=True)
        assert ljid is not None
        job = store.jobs.claim(pid=1, kinds=(store.jobs.get(ljid)["kind"],))
        assert job is not None
        fake = FakeProvider()
        runner = llm_steps.LlmJobRunner(store, job, config=LlmJobConfig.from_store(store), provider=fake, heartbeat_thread=False)
        assert runner.run() == JobStatus.DONE
        return fake

    fake_default = _run_minutes()
    sent = fake_default.calls(LlmTask.MINUTES)[0].messages[1].text
    assert "Modelo de ata escolhido" not in sent
    s1 = store.summaries.current(mid, SummaryKind.MINUTES)
    assert s1 is not None and s1["prompt_version"] == f"minutes/{minutes_prompt.PROMPT_VERSION}"
    assert "_template" not in json.loads(str(s1["data_json"]))

    # trocar para cliente e regenerar: ata antiga vira superada e nova grava _template
    store.meetings.set_minutes_template(mid, "cliente")
    _run_minutes()
    s2 = store.summaries.current(mid, SummaryKind.MINUTES)
    assert s2 is not None and s2["id"] != s1["id"]
    assert json.loads(str(s2["data_json"]))["_template"] == "cliente"
    old_row = store.core.q("SELECT status FROM summaries WHERE id = ?", (s1["id"],))[0]
    assert old_row["status"] == str(SummaryStatus.SUPERSEDED)


def test_hierarchical_minutes_receives_template_guidance(store: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    store.providers.update_provider("gemini", api_key="fake-key")
    mid = store.create_meeting("Longa Técnica", "teams", None, "Carlos", minutes_template="tecnica")
    store.finish_meeting(mid, 600_000, MeetingStatus.PROCESSED)
    pjob = store.jobs.enqueue(mid)
    store.core.execute("UPDATE processing_jobs SET status = ? WHERE id = ?", (str(JobStatus.DONE), pjob))
    store.segments.insert_segments([
        SegmentInsert(mid, pjob, "L", i * 5000, (i + 1) * 5000, f"Discussão técnica longa bloco {i} " + ("arquitetura " * 40),
                      str(Attribution.CHANNEL), str(SegmentSource.FINAL), None, None, None, None, None, None)
        for i in range(18)
    ])
    ljid = llm_steps.enqueue_llm_job(store, mid, [JobStep.MINUTES], pjob, requested=True)
    assert ljid is not None
    job = store.jobs.claim(pid=1, kinds=(store.jobs.get(ljid)["kind"],))
    assert job is not None
    fake = FakeProvider()
    runner = llm_steps.LlmJobRunner(store, job, config=LlmJobConfig.from_store(store), provider=fake, heartbeat_thread=False)
    monkeypatch.setattr(runner, "_window", lambda strong=True: 1500)
    assert runner.run() == JobStatus.DONE
    calls = fake.calls(LlmTask.MINUTES)
    # >= 2 blocos no map + 1 reduce
    assert len(calls) >= 3
    expected_guidance = minutes_templates.TEMPLATES_BY_ID["tecnica"].default_guidance
    for call in calls:
        assert expected_guidance in call.messages[1].text
