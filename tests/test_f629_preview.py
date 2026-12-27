"""F6.29. O provedor recebe exatamente os JPEGs escolhidos, mesmo quando a ata é adiada."""
from __future__ import annotations

import base64
import json
from typing import Any
from unittest.mock import Mock

import pytest

from listener.llm.fake import FakeProvider
from listener.llm.feedback_learn import minutes_memo_due
from listener.llm.types import LlmTask
from listener.media.screen_chapters import extract_frame_jpeg
from listener.model import JobStatus
from listener.pipeline import llm_requests, llm_steps, summary_gate
from listener.service.generation_preview import preview
from listener.service.meetings_api import request_generation
from listener.store import Store
from tests.test_llm_steps import _pipeline, _record, _run_llm
from tests.test_minutes_visual import _set_provider
from tests.test_screen_chapters import _encode_frames, _slide_bgra
from tests.test_service_series import _req, svc  # noqa: F401

KEEP = [0, 2, 4, 5, 7]


def _screen(store: Store, mid: int) -> None:
    store.screen.ensure_file(mid)
    slides = [(i * 6000, _slide_bgra(320, 180, (i * 30, i * 30, i * 30))) for i in range(8)]
    store.screen.insert_chunk(mid, idx=0, t_start_ms=0, t_end_ms=43000, frames=8, width=320, height=180,
                              codec="libx264", data=_encode_frames(slides))


@pytest.fixture
def meeting(platform: Any, store: Store) -> int:
    _set_provider(store)
    mid = _record(platform, store)
    _pipeline(store, mid)
    assert _run_llm(store, FakeProvider())[1] == JobStatus.DONE
    _screen(store, mid)
    return mid


def _body(store: Store, mid: int, *, mode: str = "now", species: str = "minutes") -> dict[str, Any]:
    data = preview(store, mid, {"species": species, "include_screen": "1"})
    assert [f["idx"] for f in data["frames"]] == list(range(8))
    return {"mode": mode, "species": species, "include_screen": True,
            "screen_selection": {"version": data["version"], "chapters": KEEP}}


@pytest.mark.parametrize("hierarchical", [True, False])
@pytest.mark.parametrize("wait", [True, False])
def test_eight_minus_three_delivers_only_five_exact_images(store: Store, meeting: int, monkeypatch: pytest.MonkeyPatch,
                                                           hierarchical: bool, wait: bool) -> None:
    body = _body(store, meeting, mode="names" if wait else "now", species="summary" if wait else "minutes")
    if hierarchical:
        store.core.execute("UPDATE segments SET text=?, text_llm=NULL WHERE meeting_id=?", ("termo " * 500, meeting))
        monkeypatch.setattr(llm_steps.LlmJobRunner, "_window", lambda *_a, **_kw: 9000)
    result = request_generation(Mock(store=store), meeting, body)
    assert result["waiting"] is wait
    if wait:
        held = summary_gate.deferred(store, meeting)
        assert held and held.screen_selection == body["screen_selection"]
        assert llm_requests.release(store, meeting, "teste", force=True)
    runner, status, fake = _run_llm(store)
    assert status == JobStatus.DONE
    assert llm_steps.job_params(runner.job)["screen_selection"] == body["screen_selection"]
    calls = fake.calls(LlmTask.MINUTES)
    assert len(calls) >= 3 if hierarchical else len(calls) == 1
    actual = [img.data for req in calls for msg in req.messages for img in msg.images]
    expected = [jpg[0] for i in KEEP if (jpg := extract_frame_jpeg(store, meeting, i * 6000))]
    assert len(set(expected)) == 5 and sorted(actual) == sorted(expected)
    if wait:
        assert fake.calls(LlmTask.EXECUTIVE)
    for row in store.llm_calls.list_for_meeting(meeting):
        payload, _ = store.llm_calls.payloads(row["id"])
        assert "/9j/" not in json.dumps(payload)


