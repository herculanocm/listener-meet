"""Testes de briefing pré-reunião, reconciliação de ações, aprendizado contínuo e glossário no serviço local (Lote W1.5, D-126)."""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from listener.model import ActionStatus, JobKind, JobStatus, MeetingStatus, SummaryKind
from listener.service import ServiceRuntime, ServiceServer
from listener.store import Store
from listener.store.actions import ActionInsert
from listener.store.segments import SegmentInsert
from listener.store.summaries import SummaryInsert
from tests.log_privacy import F510_ALLOWED_CALLS, F520_FORBIDDEN, FORBIDDEN, leaks
from tests.test_service_api import TEST_AUTH, _req, svc  # noqa: F401


def _json_req(server: ServiceServer, method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, Any]:
    return _req(server, method, path, body, auth=TEST_AUTH)


def test_preflight_briefing_resolves_names_and_hides_private_fields(svc: tuple[ServiceServer, ServiceRuntime, Store]) -> None:  # noqa: F811
    server, _rt, store = svc
    bruno_id = store.people.create_person("Bruno Silva", "segredo@ex.com", "PM", "Acme", notes="nota privada")
    mid = store.create_meeting("Comitê Produto", "ms-teams.exe", None, "Bruno Silva")
    store.finish_meeting(mid, 1200, MeetingStatus.PROCESSED)
    jid = store.jobs.enqueue(mid, JobKind.MEETING)
    store.jobs.claim(pid=1, kinds=("meeting",))
    store.jobs.finish(jid, JobStatus.DONE)
    sid = store.summaries.insert(SummaryInsert(
        mid, SummaryKind.MINUTES,
        json.dumps({"open_points": [{"text": "Definir SLA de entrega"}], "decisions": [{"text": "Adotar escopo enxuto"}]}),
        "Ata", "gemini", "m", "minutes/2.2", jid, None, "pt-BR",
    ))
    store.actions.insert_many([
        ActionInsert(mid, sid, "Enviar contrato final", "Bruno Silva", bruno_id, "2020-01-10", 100, jid, None, ActionStatus.OPEN),
        ActionInsert(mid, sid, "Revisar cronograma", "Bruno Silva", bruno_id, "2099-12-31", 200, jid, None, ActionStatus.OPEN),
    ])

    code, data = _json_req(server, "POST", "/api/recording/briefing", {"participants": "Bruno Silva"})
    assert code == 200
    assert data["resolved_person_ids"] == [bruno_id]
    b = data["briefing"]
    assert b is not None
    assert len(b["overdue_actions"]) == 1 and b["overdue_actions"][0]["text"] == "Enviar contrato final"
    assert len(b["open_actions"]) == 1 and b["open_actions"][0]["text"] == "Revisar cronograma"
    assert b["open_points"] == [{"text": "Definir SLA de entrega", "meeting_title": "Comitê Produto"}]
    assert b["decisions"] == [{"text": "Adotar escopo enxuto", "meeting_title": "Comitê Produto"}]
    assert "Enviar contrato final" in b["suggested_goal"]
    raw_dump = json.dumps(data, ensure_ascii=False)
    assert "segredo@ex.com" not in raw_dump and "nota privada" not in raw_dump

    code_empty, empty_data = _json_req(server, "POST", "/api/recording/briefing", {"participants": "Desconhecido"})
    assert code_empty == 200 and empty_data["resolved_person_ids"] == [] and empty_data["briefing"] is None


