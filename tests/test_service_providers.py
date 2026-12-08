"""Testes da API de provedores no serviço local (`/api/providers/*` e `/api/settings`): busca de modelos da API,
ordenação priorizando Gemini 4 (Hydrogen, Neon, Carbon), cache em `providers.models_json`, fallback manual e teste de conexão."""
from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from listener.llm.base import AuthError
from listener.llm.models_table import ALL_GEMINI, EMBED_ONLY
from listener.llm.types import ConnectionTest, ModelInfo, ProviderKind
from listener.service import ServiceRuntime, ServiceServer
from listener.store import Store
from tests.fake_platform import FakePlatform

TEST_AUTH = "providers-unit-token"
KEY = "AIzaSy-chave-de-teste-ABCDEF123456"


@pytest.fixture
def svc(store: Store, tmp_path: Path) -> Iterator[tuple[ServiceServer, ServiceRuntime, Store]]:
    plat = FakePlatform(tmp_path / "plat")
    rt = ServiceRuntime(store, plat)
    server = ServiceServer(rt, port=0, token=TEST_AUTH)
    t = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    t.start()
    try:
        yield server, rt, store
    finally:
        server.shutdown()
        server.server_close()
        rt.shutdown()
        t.join(timeout=2.0)


def _req(server: ServiceServer, method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, Any]:
    headers = {"Authorization": f"Bearer {TEST_AUTH}", "Origin": "http://127.0.0.1:5173"}
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{server.base_url}{path}", data=data, headers=headers, method=method)  # noqa: S310
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:  # noqa: S310
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8"))


class _StubProvider:
    def __init__(self, models: tuple[ModelInfo, ...] = (), *, fail_list: Exception | None = None,
                 test_result: ConnectionTest | None = None) -> None:
        self.id = "gemini"
        self.kind = ProviderKind.GEMINI
        self._models = models
        self._fail_list = fail_list
        self._test_result = test_result
        self.tested_models: list[str] = []
        self.closed = False

    async def list_models(self) -> tuple[ModelInfo, ...]:
        if self._fail_list is not None:
            raise self._fail_list
        return self._models

    async def test_connection(self, model: str) -> ConnectionTest:
        self.tested_models.append(model)
        return self._test_result or ConnectionTest(True, 123, model)

    async def aclose(self) -> None:
        self.closed = True


def test_settings_exposes_gemini4_suggested_catalog_and_defaults(svc: tuple[ServiceServer, ServiceRuntime, Store]) -> None:
    server, _rt, _store = svc
    code, cfg = _req(server, "GET", "/api/settings")
    assert code == 200
    gemini = next(p for p in cfg["providers"] if p["id"] == "gemini")
    assert gemini["models"] == [] and gemini["models_source"] == "fallback"
    assert gemini["default_fast_model"] == "gemini-3.8-flash" and gemini["default_strong_model"] == "gemini-3.1-pro-preview"
    suggested_ids = [m["id"] for m in gemini["suggested_models"]]
    assert suggested_ids[:3] == ["gemini-4-hydrogen", "gemini-4-neon", "gemini-4-carbon"]


