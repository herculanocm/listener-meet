"""Testes do Lote W2.1 no serviço local: flags de overlay, fluxo pós-gravação (U-204) e ações de revisão (M/E)."""
from __future__ import annotations

from typing import Any

import numpy as np

from listener.model import Attribution, ClusterStatus, MeetingStatus, SegmentSource
from listener.service import ServiceRuntime, ServiceServer
from listener.store import Store
from listener.store.segments import ClusterInsert, SegmentInsert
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