def test_action_reconciliation_accept_and_ignore_respect_cp3(svc: tuple[ServiceServer, ServiceRuntime, Store]) -> None:  # noqa: F811
    server, _rt, store = svc
    bruno_id = store.people.create_person("Bruno", "b@ex.com", "PM", "Acme")
    m1 = store.create_meeting("Planejamento", "ms-teams.exe", None, None)
    store.finish_meeting(m1, 1000, MeetingStatus.PROCESSED)
    j1 = store.jobs.enqueue(m1, JobKind.MEETING)
    store.jobs.claim(pid=1, kinds=("meeting",))
    store.jobs.finish(j1, JobStatus.DONE)
    s1 = store.summaries.insert(SummaryInsert(m1, SummaryKind.MINUTES, "{}", "Ata 1", "gemini", "m", "minutes/2.2", j1, None, "pt-BR"))
    a1, a2 = store.actions.insert_many([
        ActionInsert(m1, s1, "Subir orçamento aprovado", "Bruno", bruno_id, None, 100, j1, None, ActionStatus.OPEN),
        ActionInsert(m1, s1, "Agendar call extra", "Bruno", bruno_id, None, 200, j1, None, ActionStatus.OPEN),
    ])

    m2 = store.create_meeting("Follow-up", "ms-teams.exe", None, None)
    store.finish_meeting(m2, 1500, MeetingStatus.PROCESSED)
    j2 = store.jobs.enqueue(m2, JobKind.MEETING)
    store.jobs.claim(pid=1, kinds=("meeting",))
    store.jobs.finish(j2, JobStatus.DONE)
    store.segments.insert_segments([
        SegmentInsert(m2, j2, "R", 42_000, 45_000, "Já subimos o orçamento.", "pyannote", "final", person_id=bruno_id),
    ])
    seg_id = int(store.segments.list_segments_light(m2)[0]["id"])
    payload = {
        "resolved_actions": [
            {"action_id": a1, "status": "feita", "reason": "Bruno confirmou envio", "segment_ids": [seg_id],
             "text": "Subir orçamento aprovado", "owner": "Bruno", "meeting_title": "Planejamento"},
            {"action_id": a2, "status": "descartada", "reason": "Decidiram não fazer", "segment_ids": [],
             "text": "Agendar call extra", "owner": "Bruno", "meeting_title": "Planejamento"},
        ]
    }
    store.summaries.insert(SummaryInsert(
        m2, SummaryKind.MINUTES, json.dumps(payload), "Ata 2", "gemini", "m", "minutes/2.2", j2, None, "pt-BR",
    ))

    code, detail = _json_req(server, "GET", f"/api/meetings/{m2}")
    assert code == 200 and len(detail["action_proposals"]) == 2
    assert detail["action_proposals"][0]["segments"] == [{"segment_id": seg_id, "t_start_ms": 42_000}]
    assert str((store.actions.get(a1) or {})["status"]) == str(ActionStatus.OPEN)
    assert str((store.actions.get(a2) or {})["status"]) == str(ActionStatus.OPEN)

    code_acc, acc = _json_req(server, "POST", f"/api/meetings/{m2}/proposals/{a1}/accept", {})
    assert code_acc == 200 and acc["written"] is True and acc["status"] == "feita"
    assert len(acc["action_proposals"]) == 1
    assert str((store.actions.get(a1) or {})["status"]) == str(ActionStatus.DONE)
    assert any(j["meeting_id"] == m1 and j["kind"] == str(JobKind.INDEX) for j in store.jobs.list_jobs(limit=20))

    code_ign, ign = _json_req(server, "POST", f"/api/meetings/{m2}/proposals/{a2}/ignore", {})
    assert code_ign == 200 and ign["ignored"] is True and ign["action_proposals"] == []
    assert str((store.actions.get(a2) or {})["status"]) == str(ActionStatus.OPEN)