@pytest.mark.parametrize("change", ["media", "model", "limit", "jpeg"])
def test_changed_source_refuses_new_job_and_stops_deferred_worker(store: Store, meeting: int, change: str,
                                                                 monkeypatch: pytest.MonkeyPatch) -> None:
    rt = Mock(store=store)
    body = _body(store, meeting, mode="names", species="summary")
    assert request_generation(rt, meeting, body)["waiting"]
    if change == "media":
        store.screen.delete_for_meeting(meeting)
    elif change == "model":
        _set_provider(store, strong="gemini-2.5-flash")
    elif change == "limit":
        store.set_setting("llm.minutes_max_images", 7)
    else:
        from listener.pipeline import minutes_visual

        other = extract_frame_jpeg(store, meeting, 0)
        monkeypatch.setattr(minutes_visual, "extract_frame_jpeg", lambda *_a, **_kw: other)
    with pytest.raises(ValueError, match="prévia"):
        request_generation(rt, meeting, body)
    assert len(summary_gate.ledger(store, meeting).asked) == 1
    for i in range(3):
        store.add_revision("meeting", meeting, "title", str(i), str(i + 1), "usuario")
    assert minutes_memo_due(store)
    assert llm_requests.release(store, meeting, "teste", force=True)
    runner, status, fake = _run_llm(store)
    assert status == JobStatus.ERROR and runner.calls == 0
    assert not fake.calls()


def test_local_preview_is_read_only_and_prices_each_count(svc: Any) -> None:  # noqa: F811
    server, _, store = svc
    _set_provider(store)
    store.providers.set_price("gemini", "gemini-2.5-pro", 1, 2, 0)
    mid = store.create_meeting("Teste", None, None, None)
    store.finish_meeting(mid, 43000)
    _screen(store, mid)
    route = f"/api/meetings/{mid}/generate-preview?species=minutes&include_screen=1"
    code, data = _req(server, "GET", route)
    assert code == 200 and data["models"] == {"minutes": "gemini-2.5-pro"}
    assert len(data["costs"]) == 9 and data["costs"][8] - data["costs"][5] == pytest.approx(0.0072)
    assert len({base64.b64decode(f["jpeg"]) for f in data["frames"]}) == 8
    assert not store.screen_chapters.has_chapters(mid)
    assert not store.jobs.for_meeting(mid) and not store.llm_calls.list_for_meeting(mid)
    assert not summary_gate.ledger(store, mid).asked
    _set_provider(store, kind="openai", fast="gpt-4.1-mini", strong="sem-preco")
    code, data = _req(server, "GET", route)
    assert code == 200 and data["costs"] == [None] and data["frames"] == []


def test_invalid_selection_is_never_treated_as_legacy_and_veto_wins(store: Store, meeting: int) -> None:
    rt = Mock(store=store)
    body = _body(store, meeting)
    for ids in ([], [True], [1, 1], [-1], [8], ["0"]):
        body["screen_selection"]["chapters"] = ids
        with pytest.raises(ValueError):
            request_generation(rt, meeting, body)
    assert not summary_gate.ledger(store, meeting).asked
    request_generation(rt, meeting, {**body, "include_screen": False})
    runner, status, fake = _run_llm(store)
    assert status == JobStatus.DONE and fake.calls(LlmTask.MINUTES)[0].image_count == 0
    assert "screen_selection" not in llm_steps.job_params(runner.job)
    reuse = preview(store, meeting, {"species": "summary", "include_screen": "1"})
    assert "minutes" not in reuse["models"] and not reuse["frames"]


def test_grouped_selections_only_share_common_frames(store: Store, meeting: int) -> None:
    body = _body(store, meeting, mode="names")
    rt = Mock(store=store)
    request_generation(rt, meeting, body)
    body["screen_selection"]["chapters"] = [1, 2, 7]
    request_generation(rt, meeting, body)
    assert llm_requests.release(store, meeting, "teste", force=True)
    runner, status, fake = _run_llm(store)
    assert status == JobStatus.DONE
    assert llm_steps.job_params(runner.job)["screen_selection"]["chapters"] == [2, 7]
    assert fake.calls(LlmTask.MINUTES)[0].image_count == 2


def test_disconnect_stops_decoding_and_releases_media_lock(store: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    from listener.media import screen_chapters
    from listener.service.router import DISCONNECTED, dispatch_api
    from listener.store.screen_chapters import meeting_lock
    from tests.test_screen_chapters import _seed_screen_meeting

    _set_provider(store)
    mid = _seed_screen_meeting(store)
    scan = Mock(wraps=screen_chapters._scan_chunk)
    monkeypatch.setattr(screen_chapters, "_scan_chunk", scan)
    path = f"/api/meetings/{mid}/generate-preview"
    result = dispatch_api(Mock(store=store), "GET", path, {"include_screen": "1"}, {}, lambda: not scan.called)
    assert result is DISCONNECTED and scan.call_count == 1
    assert not meeting_lock(store, mid).locked()
    assert not store.jobs.for_meeting(mid) and not store.screen_chapters.has_chapters(mid)
