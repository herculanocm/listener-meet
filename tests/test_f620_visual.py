"""F6.20. O pedido de resumo pode criar uma ata, inclusive após a confirmação de vozes."""
from typing import Any
from unittest.mock import Mock

import pytest

from listener.llm.fake import FakeProvider
from listener.llm.types import LlmTask
from listener.model import JobStatus, JobStep
from listener.pipeline import llm_requests
from listener.service.meetings_api import request_generation
from listener.store import Store
from tests.test_llm_steps import _pipeline, _record, _run_llm
from tests.test_minutes_visual import _attach_screen_chunks, _set_provider


@pytest.mark.parametrize("previous", ["missing", "stale", "current", "deferred", "conflict"])
def test_summary_respects_screen_veto_even_when_it_generates_minutes(platform: Any, store: Store, previous: str) -> None:
    _set_provider(store)
    mid = _record(platform, store)
    _pipeline(store, mid)
    _attach_screen_chunks(store, mid)
    assert _run_llm(store, FakeProvider())[1] == JobStatus.DONE
    rt = Mock(store=store)
    if previous in ("stale", "current"):
        request_generation(rt, mid, {"species": "minutes", "mode": "now", "include_screen": True})
        initial = FakeProvider()
        assert _run_llm(store, initial)[1] == JobStatus.DONE
        assert initial.calls(LlmTask.MINUTES)[0].image_count > 0
        if previous == "stale":
            assert store.meetings.change_language(mid, "en")
    wait = previous in ("deferred", "conflict")
    result = request_generation(rt, mid, {"species": "summary", "mode": "names" if wait else "now", "include_screen": False})
    if wait:
        assert result["waiting"]
        if previous == "conflict":
            llm_requests.request(store, mid, [JobStep.MINUTES], "names", "teste", include_screen=True)
        assert llm_requests.release(store, mid, "teste", force=True)
    fake = FakeProvider()
    assert _run_llm(store, fake)[1] == JobStatus.DONE
    calls = fake.calls(LlmTask.MINUTES)
    assert len(calls) == int(previous != "current")
    assert all(req.image_count == 0 for req in calls)
    assert fake.calls(LlmTask.EXECUTIVE)


def test_immediate_summary_inherits_veto_from_deferred_request_it_replaces(platform: Any, store: Store) -> None:
    _set_provider(store)
    mid = _record(platform, store)
    _pipeline(store, mid)
    _attach_screen_chunks(store, mid)
    _run_llm(store, FakeProvider())
    rt = Mock(store=store)
    assert request_generation(rt, mid, {"species": "summary", "mode": "names", "include_screen": False})["waiting"]
    request_generation(rt, mid, {"species": "summary", "mode": "now", "include_screen": True})
    fake = FakeProvider()
    assert _run_llm(store, fake)[1] == JobStatus.DONE
    assert fake.calls(LlmTask.MINUTES)[0].image_count == 0


def test_summary_veto_does_not_join_a_previously_authorized_visual_job(platform: Any, store: Store) -> None:
    _set_provider(store)
    mid = _record(platform, store)
    _pipeline(store, mid)
    _run_llm(store, FakeProvider())
    rt = Mock(store=store)
    first = request_generation(rt, mid, {"species": "summary", "mode": "now", "include_screen": True})
    second = request_generation(rt, mid, {"species": "summary", "mode": "now", "include_screen": False})
    assert first["job_id"] and second["job_id"] and first["job_id"] != second["job_id"]
