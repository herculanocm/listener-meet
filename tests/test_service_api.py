"""Testes do serviço local HTTP/SSE (`listener/service/`, F6 / D-126): autenticação, origem, onboarding, gravação,
reuniões, revisão inline, pessoas/vozes desconhecidas (U-007), busca, ações, fila, configurações (CP8) e backup (U-010)."""
from __future__ import annotations

import ast
import base64
import io
import json
import logging
import queue
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from listener.capture.audio import encode_flac
from listener.model import ActionStatus, Attribution, ClusterStatus, MeetingStatus, SegmentSource, SummaryKind
from listener.service import EventBus, ServiceRuntime, ServiceServer
from listener.store import Store
from listener.store.actions import ActionInsert
from listener.store.segments import ClusterInsert, SegmentInsert
from listener.store.summaries import SummaryInsert
from tests.fake_platform import FakePlatform

TEST_AUTH = "unit-session-key"


@pytest.fixture
def svc(store: Store, tmp_path: Path) -> Iterator[tuple[ServiceServer, ServiceRuntime, Store]]:
    plat = FakePlatform(tmp_path / "plat")
    rt = ServiceRuntime(store, plat)
    ui_dir = tmp_path / "ui"
    ui_dir.mkdir()
    (ui_dir / "index.html").write_text("<html><body>listener-meet</body></html>", encoding="utf-8")
    server = ServiceServer(rt, port=0, token=TEST_AUTH, ui_dir=ui_dir)
    t = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    t.start()
    try:
        yield server, rt, store
    finally:
        server.shutdown()
        server.server_close()
        rt.shutdown()
        t.join(timeout=2.0)


def _req(server: ServiceServer, method: str, path: str, body: dict[str, Any] | None = None, *,
         auth: str | None = TEST_AUTH, origin: str | None = "http://127.0.0.1:5173") -> tuple[int, Any]:
    headers: dict[str, str] = {}
    if auth is not None:
        headers["Authorization"] = f"Bearer {auth}"
    if origin is not None:
        headers["Origin"] = origin
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{server.base_url}{path}", data=data, headers=headers, method=method)  # noqa: S310
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:  # noqa: S310
            raw = resp.read()
            ctype = resp.headers.get("Content-Type", "")
            return resp.status, json.loads(raw.decode("utf-8")) if "json" in ctype else raw
    except urllib.error.HTTPError as err:
        raw = err.read()
        return err.code, json.loads(raw.decode("utf-8"))


