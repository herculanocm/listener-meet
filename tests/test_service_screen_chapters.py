"""Testes F6.9 (Critério 3): rotas `/screen/chapters`, `/screen/chapters/{idx}/thumb`, `DELETE /screen` e `/generate`."""
from __future__ import annotations

import http.client
import json
import sys
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from listener.capture.audio import encode_flac
from listener.service import ServiceRuntime, ServiceServer
from listener.store import Store
from tests.fake_platform import FakePlatform
from tests.test_screen_chapters import _seed_screen_meeting

TEST_AUTH = "f69-test-auth"


@pytest.fixture
def chapters_srv(tmp_path: Path) -> Iterator[tuple[ServiceServer, Store, int]]:
    store = Store(tmp_path / "db")
    plat = FakePlatform(tmp_path / "plat")
    rt = ServiceRuntime(store, plat)
    mid = _seed_screen_meeting(store)
    flac = encode_flac(np.zeros(16000, dtype=np.float32), 16000)
    store.audio.insert_chunk(mid, "L", 0, 0, 16000, 16000, 0, flac)
    store.providers.update_provider("gemini", api_key="chave-f69-http-1234567890", fast_model="gemini-2.5-flash",
                                    strong_model="gemini-2.5-pro")
    store.providers.set_active("gemini", llm=True)
    server = ServiceServer(rt, port=0, token=TEST_AUTH)
    th = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    th.start()
    try:
        yield server, store, mid
    finally:
        server.shutdown()
        server.server_close()
        rt.shutdown()
        th.join(timeout=2.0)


def _req(server: ServiceServer, method: str, path: str, headers: dict[str, str] | None = None,
         body: dict[str, Any] | None = None) -> tuple[int, dict[str, str], bytes]:
    host, port = server.server_address[:2]
    conn = http.client.HTTPConnection(str(host), int(port), timeout=10)
    hdrs = dict(headers or {})
    raw_body: bytes | None = None
    if body is not None:
        raw_body = json.dumps(body).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    try:
        conn.request(method, path, body=raw_body, headers=hdrs)
        resp = conn.getresponse()
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, resp.read()
    finally:
        conn.close()


def _auth() -> dict[str, str]:
    return {"Authorization": f"Bearer {TEST_AUTH}"}


def test_chapters_routes_extract_cache_serve_thumb_without_av_and_purge_on_delete(
    chapters_srv: Any, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Auth, 404, extração sob demanda, leitura em cache + thumb JPEG sem `av`, `Cache-Control: no-store` e limpeza."""
    server, store, mid = chapters_srv
    assert _req(server, "GET", f"/api/meetings/{mid}/screen/chapters")[0] == 401
    assert _req(server, "GET", "/api/meetings/99999/screen/chapters", _auth())[0] == 404

    st, _hdrs, raw = _req(server, "GET", f"/api/meetings/{mid}/screen/chapters", _auth())
    assert st == 200
    payload = json.loads(raw)
    assert payload["meeting_id"] == mid and [c["t_ms"] for c in payload["chapters"]] == [0, 10_000, 80_000]
    assert all("jpeg" not in c for c in payload["chapters"])

    # 2ª leitura e miniatura não importam `av` (lê direto do SQLite)
    monkeypatch.setitem(sys.modules, "av", None)
    st2, _, raw2 = _req(server, "GET", f"/api/meetings/{mid}/screen/chapters", _auth())
    assert st2 == 200 and json.loads(raw2)["chapters"] == payload["chapters"]

    assert _req(server, "GET", f"/api/meetings/{mid}/screen/chapters/0/thumb")[0] == 401
    st_t, hdrs_t, body_t = _req(server, "GET", f"/api/meetings/{mid}/screen/chapters/1/thumb?token={TEST_AUTH}")
    assert st_t == 200 and body_t.startswith(b"\xff\xd8")
    assert hdrs_t["content-type"] == "image/jpeg"
    assert hdrs_t["cache-control"] == "no-store"
    assert hdrs_t.get("etag")
    assert _req(server, "GET", f"/api/meetings/{mid}/screen/chapters/99/thumb", _auth())[0] == 404

    # Apagar tela apaga também `screen_chapters`
    assert _req(server, "DELETE", f"/api/meetings/{mid}/screen", _auth())[0] == 200
    assert not store.screen_chapters.has_chapters(mid)
    st_after, _, raw_after = _req(server, "GET", f"/api/meetings/{mid}/screen/chapters", _auth())
    assert st_after == 200 and json.loads(raw_after)["chapters"] == []


def test_meeting_detail_visual_flags_and_generate_include_screen_validation(chapters_srv: Any) -> None:
    """Detalhe expõe `strong_image_capable`/`minutes_visual_default`/`minutes_max_images` e `/generate` valida booleano."""
    server, store, mid = chapters_srv
    st, _, raw = _req(server, "GET", f"/api/meetings/{mid}", _auth())
    assert st == 200
    detail = json.loads(raw)
    assert detail["has_screen"] is True
    assert detail["strong_image_capable"] is True
    assert detail["minutes_visual_default"] is True
    assert detail["minutes_max_images"] == 8

    # Rejeita `include_screen` não booleano com 400
    st_bad, _, _ = _req(server, "POST", f"/api/meetings/{mid}/generate", _auth(), {"species": "minutes", "include_screen": "sim"})
    assert st_bad == 400

    # Aceita `include_screen: false` e registra no evento `llm_requested`
    st_ok, _, raw_ok = _req(
        server, "POST", f"/api/meetings/{mid}/generate", _auth(), {"species": "minutes", "mode": "now", "include_screen": False},
    )
    assert st_ok == 200 and json.loads(raw_ok)["request_id"] is not None
    evs = [e for e in store.list_events(mid) if e["type"] == "llm_requested"]
    assert evs and evs[-1]["data"].get("include_screen") is False


def test_orphan_chapters_without_chunks_return_empty_and_404_thumb(chapters_srv: Any) -> None:
    """B2 inter-processo: sem pedaços em `screen_chunks`, `/chapters` volta vazio e `/thumb` volta 404."""
    server, store, mid = chapters_srv
    assert _req(server, "GET", f"/api/meetings/{mid}/screen/chapters", _auth())[0] == 200
    assert store.screen_chapters.has_chapters(mid)
    store.screen.delete_for_meeting(mid)
    st, _, raw = _req(server, "GET", f"/api/meetings/{mid}/screen/chapters", _auth())
    assert st == 200 and json.loads(raw)["chapters"] == []
    assert _req(server, "GET", f"/api/meetings/{mid}/screen/chapters/0/thumb", _auth())[0] == 404
