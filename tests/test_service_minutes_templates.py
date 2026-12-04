"""Testes de serviço HTTP da F6.10: rotas `/api/minutes-templates`, `PATCH /meetings/{id}` e `/generate`."""
from __future__ import annotations

import http.client
import json
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import pytest

from listener.llm import minutes_templates
from listener.model import Attribution, JobStatus, MeetingStatus, SegmentSource, SummaryKind, SummaryStatus
from listener.service.runtime import ServiceRuntime
from listener.service.server import ServiceServer
from listener.store import Store
from listener.store.segments import SegmentInsert
from listener.store.summaries import SummaryInsert
from tests.fake_platform import FakePlatform

TEST_AUTH = "tok-f610-test"


@pytest.fixture
def svc(tmp_path: Path) -> Iterator[tuple[ServiceServer, ServiceRuntime, Store]]:
    store = Store(tmp_path / "db")
    rt = ServiceRuntime(store, FakePlatform(tmp_path / "plat"))
    server = ServiceServer(rt, token=TEST_AUTH, port=0)
    th = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    th.start()
    try:
        yield server, rt, store
    finally:
        server.shutdown()
        server.server_close()
        th.join(timeout=3)
        rt.shutdown()
        store.close()


def _req(server: ServiceServer, method: str, path: str, body: Any = None, *, auth: str | None = TEST_AUTH) -> tuple[int, Any]:
    parsed = urlparse(server.base_url)
    conn = http.client.HTTPConnection(parsed.hostname or "127.0.0.1", parsed.port or 80, timeout=5)
    data = None if body is None else json.dumps(body).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if auth is not None:
        headers["Authorization"] = f"Bearer {auth}"
    try:
        conn.request(method, path, body=data, headers=headers)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8", errors="replace")
        return resp.status, json.loads(raw) if raw.startswith("{") else raw
    finally:
        conn.close()


def test_minutes_templates_crud_and_validation(svc: tuple[ServiceServer, ServiceRuntime, Store]) -> None:
    server, _rt, _store = svc
    assert _req(server, "GET", "/api/minutes-templates", auth=None)[0] == 401
    code, listed = _req(server, "GET", "/api/minutes-templates")
    assert code == 200 and len(listed["templates"]) == 5
    code, _ = _req(server, "PUT", "/api/minutes-templates/desconhecido", {"guidance": "teste"})
    assert code == 400
    code, _ = _req(server, "PUT", "/api/minutes-templates/tecnica", {"guidance": "x" * (minutes_templates.MAX_GUIDANCE_CHARS + 1)})
    assert code == 400
    code, _ = _req(server, "POST", "/api/minutes-templates/desconhecido/reset", {})
    assert code == 400
    code, saved = _req(server, "PUT", "/api/minutes-templates/one_on_one", {"guidance": "Focar em carreira e 1:1."})
    assert code == 200 and saved["template"]["is_custom"] is True
    code, reset = _req(server, "POST", "/api/minutes-templates/one_on_one/reset", {})
    assert code == 200 and reset["template"]["is_custom"] is False


def test_meeting_template_patch_and_generate_override(svc: tuple[ServiceServer, ServiceRuntime, Store]) -> None:
    server, _rt, store = svc
    store.providers.update_provider("gemini", api_key="fake-key-f610")
    mid = store.create_meeting("Revisão Cliente", "teams", None, "João")
    store.finish_meeting(mid, 30_000, MeetingStatus.PROCESSED)
    jid = store.jobs.enqueue(mid)
    store.core.execute("UPDATE processing_jobs SET status = ? WHERE id = ?", (str(JobStatus.DONE), jid))
    store.segments.insert_segments([
        SegmentInsert(mid, jid, "L", 0, 4000, "Vamos fechar o prazo na sexta.", str(Attribution.CHANNEL),
                      str(SegmentSource.FINAL), None, None, None, None, None, None),
    ])
    # data_json não-objeto ("null") não pode quebrar GET /api/meetings/{id} (C1)
    store.summaries.insert(SummaryInsert(
        meeting_id=mid, kind=SummaryKind.MINUTES, data_json="null", text_llm="ata legada",
        provider="fake", model="fake", prompt_version="minutes/2.2", job_id=jid, call_id=None,
        language="pt", status=SummaryStatus.CURRENT,
    ))
    code, detail = _req(server, "GET", f"/api/meetings/{mid}")
    assert code == 200 and detail["minutes_template"] == "padrao"
    assert detail["summaries"]["minutes"]["template"] == "padrao"

    # ata com _template explícito retorna no detalhe
    store.summaries.insert(SummaryInsert(
        meeting_id=mid, kind=SummaryKind.MINUTES, data_json=json.dumps({"_template": "tecnica"}), text_llm="ata técnica",
        provider="fake", model="fake", prompt_version="minutes/2.2+tpl:tecnica", job_id=jid, call_id=None,
        language="pt", status=SummaryStatus.CURRENT,
    ))
    code, detail2 = _req(server, "GET", f"/api/meetings/{mid}")
    assert code == 200 and detail2["summaries"]["minutes"]["template"] == "tecnica"

    code, patched = _req(server, "PATCH", f"/api/meetings/{mid}", {"minutes_template": "cliente"})
    assert code == 200 and patched["minutes_template"] == "cliente"
    code, _ = _req(server, "PATCH", f"/api/meetings/{mid}", {"minutes_template": "nao_existe"})
    assert code == 400
    code, _ = _req(server, "POST", f"/api/meetings/{mid}/generate", {"species": "minutes", "mode": "now", "template": "invalido"})
    assert code == 400
    code, gen = _req(server, "POST", f"/api/meetings/{mid}/generate", {"species": "minutes", "mode": "now", "template": "tecnica"})
    assert code == 200 and not gen["refused"]
    assert store.get_meeting(mid)["minutes_template"] == "tecnica"


def test_recording_start_accepts_and_validates_minutes_template(svc: tuple[ServiceServer, ServiceRuntime, Store]) -> None:
    server, _rt, store = svc
    code, _ = _req(server, "POST", "/api/recording/start", {"title": "Inválido", "minutes_template": "nao_existe"})
    assert code == 400
    code, started = _req(server, "POST", "/api/recording/start", {"title": "1:1 Mensal", "minutes_template": "one_on_one"})
    assert code == 200 and started["meeting_id"]
    mid = int(started["meeting_id"])
    assert store.get_meeting(mid)["minutes_template"] == "one_on_one"
    code, _ = _req(server, "POST", "/api/recording/stop", {})
    assert code == 200