def _wait_event(q: Any, want: str, pred: Any = None, timeout: float = 3.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            msg = q.get(timeout=0.05)
        except queue.Empty:
            continue
        if msg is not None and msg.event == want and (pred is None or pred(msg.data)):
            return msg.data
    raise AssertionError(f"evento {want!r} não chegou em {timeout}s")


def _seed_meeting(store: Store) -> tuple[int, int, int]:
    me_id = store.upsert_me("Ana", "ana@ex.com", "Diretora", "Acme")
    other_id = store.people.create_person("Bruno", "bruno@ex.com", "Gerente", "Acme")
    mid = store.create_meeting("Alinhamento Q4", "ms-teams.exe", None, "Bruno", language="pt-BR", goal="Fechar escopo")
    samples = (np.sin(np.linspace(0, 80, 16000)).astype(np.float32) * 0.2)
    store.insert_chunk(mid, "L", 0, 0, 16000, 16000, 0, encode_flac(samples, 16000))
    store.insert_chunk(mid, "R", 0, 0, 16000, 16000, 0, encode_flac(samples, 16000))
    store.finish_meeting(mid, 1000, MeetingStatus.PROCESSED)
    jid = store.jobs.enqueue(mid)
    vec = np.ones(8, dtype=np.float32)
    cids = store.segments.insert_clusters([
        ClusterInsert(mid, jid, "R", "SPEAKER_00", 800, vec, "fake-emb", ClusterStatus.UNNAMED, None, None, None),
    ])
    cid = cids["SPEAKER_00"]
    store.segments.insert_segments([
        SegmentInsert(mid, jid, "L", 0, 400, "Vamos fechar o orçamento hoje.", str(Attribution.CHANNEL),
                      str(SegmentSource.FINAL), None, None, me_id, "Diretora", None, None),
        SegmentInsert(mid, jid, "R", 450, 950, "Combinado, mando a planilha amanhã.", str(Attribution.PYANNOTE),
                      str(SegmentSource.FINAL), "SPEAKER_00", cid, None, None, None, None),
    ])
    sid = store.summaries.insert(SummaryInsert(
        meeting_id=mid, kind=SummaryKind.MINUTES, data_json="{}", text_llm="## Decisões\n- Orçamento aprovado [00:00]",
        provider="gemini", model="gemini-fake", prompt_version="minutes/1.0", job_id=jid, call_id=None, language="pt-BR",
    ))
    store.actions.insert_many([ActionInsert(
        meeting_id=mid, summary_id=sid, text="Enviar planilha revisada", owner_text="Bruno",
        owner_person_id=other_id, due="2020-01-01", t_ms=500, segment_id=None, job_id=jid, status=ActionStatus.OPEN,
    )])
    store.add_marker(mid, 450, "Compromisso de entrega")
    return mid, cid, other_id


def test_auth_and_origin_guards(svc: tuple[ServiceServer, ServiceRuntime, Store]) -> None:
    server, _rt, _store = svc
    code, _ = _req(server, "GET", "/api/status", auth=None)
    assert code == 401
    code, _ = _req(server, "GET", "/api/status", auth="invalid")
    assert code == 401
    code, _ = _req(server, "GET", "/api/status", origin="https://evil.example")
    assert code == 403
    code, data = _req(server, "GET", "/api/status")
    assert code == 200 and data["ok"] is True and data["first_run"] is True
    code, html = _req(server, "GET", "/", auth=None)
    assert code == 200 and b"listener-meet" in html


def test_onboarding_and_about(svc: tuple[ServiceServer, ServiceRuntime, Store]) -> None:
    server, _rt, _store = svc
    code, data = _req(server, "POST", "/api/onboarding", {"name": "Carla", "role": "CTO", "theme": "dark"})
    assert code == 200 and data["first_run"] is False and data["me"]["name"] == "Carla"
    code, st = _req(server, "GET", "/api/status")
    assert code == 200 and st["first_run"] is False and st["theme"] == "dark"
    code, ab = _req(server, "GET", "/api/about")
    assert code == 200 and ab["name"] == "listener-meet" and len(ab["credits"]) > 5


def _check_actions_and_people(server: ServiceServer, bruno_id: int) -> None:
    code, acts = _req(server, "GET", "/api/actions")
    assert code == 200 and acts["total"] == 1 and acts["overdue_count"] == 1
    aid = acts["actions"][0]["id"]
    code, _ = _req(server, "PATCH", f"/api/actions/{aid}", {"status": "feita"})
    assert code == 200
    code, acts_after = _req(server, "GET", "/api/actions")
    assert code == 200 and acts_after["total"] == 0

    code, created = _req(server, "POST", "/api/people", {"name": "Bruno Duplicado", "role": "Gerente"})
    assert code == 200
    code, merged = _req(server, "POST", "/api/people/merge", {"source_id": created["id"], "target_id": bruno_id})
    assert code == 200 and merged["merged"] is True


def test_meetings_review_people_and_actions_end_to_end(svc: tuple[ServiceServer, ServiceRuntime, Store]) -> None:
    server, _rt, store = svc
    mid, cid, bruno_id = _seed_meeting(store)
    code, listed = _req(server, "GET", "/api/meetings")
    assert code == 200 and listed["total"] == 1 and listed["meetings"][0]["pending_voices"] == 1
    code, detail = _req(server, "GET", f"/api/meetings/{mid}")
    assert code == 200 and detail["title"] == "Alinhamento Q4" and len(detail["actions"]) == 1
    code, tr = _req(server, "GET", f"/api/meetings/{mid}/transcript")
    assert code == 200 and len(tr["rows"]) == 2
    code, tl = _req(server, "GET", f"/api/meetings/{mid}/timeline")
    assert code == 200 and len(tl["lanes"]) == 2 and len(tl["markers"]) == 1
    code, wav = _req(server, "GET", f"/api/meetings/{mid}/audio")
    assert code == 200 and wav[:4] == b"RIFF"
    code, wf = _req(server, "GET", f"/api/meetings/{mid}/waveform?bars=40")
    assert code == 200 and len(wf["peaks"]) > 0
    code, exp = _req(server, "POST", f"/api/meetings/{mid}/export", {"format": "md"})
    assert code == 200 and "Alinhamento Q4" in exp["content"]
    code, unk = _req(server, "GET", "/api/people/unknown")
    assert code == 200 and unk["total_clusters"] == 1
    code, rev = _req(server, "GET", f"/api/meetings/{mid}/review")
    assert code == 200 and rev["pending_count"] == 1
    code, clip = _req(server, "GET", f"/api/meetings/{mid}/review/sample/{cid}")
    assert code == 200 and clip[:4] == b"RIFF"
    code, confirmed = _req(server, "POST", f"/api/meetings/{mid}/review/confirm", {"cluster_id": cid, "person_id": bruno_id})
    assert code == 200 and confirmed["review"]["pending_count"] == 0
    code, _ = _req(server, "POST", f"/api/meetings/{mid}/review/finish")
    assert code == 200
    _check_actions_and_people(server, bruno_id)


def test_settings_prompts_presets_queue_and_storage(svc: tuple[ServiceServer, ServiceRuntime, Store]) -> None:
    server, _rt, store = svc
    store.upsert_me("Ana")
    code, cfg = _req(server, "GET", "/api/settings")
    assert code == 200 and any(s["key"] == "ui.theme" for s in cfg["settings"])

    code, updated = _req(server, "PATCH", "/api/settings", {"settings": {"ui.theme": "dark", "ui.playback_rate": "1.5"}})
    assert code == 200
    assert next(s["value"] for s in updated["settings"] if s["key"] == "ui.theme") == "dark"

    code, bad = _req(server, "PATCH", "/api/settings", {"settings": {"ui.theme": "neon"}})
    assert code == 400 and "error" in bad

    code, pr = _req(server, "POST", "/api/presets", {"name": "Meet Escritório", "source_kind": "system"})
    assert code == 200 and any(p["name"] == "Meet Escritório" for p in pr["presets"])

    code, q = _req(server, "POST", "/api/queue/pause")
    assert code == 200 and q["paused_manual"] is True
    code, q = _req(server, "POST", "/api/queue/resume")
    assert code == 200 and q["paused_manual"] is False

    code, st = _req(server, "GET", "/api/storage")
    assert code == 200 and st["main_bytes"] > 0 and st["schema_version"] >= 12

    code, bk = _req(server, "POST", "/api/storage/backup", {})
    assert code == 400 and "caminho completo" in bk["error"]
    code, bk = _req(server, "POST", "/api/storage/backup", {"target_dir": str(store.base_dir.parent / "copia")})
    assert code == 200 and bk["status"] == "running"
    deadline = time.monotonic() + 5
    while bk["status"] == "running" and time.monotonic() < deadline:
        time.sleep(0.02)
        code, bk = _req(server, "GET", "/api/storage/backup")
    assert code == 200 and bk["status"] == "done" and len(bk["files"]) >= 1


def test_recording_lifecycle_and_event_bus(svc: tuple[ServiceServer, ServiceRuntime, Store]) -> None:
    server, rt, store = svc
    store.upsert_me("Ana")
    sub = rt.bus.subscribe()
    code, started = _req(server, "POST", "/api/recording/start", {"title": "Daily", "source_kind": "system"})
    assert code == 200 and started["active"] is True and started["state"] == "recording"

    code, paused = _req(server, "POST", "/api/recording/pause")
    assert code == 200 and paused["paused"] is True

    code, muted = _req(server, "POST", "/api/recording/mute")
    assert code == 200 and muted["muted"] is True

    code, marked = _req(server, "POST", "/api/recording/mark", {"note": "Ponto importante"})
    assert code == 200 and marked["note"] == "Ponto importante"

    code, stopped = _req(server, "POST", "/api/recording/stop")
    assert code == 200 and stopped["meeting_id"] == started["meeting_id"]
    assert not sub.empty()
    rt.bus.unsubscribe(sub)


def test_event_bus_stream_and_close() -> None:
    bus = EventBus()
    assert bus.subscriber_count == 0
    q = bus.subscribe()
    assert bus.subscriber_count == 1
    bus.publish("recording.tick", {"elapsed_s": 1.2})
    bus.close()
    assert bus.subscriber_count == 0
    chunks = list(bus.stream(q, heartbeat_s=0.1))
    assert any(b"event: recording.tick" in c for c in chunks)


def test_status_layout_prefs_and_recording_goal(svc: tuple[ServiceServer, ServiceRuntime, Store]) -> None:
    """F6.3 (Contrato 15): `/api/status` expõe `meeting_split`/`sidebar_collapsed`; `/api/recording/goal` atualiza objetivo."""
    server, _rt, store = svc
    code, st = _req(server, "GET", "/api/status")
    assert code == 200 and st["meeting_split"] == 0.58 and st["sidebar_collapsed"] is False

    code, _ = _req(server, "PATCH", "/api/settings", {"settings": {"ui.meeting_split": "0.65", "ui.sidebar_collapsed": "1"}})
    assert code == 200
    code, st2 = _req(server, "GET", "/api/status")
    assert code == 200 and st2["meeting_split"] == 0.65 and st2["sidebar_collapsed"] is True

    code_idle, _ = _req(server, "POST", "/api/recording/goal", {"goal": "Sem gravação"})
    assert code_idle == 400

    store.upsert_me("Ana")
    code_start, started = _req(server, "POST", "/api/recording/start", {"title": "SLA", "source_kind": "system", "goal": "Inicial"})
    assert code_start == 200 and started["goal"] == "Inicial"
    mid = int(started["meeting_id"])

    code_g, g = _req(server, "POST", "/api/recording/goal", {"goal": "Fechar SLA 24h"})
    assert code_g == 200 and g == {"ok": True, "meeting_id": mid, "goal": "Fechar SLA 24h"}
    assert _req(server, "GET", "/api/recording/state")[1]["goal"] == "Fechar SLA 24h"
    assert (store.get_meeting(mid) or {})["goal"] == "Fechar SLA 24h"

    code_clr, clr = _req(server, "POST", "/api/recording/goal", {"goal": "   "})
    assert code_clr == 200 and clr["goal"] == ""
    assert (store.get_meeting(mid) or {})["goal"] is None
    assert _req(server, "POST", "/api/recording/stop")[0] == 200


def _assert_exported_short_names(server: ServiceServer, mid: int) -> None:
    code, exp_md = _req(server, "POST", f"/api/meetings/{mid}/export", {"format": "md"})
    assert code == 200 and "**Participantes:** Herculano Cunha Madureira, Ana Paula Silva, Ana Beatriz Costa" in exp_md["content"]
    for line in ("[00:00] Herculano: Oi pessoal.", "[00:00] Ana Paula: Oi, aqui é a primeira Ana.",
                 "[00:01] Ana Beatriz: E aqui é a segunda Ana.", "[00:02] Voz 3: Alguém sem perfil."):
        assert line in exp_md["content"]
    code, exp_txt = _req(server, "POST", f"/api/meetings/{mid}/export", {"format": "transcript_txt"})
    assert code == 200 and exp_txt["content"].splitlines() == [
        "[00:00] Herculano: Oi pessoal.", "[00:00] Ana Paula: Oi, aqui é a primeira Ana.",
        "[00:01] Ana Beatriz: E aqui é a segunda Ana.", "[00:02] Voz 3: Alguém sem perfil.",
    ]
    docx = pytest.importorskip("docx")
    code, exp_docx = _req(server, "POST", f"/api/meetings/{mid}/export", {"format": "docx"})
    assert code == 200 and exp_docx["content_b64"]
    doc_text = "\n".join(p.text for p in docx.Document(io.BytesIO(base64.b64decode(exp_docx["content_b64"]))).paragraphs)
    assert "Participantes: Herculano Cunha Madureira, Ana Paula Silva, Ana Beatriz Costa" in doc_text
    assert "[00:00] Herculano: Oi pessoal." in doc_text and "[00:00] Ana Paula: Oi, aqui é a primeira Ana." in doc_text
    assert "[00:01] Ana Beatriz: E aqui é a segunda Ana." in doc_text and "[00:02] Voz 3: Alguém sem perfil." in doc_text


def test_transcript_display_name_first_name_and_homonym_disambiguation(svc: tuple[ServiceServer, ServiceRuntime, Store]) -> None:
    """D-166/D-172: `display_name` e exportações (.md/.txt/.docx) exibem só o primeiro nome e desambiguam homônimos."""
    server, _rt, store = svc
    me_id = store.upsert_me("Herculano Cunha Madureira")
    ana1 = store.people.create_person("Ana Paula Silva")
    ana2 = store.people.create_person("Ana Beatriz Costa")
    mid = store.create_meeting("Alinhamento", "ms-teams.exe", None, None, language="pt-BR")
    store.finish_meeting(mid, 4000, MeetingStatus.PROCESSED)
    jid = store.jobs.enqueue(mid)
    vec = np.ones(8, dtype=np.float32)
    cids = store.segments.insert_clusters([
        ClusterInsert(mid, jid, "R", "SPEAKER_00", 800, vec, "fake-emb", ClusterStatus.CONFIRMED, ana1, 0.9, 0.2),
        ClusterInsert(mid, jid, "R", "SPEAKER_01", 800, vec, "fake-emb", ClusterStatus.CONFIRMED, ana2, 0.9, 0.2),
        ClusterInsert(mid, jid, "R", "SPEAKER_02", 800, vec, "fake-emb", ClusterStatus.UNNAMED, None, None, None),
    ])
    store.segments.insert_segments([
        SegmentInsert(mid, jid, "L", 0, 500, "Oi pessoal.", str(Attribution.CHANNEL), str(SegmentSource.FINAL),
                      None, None, me_id, None, None, None),
        SegmentInsert(mid, jid, "R", 600, 1200, "Oi, aqui é a primeira Ana.", str(Attribution.PYANNOTE), str(SegmentSource.FINAL),
                      "SPEAKER_00", cids["SPEAKER_00"], ana1, None, None, None),
        SegmentInsert(mid, jid, "R", 1300, 1900, "E aqui é a segunda Ana.", str(Attribution.PYANNOTE), str(SegmentSource.FINAL),
                      "SPEAKER_01", cids["SPEAKER_01"], ana2, None, None, None),
        SegmentInsert(mid, jid, "R", 2000, 2600, "Alguém sem perfil.", str(Attribution.PYANNOTE), str(SegmentSource.FINAL),
                      "SPEAKER_02", cids["SPEAKER_02"], None, None, None, None),
    ])
    code, tr = _req(server, "GET", f"/api/meetings/{mid}/transcript")
    assert code == 200
    assert [(r["name"], r["display_name"]) for r in tr["rows"]] == [
        ("Herculano Cunha Madureira", "Herculano"),
        ("Ana Paula Silva", "Ana Paula"),
        ("Ana Beatriz Costa", "Ana Beatriz"),
        ("Voz 3", "Voz 3"),
    ]
    _assert_exported_short_names(server, mid)


def test_people_and_review_confirm_new_support_nickname_without_log_leaks(
    svc: tuple[ServiceServer, ServiceRuntime, Store], caplog: pytest.LogCaptureFixture,
) -> None:
    """F6.14: `POST/PATCH/GET /api/people` e `review/confirm` (`mode="new"`) suportam `nickname` sem vazar no log."""
    server, _rt, store = svc
    caplog.set_level(logging.DEBUG, logger="listener")
    code, created = _req(server, "POST", "/api/people", {"name": "Juliana Moura", "role": "PM", "nickname": "JuSecreta"})
    assert code == 200 and created["person"]["nickname"] == "JuSecreta"
    pid = int(created["id"])

    code, listed = _req(server, "GET", "/api/people")
    assert code == 200 and next(p for p in listed["people"] if p["id"] == pid)["nickname"] == "JuSecreta"

    # Omitir `nickname` no PATCH preserva o apelido existente
    code, kept = _req(server, "PATCH", f"/api/people/{pid}", {"role": "Head"})
    assert code == 200 and kept["person"]["role"] == "Head" and kept["person"]["nickname"] == "JuSecreta"

    # String vazia e `null` limpam o apelido (nunca grava "None")
    code, cleared = _req(server, "PATCH", f"/api/people/{pid}", {"nickname": ""})
    assert code == 200 and not cleared["person"].get("nickname")
    assert _req(server, "PATCH", f"/api/people/{pid}", {"nickname": "JujuSecreta"})[0] == 200
    code, nulled = _req(server, "PATCH", f"/api/people/{pid}", {"nickname": None})
    assert code == 200 and not nulled["person"].get("nickname")
    code, listed2 = _req(server, "GET", "/api/people")
    assert code == 200 and next(p for p in listed2["people"] if p["id"] == pid)["nickname"] == ""

    mid, cid, _ = _seed_meeting(store)
    code, conf = _req(server, "POST", f"/api/meetings/{mid}/review/confirm", {
        "cluster_id": cid, "mode": "new", "name": "Carlos Eduardo", "role": "Eng",
        "company": "Acme", "email": "carlos@ex.com", "nickname": "CaduSecreto",
    })
    assert code == 200
    new_pid = int(conf["person_id"])
    code, listed3 = _req(server, "GET", "/api/people")
    carlos = next(p for p in listed3["people"] if p["id"] == new_pid)
    assert code == 200 and carlos["nickname"] == "CaduSecreto" and carlos["company"] == "Acme" and carlos["email"] == "carlos@ex.com"

    logs = "\n".join(r.getMessage() for r in caplog.records)
    assert all(secret not in logs for secret in ("JuSecreta", "JujuSecreta", "CaduSecreto"))


def _seed_homonym_meeting(store: Store) -> tuple[int, int, int, int]:
    me_id = store.upsert_me("Eduardo Souza", role="Diretor")
    store.people.update_person(me_id, "Eduardo Souza", role="Diretor", nickname="Dudu")
    ana1, ana2 = store.people.create_person("Ana Silva"), store.people.create_person("Ana Silva", role="CTO")
    mid = store.create_meeting("Revisão", "ms-teams.exe", None, None, language="pt-BR")
    store.finish_meeting(mid, 5000, MeetingStatus.PROCESSED)
    jid, vec = store.jobs.enqueue(mid), np.ones(8, dtype=np.float32)
    cids = store.segments.insert_clusters([
        ClusterInsert(mid, jid, "R", "SPEAKER_00", 1000, vec, "fake-emb", ClusterStatus.CONFIRMED, ana1, 0.9, 0.2),
        ClusterInsert(mid, jid, "R", "SPEAKER_01", 800, vec, "fake-emb", ClusterStatus.CONFIRMED, ana2, 0.9, 0.2),
        ClusterInsert(mid, jid, "R", "SPEAKER_02", 600, vec, "fake-emb", ClusterStatus.UNNAMED, None, None, None),
    ])
    pya, fin = str(Attribution.PYANNOTE), str(SegmentSource.FINAL)
    store.segments.insert_segments([
        SegmentInsert(mid, jid, "L", 0, 500, "Oi.", str(Attribution.CHANNEL), fin, None, None, me_id, "Diretor"),
        SegmentInsert(mid, jid, "R", 600, 1100, "Fala 1.", pya, fin, "SPEAKER_00", cids["SPEAKER_00"], ana1),
        SegmentInsert(mid, jid, "R", 1200, 1700, "Fala 2.", pya, fin, "SPEAKER_00", cids["SPEAKER_00"], ana1, "CFO"),
        SegmentInsert(mid, jid, "R", 1800, 2300, "Fala 3.", pya, fin, "SPEAKER_01", cids["SPEAKER_01"], ana2, "CTO"),
        SegmentInsert(mid, jid, "R", 2400, 2900, "Sem perfil.", pya, fin, "SPEAKER_02", cids["SPEAKER_02"], None),
    ])
    sid = store.summaries.insert(SummaryInsert(
        mid, SummaryKind.MINUTES, "{}", "## Ata", "gemini", "gemini-fake", "minutes/1.0", jid, None, "pt-BR",
    ))
    store.actions.insert_many([
        ActionInsert(mid, sid, "Ação 1", "Eduardo", me_id, None, 100, None, jid, ActionStatus.OPEN),
        ActionInsert(mid, sid, "Ação 2", "Ana Silva", ana1, None, 700, None, jid, ActionStatus.OPEN),
        ActionInsert(mid, sid, "Ação 3", "Consultor Externo", None, None, 1900, None, jid, ActionStatus.OPEN),
    ])
    return mid, me_id, ana1, ana2


def test_timeline_separates_homonyms_by_person_id_and_detail_actions_use_short_owner(
    svc: tuple[ServiceServer, ServiceRuntime, Store],
) -> None:
    """F6.14: `timeline` separa homônimos por `person_id` com `display_name`; detalhe usa `owner_display_name` e
    `/api/actions` mantém o nome completo."""
    server, _rt, store = svc
    mid, me_id, ana1, ana2 = _seed_homonym_meeting(store)
    code, tl = _req(server, "GET", f"/api/meetings/{mid}/timeline")
    assert code == 200 and [(l["person_id"], l["label"], l["display_name"], l["role"], len(l["bars"])) for l in tl["lanes"]] == [
        (me_id, "Eduardo Souza", "Dudu", "Diretor", 1),
        (ana1, "Ana Silva", "Ana Silva (CFO)", "CFO", 2),
        (ana2, "Ana Silva", "Ana Silva (CTO)", "CTO", 1),
        (None, "Voz 3", "Voz 3", "", 1),
    ]
    code, tr = _req(server, "GET", f"/api/meetings/{mid}/transcript")
    assert code == 200 and [r["display_name"] for r in tr["rows"]] == [
        "Dudu", "Ana Silva (CFO)", "Ana Silva (CFO)", "Ana Silva (CTO)", "Voz 3",
    ]
    code, detail = _req(server, "GET", f"/api/meetings/{mid}")
    assert code == 200 and [(a["owner"], a["owner_display_name"]) for a in detail["actions"]] == [
        ("Eduardo Souza", "Dudu"), ("Ana Silva", "Ana Silva (CFO)"), ("Consultor Externo", "Consultor Externo"),
    ]
    code, acts = _req(server, "GET", "/api/actions")
    assert code == 200 and {a["text"]: a["owner"] for a in acts["actions"]} == {
        "Ação 1": "Eduardo Souza", "Ação 2": "Ana Silva", "Ação 3": "Consultor Externo",
    }


def test_service_modules_never_import_qt_torch_or_top_level_sdks() -> None:
    root = Path(__file__).resolve().parent.parent / "listener" / "service"
    banned = {"PySide6", "torch", "faster_whisper", "pyannote", "onnxruntime", "google", "openai", "anthropic", "httpx", "truststore"}
    lazy_boot_only = {"PIL", "numpy", "scipy"}
    eager_allowed = {"review_people_api.py"}
    offenders: list[str] = []
    for path in sorted(root.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.Import):
                mods = [a.name.split(".")[0] for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                if node.level >= 2 and mod.startswith("ui"):
                    offenders.append(f"{path.name}: {mod}")
                mods = [mod.split(".")[0]]
            else:
                continue
            blocked = banned if path.name in eager_allowed else (banned | lazy_boot_only)
            offenders += [f"{path.name}: {m}" for m in mods if m in blocked]
    assert offenders == []


def test_teams_scheduled_title_and_current_guests_are_kept_after_stop(svc: tuple[ServiceServer, ServiceRuntime, Store]) -> None:
    server, _, store = svc
    title = "Planejamento — 26/12/2026 14:30"
    code, started = _req(server, "POST", "/api/recording/start", {
        "title": title, "source_kind": "app", "source_pid": 4242, "source_exe": "ms-teams.exe", "expected_people_ids": [42],
    })
    assert code == 200 and started["title"] == title
    code, stopped = _req(server, "POST", "/api/recording/stop")
    assert code == 200 and stopped["title"] == title
    meeting = store.get_meeting(started["meeting_id"])
    assert meeting and meeting["title"] == title and json.loads(meeting["expected_people_json"]) == [42]
