"""Testes do Lote W2 no serviço local: overlays/pós-gravação (W2.1), glossário automático, trecho livre e separação (W2.2)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from listener.capture.audio import encode_flac
from listener.llm.glossary_task import GlossaryResult
from listener.llm.types import LlmTask
from listener.model import Attribution, ClusterStatus, EmbeddingSource, JobKind, LlmCallStatus, MeetingStatus, SegmentSource
from listener.pipeline.embed_range import parse_params
from listener.service import ServiceRuntime, ServiceServer
from listener.store import Store
from listener.store.llm_calls import LlmCallInsert
from listener.store.segments import ClusterInsert, SegmentInsert
from tests.log_privacy import F510_ALLOWED_CALLS, F520_FORBIDDEN, FORBIDDEN, leaks
from tests.test_service_api import TEST_AUTH, _req, svc  # noqa: F401
from tests.test_service_live import _wait_event


def _json_req(server: ServiceServer, method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, Any]:
    return _req(server, method, path, body, auth=TEST_AUTH)


def test_recording_snapshot_exposes_caption_tray_and_post_recording_flow(
    svc: tuple[ServiceServer, ServiceRuntime, Store],  # noqa: F811
) -> None:
    server, rt, store = svc
    store.providers.update_provider("gemini", api_key="AIzaSy-teste-w21-123456")
    store.providers.set_role("llm", "gemini")
    store.set_setting("live.caption_tray", "False")

    sub = rt.bus.subscribe()
    try:
        code, snap = _json_req(server, "POST", "/api/recording/start", {"source_kind": "system", "live_enabled": False})
        assert code == 200 and snap["active"] is True and snap["caption_tray"] is False

        code_stop, summary = _json_req(server, "POST", "/api/recording/stop", {})
        assert code_stop == 200 and summary["has_llm_key"] is True
        ev = _wait_event(sub, "recording.stopped")
        assert ev["meeting_id"] == summary["meeting_id"] and ev["has_llm_key"] is True

        code_gen, gen = _json_req(
            server,
            "POST",
            f"/api/meetings/{summary['meeting_id']}/generate",
            {"species": "minutes", "mode": "names"},
        )
        assert code_gen == 200 and gen["request_id"] is not None and gen["refused"] == ""
    finally:
        rt.bus.unsubscribe(sub)


def test_review_merge_and_edit_person_for_inline_shortcuts(
    svc: tuple[ServiceServer, ServiceRuntime, Store],  # noqa: F811
) -> None:
    server, _rt, store = svc
    pid = store.people.create_person("Camila Rocha", "camila@ex.com", "PM", "Acme")
    mid = store.create_meeting("Reunião W2.1", "ms-teams.exe", None, "Camila Rocha")
    store.finish_meeting(mid, 1000, MeetingStatus.PROCESSED)
    jid = store.jobs.enqueue(mid)
    vec = np.ones(8, dtype=np.float32)
    cids = store.segments.insert_clusters([
        ClusterInsert(mid, jid, "R", "SPEAKER_00", 600, vec, "fake-emb", ClusterStatus.UNNAMED, None, None, None),
        ClusterInsert(mid, jid, "R", "SPEAKER_01", 500, vec, "fake-emb", ClusterStatus.UNNAMED, None, None, None),
    ])
    c0, c1 = cids["SPEAKER_00"], cids["SPEAKER_01"]
    store.segments.insert_segments([
        SegmentInsert(mid, jid, "R", 0, 500, "Bom dia.", str(Attribution.PYANNOTE), str(SegmentSource.FINAL),
                      "SPEAKER_00", c0, None, None, None, None),
        SegmentInsert(mid, jid, "R", 500, 900, "Tudo certo.", str(Attribution.PYANNOTE), str(SegmentSource.FINAL),
                      "SPEAKER_01", c1, None, None, None, None),
    ])

    code_c, res_c = _json_req(server, "POST", f"/api/meetings/{mid}/review/confirm", {"cluster_id": c0, "person_id": pid})
    assert code_c == 200 and res_c["person_id"] == pid

    code_m, res_m = _json_req(server, "POST", f"/api/meetings/{mid}/review/merge", {"cluster_id": c1, "into_cluster_id": c0})
    assert code_m == 200
    merged = next(it for it in res_m["items"] if it["cluster_id"] == c1)
    assert merged["merged_into"] == c0

    code_e, res_e = _json_req(server, "PATCH", f"/api/people/{pid}", {"name": "Camila Costa", "role": "Head", "company": "Beta"})
    assert code_e == 200 and res_e["person"]["name"] == "Camila Costa" and res_e["person"]["role"] == "Head"


def test_preflight_glossary_endpoint_and_relink_on_start(
    svc: tuple[ServiceServer, ServiceRuntime, Store],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server, _rt, store = svc
    bruno_id = store.people.create_person("Bruno Lima", "b@ex.com", "PM", "Acme")
    prev_mid = store.create_meeting(
        "Comitê FIDC", "ms-teams.exe", None, "Bruno Lima", glossary="FIDC, CVM", expected_people_json=json.dumps([bruno_id]),
    )
    store.finish_meeting(prev_mid, 1000, MeetingStatus.PROCESSED)

    code_hist, hist = _json_req(server, "POST", "/api/recording/glossary", {
        "title": "Alinhamento FIDC", "participants": "Bruno", "glossary": "OKR",
    })
    assert code_hist == 200
    assert "FIDC" in hist["terms"] and "CVM" in hist["terms"]
    assert "OKR" in hist["merged_glossary"] and "FIDC" in hist["merged_glossary"]
    assert hist["expected_people_ids"] == [bruno_id]

    call_id = store.llm_calls.insert(LlmCallInsert(
        None, None, str(LlmTask.GLOSSARY), "gemini", "gemini-fake", "glossary/2.1", None, 10, 10, 0, 0, 0.001, 20, LlmCallStatus.OK,
    ))
    monkeypatch.setattr(
        "listener.llm.glossary_task.request_glossary",
        lambda *_a, **_kw: GlossaryResult(("SLA", "NPS"), (("Bruno", bruno_id),), call_id=call_id),
    )
    code_llm, res_llm = _json_req(server, "POST", "/api/recording/glossary", {
        "title": "Revisão SLA", "participants": "Bruno", "glossary": "FIDC",
    })
    assert code_llm == 200 and res_llm["terms"] == ["SLA", "NPS"] and res_llm["call_id"] == call_id

    code_rec, started = _json_req(server, "POST", "/api/recording/start", {
        "title": "Revisão SLA",
        "source_kind": "system",
        "glossary": res_llm["merged_glossary"],
        "expected_people_ids": res_llm["expected_people_ids"],
        "glossary_call_ids": [call_id],
    })
    assert code_rec == 200
    new_mid = int(started["meeting_id"])
    row_m = store.get_meeting(new_mid)
    assert row_m is not None and json.loads(str(row_m["expected_people_json"])) == [bruno_id]
    row_call = store.llm_calls.get(call_id)
    assert row_call is not None and row_call["meeting_id"] == new_mid
    _json_req(server, "POST", "/api/recording/cancel", {})


def test_person_samples_split_profile_and_keep_names_delete(
    svc: tuple[ServiceServer, ServiceRuntime, Store],  # noqa: F811
) -> None:
    server, _rt, store = svc
    ana_id = store.people.create_person("Ana Maria", "", "Diretora", "Acme")
    v1 = np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32)
    v2 = np.array([0.0, 1.0, 0.0, 0.0], dtype=np.float32)
    m1 = store.create_meeting("Reunião Um", "ms-teams.exe", None, None)
    m2 = store.create_meeting("Reunião Dois", "ms-teams.exe", None, None)
    store.finish_meeting(m1, 1000, MeetingStatus.PROCESSED)
    store.finish_meeting(m2, 1000, MeetingStatus.PROCESSED)
    j1, j2 = store.jobs.enqueue(m1), store.jobs.enqueue(m2)
    c1 = store.segments.insert_clusters([ClusterInsert(m1, j1, "R", "S0", 600, v1, "emb-1", ClusterStatus.CONFIRMED, ana_id)])["S0"]
    c2 = store.segments.insert_clusters([ClusterInsert(m2, j2, "R", "S0", 600, v2, "emb-1", ClusterStatus.CONFIRMED, ana_id)])["S0"]
    store.segments.insert_segments([
        SegmentInsert(m1, j1, "R", 0, 600, "Fala um", str(Attribution.PYANNOTE), str(SegmentSource.FINAL), "S0", c1, ana_id),
        SegmentInsert(m2, j2, "R", 0, 600, "Fala dois", str(Attribution.PYANNOTE), str(SegmentSource.FINAL), "S0", c2, ana_id),
    ])
    store.profiles.confirm(ana_id, "emb-1", v1, m1, cluster_id=c1, source=EmbeddingSource.CONFIRM, ref_cos=0.90)
    store.profiles.confirm(ana_id, "emb-1", v2, m2, cluster_id=c2, source=EmbeddingSource.CONFIRM, ref_cos=0.90)

    code_s, samp = _json_req(server, "GET", f"/api/people/{ana_id}/samples")
    assert code_s == 200 and len(samp["samples"]) == 2 and len(samp["suggested_groups"]) == 2
    assert samp["samples"][0]["play"] is not None
    move_id = next(s["id"] for s in samp["samples"] if s["meeting_id"] == m2)

    code_sp, spl = _json_req(server, "POST", f"/api/people/{ana_id}/split", {
        "sample_ids": [move_id], "new_name": "Bia Souza", "role": "Gerente",
    })
    assert code_sp == 200 and spl["split"] is True
    bia_id = int(spl["dest_person_id"])
    assert len(store.profiles.list_samples(ana_id)) == 1
    assert len(store.profiles.list_samples(bia_id)) == 1
    assert (store.segments.get_cluster(c2) or {})["person_id"] == bia_id

    code_del, deleted = _json_req(server, "DELETE", f"/api/people/{bia_id}?keep_names=1")
    assert code_del == 200 and deleted["deleted"] is True and deleted["keep_names"] is True
    assert store.people.get_person(bia_id) is not None and store.profiles.list_samples(bia_id) == []


def test_enroll_voice_range_validation_enqueue_and_single_channel_audio(
    svc: tuple[ServiceServer, ServiceRuntime, Store],  # noqa: F811
) -> None:
    server, _rt, store = svc
    pid = store.people.create_person("Pedro Nogueira", "", "", "")
    mid = store.create_meeting("Trecho Audio", "ms-teams.exe", None, None)
    samples = (np.sin(np.linspace(0, 80, 16000)).astype(np.float32) * 0.25)
    store.insert_chunk(mid, "R", 0, 0, 16000, 16000, 0, encode_flac(samples, 16000))
    store.finish_meeting(mid, 1000, MeetingStatus.PROCESSED)

    bad_dur, _ = _json_req(server, "POST", f"/api/people/{pid}/enroll-range", {
        "meeting_id": mid, "channel": "R", "t0_ms": 0, "t1_ms": 300,
    })
    bad_ch, _ = _json_req(server, "POST", f"/api/people/{pid}/enroll-range", {
        "meeting_id": mid, "channel": "X", "t0_ms": 0, "t1_ms": 1000,
    })
    assert bad_dur == 400 and bad_ch == 400

    code_ok, enq = _json_req(server, "POST", f"/api/people/{pid}/enroll-range", {
        "meeting_id": mid, "channel": "R", "t0_ms": 100, "t1_ms": 900,
    })
    assert code_ok == 200 and enq["job_id"] > 0
    job = store.jobs.get(int(enq["job_id"]))
    assert job is not None and job["kind"] == str(JobKind.EMBED_RANGE)
    parsed = parse_params(job)
    assert parsed.person_id == pid and parsed.channel == "R" and parsed.t0_ms == 100 and parsed.t1_ms == 900

    code_wav, raw_wav = _req(server, "GET", f"/api/meetings/{mid}/audio?channel=R&t0_ms=0&t1_ms=1000", auth=TEST_AUTH)
    assert code_wav == 200 and raw_wav[:4] == b"RIFF"

    root = Path(__file__).resolve().parent.parent
    assert leaks(root / "listener" / "service" / "copilot_api.py", FORBIDDEN | F520_FORBIDDEN, allowed=F510_ALLOWED_CALLS) == []
    assert leaks(root / "listener" / "service" / "review_people_api.py", FORBIDDEN | F520_FORBIDDEN, allowed=F510_ALLOWED_CALLS) == []