def test_learning_memos_and_glossary_promotion(svc: tuple[ServiceServer, ServiceRuntime, Store]) -> None:  # noqa: F811
    server, _rt, store = svc
    code_s, bundle = _json_req(server, "GET", "/api/settings")
    assert code_s == 200 and "learning" in bundle
    assert any(p["task"] == "minutes_memo" and p["label"] == "Memorando da ata" for p in bundle["prompts"])
    assert any(s["key"] == "minutes.learn" and s["category"] == "llm" for s in bundle["settings"])

    code_long, err_long = _json_req(server, "PUT", "/api/learning/memo/minutes", {"memo": "x" * 601})
    assert code_long == 400 and "600" in err_long["error"]

    code_put, state = _json_req(server, "PUT", "/api/learning/memo/minutes", {"memo": "Preferir tópicos curtos.", "learn": False})
    assert code_put == 200 and state["minutes"]["memo"] == "Preferir tópicos curtos." and state["minutes"]["learn"] is False

    code_clr, state_clr = _json_req(server, "PUT", "/api/learning/memo/minutes", {"memo": ""})
    assert code_clr == 200 and state_clr["minutes"]["memo"] == ""

    code_sug, state_sug = _json_req(server, "PUT", "/api/learning/memo/suggest", {"memo": "Ser direto nas falas."})
    assert code_sug == 200 and state_sug["suggest"]["memo"] == "Ser direto nas falas."

    mid = store.create_meeting("Migração pyside", "ms-teams.exe", None, None)
    sid = store.summaries.insert(SummaryInsert(mid, SummaryKind.MINUTES, "{}", "Revisar pyside e fastapi.", "gemini", "m",
                                               "minutes/2.2", None, None, "pt-BR"))
    store.summaries.set_text_edited(sid, "Revisar PySide6 e FastAPI.")

    code_learn, learn_state = _json_req(server, "GET", "/api/learning")
    assert code_learn == 200
    terms = {item["term"] for item in learn_state["corrected_terms"]}
    assert "PySide6" in terms and learn_state["glossary"] == ""

    code_prom, prom = _json_req(server, "POST", "/api/learning/glossary/promote", {"term": "PySide6"})
    assert code_prom == 200 and prom["promoted"] is True and "PySide6" in prom["glossary"]
    assert "PySide6" not in {item["term"] for item in prom["corrected_terms"]}

    code_dup, dup = _json_req(server, "POST", "/api/learning/glossary/promote", {"term": "PySide6"})
    assert code_dup == 200 and dup["promoted"] is False


def test_copilot_routes_preserve_log_privacy(svc: tuple[ServiceServer, ServiceRuntime, Store], caplog: Any) -> None:  # noqa: F811
    server, _rt, store = svc
    caplog.set_level(logging.DEBUG)
    root = Path(__file__).resolve().parent.parent
    assert leaks(root / "listener" / "service" / "copilot_api.py", FORBIDDEN | F520_FORBIDDEN, allowed=F510_ALLOWED_CALLS) == []

    pid = store.people.create_person("NomeSecreto", "segredo@ex.com", "PM", "Acme")
    m1 = store.create_meeting("TituloSecreto", "ms-teams.exe", None, None)
    s1 = store.summaries.insert(SummaryInsert(m1, SummaryKind.MINUTES, "{}", "Ata TextoSecretoAta", "gemini", "m",
                                              "minutes/2.2", None, None, "pt-BR"))
    store.summaries.set_text_edited(s1, "Ata TermoSecretoX9")
    a1 = store.actions.insert_many([ActionInsert(m1, s1, "AcaoSecreta", "NomeSecreto", pid, None, 100, None, None, ActionStatus.OPEN)])[0]
    m2 = store.create_meeting("ProximaSecreto", "ms-teams.exe", None, None)
    payload = {"resolved_actions": [{"action_id": a1, "status": "feita", "reason": "RazaoSecreta", "segment_ids": []}]}
    store.summaries.insert(SummaryInsert(m2, SummaryKind.MINUTES, json.dumps(payload), "Ata 2", "gemini", "m",
                                         "minutes/2.2", None, None, "pt-BR"))

    _json_req(server, "POST", "/api/recording/briefing", {"participants": "NomeSecreto"})
    _json_req(server, "POST", f"/api/meetings/{m2}/proposals/{a1}/accept", {})
    _json_req(server, "PUT", "/api/learning/memo/minutes", {"memo": "TextoSecretoMemo"})
    _json_req(server, "POST", "/api/learning/glossary/promote", {"term": "TermoSecretoX9"})

    joined = caplog.text
    for secret in ("NomeSecreto", "segredo@ex.com", "TextoSecretoAta", "TermoSecretoX9", "TextoSecretoMemo", "AcaoSecreta"):
        assert secret not in joined
