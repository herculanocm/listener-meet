"""F6.32. Lista da conta OpenAI em SQLite temporário, relógio controlado e API simulada."""
from __future__ import annotations

import threading
from concurrent.futures import Future, ThreadPoolExecutor
from types import SimpleNamespace
from typing import Any

import pytest

from listener.llm.models_table import model_info
from listener.service import providers_api as api
from listener.store.providers import model_cache
from tests.test_service_providers import _req, svc as svc  # noqa: PLC0414 - reexporta a fixture para o pytest

PATH = "/api/providers/openai/models"
AUTO = {"auto": True}


class Catalog:
    def __init__(self):
        self.ids = ["gpt-6-luna", "gpt-6.10-next", "gpt-6-luna", "gpt-6.3-astra", "text-embedding-ada-002"]
        self.now = 100_000
        self.calls = self.closed = 0
        self.wait = threading.Event()
        self.wait.set()
        self.running = threading.Event()
        self.failure = False

    def build(self, store, pid, **kwargs):
        return self, store.providers.get(pid)

    async def list_models(self):
        self.calls += 1
        self.running.set()
        assert self.wait.wait(3)
        if self.failure:
            raise OSError("resposta privada")
        return tuple(model_info("openai", mid) for mid in self.ids)

    async def aclose(self):
        self.closed += 1


@pytest.fixture
def catalog(monkeypatch):
    stub = Catalog()
    monkeypatch.setattr(api, "build_provider", stub.build)
    monkeypatch.setattr(api, "time", SimpleNamespace(time=lambda: stub.now, monotonic=lambda: stub.now))
    return stub


def test_only_stale_saved_credentials_trigger_automatic_refresh(svc, catalog):
    server, rt, store = svc
    assert not _req(server, "POST", PATH, {**AUTO, "api_key": "rascunho"})[1]["ok"]
    assert catalog.calls == 0 and not store.providers.key("openai")
    store.providers.update_provider("openai", api_key="teste", strong_model="manual", model="embedding")
    store.providers.update_provider("openai", models_json=[{"id": "gpt-5"}])
    assert store.providers.models("openai") == [{"id": "gpt-5"}]
    res = _req(server, "POST", PATH, AUTO)[1]
    assert res["ok"] and catalog.calls == 1 and "providers" not in res
    assert [m["id"] for m in res["models"]] == ["gpt-6.10-next", "gpt-6.3-astra", "gpt-6-luna"]
    saved = next(item for item in api.list_providers(rt) if item["id"] == "openai")
    assert saved["models"] == res["models"] and saved["models_fetched_at"] == catalog.now
    assert saved["strong_model"] == "manual" and saved["model"] == "embedding"
    catalog.now += 3599
    store.providers.update_provider("openai", fast_model="custom")
    assert _req(server, "POST", PATH, AUTO)[1] == res and catalog.calls == 1
    catalog.now += 1
    assert _req(server, "POST", PATH, AUTO)[1]["ok"] and catalog.calls == 2
    assert _req(server, "POST", PATH, {})[1]["ok"] and catalog.calls == catalog.closed == 3


@pytest.mark.parametrize("ids", [None, [], ["text-embedding-4-large", "gpt-realtime", "gpt-image-2"]])
def test_failed_or_empty_catalog_retains_previous_list_and_limits_retries(svc, catalog, ids):
    server, _rt, store = svc
    store.providers.update_provider("openai", api_key="teste")
    before = _req(server, "POST", PATH, AUTO)[1]
    catalog.now += 3600
    catalog.ids, catalog.failure = ids, ids is None
    res = _req(server, "POST", PATH, AUTO)[1]
    assert not res["ok"] and "resposta privada" not in res["message"]
    assert res["models"] == before["models"] and res["models_fetched_at"] == before["models_fetched_at"]
    assert not _req(server, "POST", PATH, AUTO)[1]["ok"] and catalog.calls == 2
    catalog.failure, catalog.ids = False, ["gpt-6.2-sol"]
    assert _req(server, "POST", PATH, {})[1]["ok"] and catalog.calls == catalog.closed == 3
    assert store.providers.models("openai")[0]["id"] == "gpt-6.2-sol"


def test_two_windows_share_a_single_external_refresh(svc, catalog, monkeypatch):
    server, _rt, store = svc
    joined = threading.Event()

    class ObservedFuture(Future[dict[str, Any]]):
        def result(self, timeout=None):
            joined.set()
            return super().result(timeout)

    monkeypatch.setattr(api, "Future", ObservedFuture)
    store.providers.update_provider("openai", api_key="teste")
    catalog.wait.clear()
    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(_req, server, "POST", PATH, AUTO)
        assert catalog.running.wait(2)
        second = pool.submit(_req, server, "POST", PATH, AUTO)
        assert joined.wait(2)
        catalog.wait.set()
        assert first.result() == second.result() and first.result()[1]["ok"]
    assert catalog.calls == catalog.closed == 1


def test_changing_key_drops_only_openai_cache_and_rejects_late_results_even_after_switching_back(svc, catalog):
    server, _rt, store = svc
    store.providers.update_provider("openai", api_key="primeira", fast_model="manual")
    previous = _req(server, "POST", PATH, {})[1]
    store.providers.update_provider("openai", api_key="primeira")
    assert store.providers.models("openai")
    catalog.running.clear()
    catalog.wait.clear()
    with ThreadPoolExecutor(1) as pool:
        delayed = pool.submit(_req, server, "POST", PATH, {})
        assert catalog.running.wait(2)
        store.providers.update_provider("openai", api_key="segunda")
        assert not store.providers.models("openai")
        store.providers.update_provider("openai", api_key="primeira")
        catalog.wait.set()
        _, res = delayed.result()
    assert not res["ok"] and not res["models"]
    row = store.providers.get("openai")
    assert row["fast_model"] == "manual" and not model_cache(row).items
    stale = _req(server, "POST", PATH, {**AUTO, "models_scope": previous["models_scope"]})[1]
    assert not stale["ok"] and catalog.calls == 2
    assert _req(server, "POST", PATH, AUTO)[1]["ok"] and catalog.calls == 3


def test_delayed_manual_refresh_cannot_restore_old_key_or_discard_new_catalog(svc, catalog):
    server, _rt, store = svc
    store.providers.update_provider("openai", api_key="anterior")
    first = _req(server, "POST", PATH, {})[1]
    store.providers.update_provider("openai", api_key="nova")
    assert _req(server, "POST", PATH, AUTO)[1]["ok"]
    saved = store.providers.get("openai")
    for payload in ({"api_key": "anterior", "models_scope": first["models_scope"]}, {"api_key": "anterior"}):
        res = _req(server, "POST", PATH, payload)[1]
        assert not res["ok"] and not res["models"]
        assert store.providers.get("openai") == saved and catalog.calls == 2


def test_key_change_event_invalidates_other_windows_without_exposing_credentials(svc):
    server, rt, store = svc
    events = rt.bus.subscribe()
    try:
        for key in ("conta-1", "conta-2", ""):
            status, _ = _req(server, "PUT", "/api/providers/openai", {"api_key": key})
            assert status == 200
            event = events.get(timeout=2)
            assert event and event.event == "settings.changed"
            assert event.data == {"openai_scope": model_cache(store.providers.get("openai")).scope}
            assert not key or key not in str(event.data)
    finally:
        rt.bus.unsubscribe(events)