def test_refresh_models_fetches_all_gemini_models_sorts_gemini4_first_and_persists(
    svc: tuple[ServiceServer, ServiceRuntime, Store], monkeypatch: pytest.MonkeyPatch,
) -> None:
    from listener.service import providers_api

    server, _rt, store = svc
    code, empty = _req(server, "POST", "/api/providers/gemini/models", {})
    assert code == 200 and empty["ok"] is False and "chave" in empty["message"].lower()

    stub = _StubProvider((
        ModelInfo("gemini-2.0-flash", "Gemini 2.0 Flash", 1_048_576, 8_192, ALL_GEMINI),
        ModelInfo("gemini-2.5-flash", "Gemini 2.5 Flash", 1_048_576, 65_536, ALL_GEMINI),
        ModelInfo("gemini-3.1-pro-preview", "Gemini 3.1 Pro Preview", 1_048_576, 65_536, ALL_GEMINI),
        ModelInfo("gemini-3.8-flash", "Gemini 3.8 Flash", 1_048_576, 65_536, ALL_GEMINI),
        ModelInfo("gemini-4-carbon", "Gemini 4 Carbon", 1_048_576, 65_536, ALL_GEMINI),
        ModelInfo("gemini-4-neon", "Gemini 4 Neon", 1_048_576, 65_536, ALL_GEMINI),
        ModelInfo("gemini-4-hydrogen", "Gemini 4 Hydrogen", 1_048_576, 65_536, ALL_GEMINI),
        ModelInfo("gemma-3-27b-it", "Gemma 3 27B", 131_072, 8_192, ALL_GEMINI),
        ModelInfo("gemini-embedding-001", "Gemini Embedding", 2_048, 0, EMBED_ONLY),
    ))
    monkeypatch.setattr(providers_api, "build_provider", lambda _s, pid, **_kw: (stub, dict(store.providers.get(pid) or {})))

    code, res = _req(server, "POST", "/api/providers/gemini/models", {"api_key": KEY})
    assert code == 200 and res["ok"] is True and res["count"] == 8 and res["total_count"] == 9 and stub.closed is True
    assert [m["id"] for m in res["models"]] == [
        "gemini-4-hydrogen",
        "gemini-4-neon",
        "gemini-4-carbon",
        "gemini-3.8-flash",
        "gemini-3.1-pro-preview",
        "gemini-2.5-flash",
        "gemini-2.0-flash",
        "gemma-3-27b-it",
    ]
    # Cache completo (incluindo embedding) no SQLite; API /settings expõe os de texto em `models`
    raw_cache = store.providers.models("gemini")
    assert any(m["id"] == "gemini-embedding-001" for m in raw_cache)
    code, cfg = _req(server, "GET", "/api/settings")
    gemini = next(p for p in cfg["providers"] if p["id"] == "gemini")
    assert gemini["models_source"] == "api" and [m["id"] for m in gemini["models"]][:3] == [
        "gemini-4-hydrogen", "gemini-4-neon", "gemini-4-carbon",
    ]


def test_refresh_models_error_redacts_key_and_preserves_manual_fallback(
    svc: tuple[ServiceServer, ServiceRuntime, Store], monkeypatch: pytest.MonkeyPatch,
) -> None:
    from listener.llm import redact
    from listener.service import providers_api

    server, _rt, store = svc
    store.providers.update_provider("gemini", api_key=KEY)
    redact.GLOBAL.add(KEY)
    stub = _StubProvider(fail_list=AuthError(f"401 invalid api key {KEY}"))
    monkeypatch.setattr(providers_api, "build_provider", lambda _s, pid, **_kw: (stub, dict(store.providers.get(pid) or {})))

    try:
        code, res = _req(server, "POST", "/api/providers/gemini/models", {})
        assert code == 200 and res["ok"] is False and stub.closed is True
        assert "Chave recusada" in res["message"] and KEY not in res["message"]
    finally:
        redact.GLOBAL.clear()

    # Fallback manual: o usuário pode digitar e salvar qualquer ID livre mesmo sem a API responder
    code, put_res = _req(server, "PUT", "/api/providers/gemini", {
        "fast_model": "gemini-4-hydrogen",
        "strong_model": "gemini-4-neon-custom",
    })
    assert code == 200
    gemini = next(p for p in put_res["providers"] if p["id"] == "gemini")
    assert gemini["fast_model"] == "gemini-4-hydrogen" and gemini["strong_model"] == "gemini-4-neon-custom"


def test_connection_uses_default_fast_model_not_embedding_and_closes_client(
    svc: tuple[ServiceServer, ServiceRuntime, Store], monkeypatch: pytest.MonkeyPatch,
) -> None:
    from listener.service import providers_api

    server, _rt, store = svc
    store.providers.update_provider("gemini", api_key=KEY, model="gemini-embedding-001", fast_model=None)
    stub = _StubProvider(test_result=ConnectionTest(True, 210, "gemini-3.8-flash"))
    monkeypatch.setattr(providers_api, "build_provider", lambda _s, pid, **_kw: (stub, dict(store.providers.get(pid) or {})))

    code, res = _req(server, "POST", "/api/providers/gemini/test", {})
    assert code == 200 and res["ok"] is True and res["latency_ms"] == 210 and res["model"] == "gemini-3.8-flash"
    assert stub.tested_models == ["gemini-3.8-flash"] and stub.closed is True
    row = store.providers.get("gemini") or {}
    assert row["latency_ms"] == 210 and row["tested_at"] is not None

    code_bad, _ = _req(server, "POST", "/api/providers/inexistente/models", {})
    assert code_bad == 404
