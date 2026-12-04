"""Testes F6.13 (Critério 2): rotas `/screen/frame`, `/clip/quote` e `/clip/export` (auth, limites, `no-store`, privacidade)."""
from __future__ import annotations

import http.client
import json
import logging
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from listener.service import ServiceRuntime, ServiceServer
from listener.store import Store
from tests.fake_platform import FakePlatform
from tests.test_media_clip import _seed_full_clip_meeting

TEST_AUTH = "f613-test-auth"


@pytest.fixture
def clip_srv(tmp_path: Path) -> Iterator[tuple[ServiceServer, Store, int]]:
    store = Store(tmp_path / "db")
    plat = FakePlatform(tmp_path / "plat")
    rt = ServiceRuntime(store, plat)
    mid = _seed_full_clip_meeting(store)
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
    conn = http.client.HTTPConnection(str(host), int(port), timeout=20)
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


def test_screen_frame_route_auth_validation_no_store_and_404(clip_srv: Any) -> None:
    """`GET /screen/frame`: exige auth, valida `t_ms`/`format`, responde 404 fora de pedaço e envia `no-store`."""
    server, _store, mid = clip_srv
    assert _req(server, "GET", f"/api/meetings/{mid}/screen/frame?t_ms=0")[0] == 401
    assert _req(server, "GET", f"/api/meetings/{mid}/screen/frame", _auth())[0] == 400
    assert _req(server, "GET", f"/api/meetings/{mid}/screen/frame?t_ms=abc", _auth())[0] == 400
    assert _req(server, "GET", f"/api/meetings/{mid}/screen/frame?t_ms=-5", _auth())[0] == 400
    assert _req(server, "GET", f"/api/meetings/{mid}/screen/frame?t_ms=0&format=gif", _auth())[0] == 400
    assert _req(server, "GET", f"/api/meetings/{mid}/screen/frame?t_ms=0&format=%20", _auth())[0] == 400
    assert _req(server, "GET", f"/api/meetings/{mid}/screen/frame?t_ms=40000", _auth())[0] == 404
    assert _req(server, "GET", "/api/meetings/99999/screen/frame?t_ms=0", _auth())[0] == 404

    st, hdrs, body = _req(server, "GET", f"/api/meetings/{mid}/screen/frame?t_ms=10000&format=png&token={TEST_AUTH}")
    assert st == 200 and body.startswith(b"\x89PNG")
    assert hdrs["content-type"] == "image/png" and hdrs["cache-control"] == "no-store"

    st_j, hdrs_j, body_j = _req(server, "GET", f"/api/meetings/{mid}/screen/frame?t_ms=10000&format=jpeg", _auth())
    assert st_j == 200 and body_j.startswith(b"\xff\xd8")
    assert hdrs_j["content-type"] == "image/jpeg" and hdrs_j["cache-control"] == "no-store"


def test_clip_quote_and_export_routes_validate_range_and_download_headers(
    clip_srv: Any, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    """`/clip/quote` e `/clip/export`: auth, limites `500 ms..10 min`, attachment + `no-store` e zero PII no log."""
    caplog.set_level(logging.INFO, logger="listener")
    server, store, mid = clip_srv
    assert _req(server, "GET", f"/api/meetings/{mid}/clip/quote?t0_ms=0&t1_ms=5000")[0] == 401
    assert _req(server, "GET", f"/api/meetings/{mid}/clip/quote?t0_ms=0&t1_ms=200", _auth())[0] == 400
    assert _req(server, "GET", f"/api/meetings/{mid}/clip/quote?t0_ms=0&t1_ms=700000", _auth())[0] == 400
    assert _req(server, "GET", "/api/meetings/99999/clip/quote?t0_ms=0&t1_ms=5000", _auth())[0] == 404

    def _forbid_decode(*_a: object, **_kw: object) -> None:
        raise AssertionError("GET /clip/quote não deve decodificar vídeo")

    monkeypatch.setattr("listener.media.screen_chapters.extract_frame_bytes", _forbid_decode)
    st_q, hdrs_q, raw_q = _req(server, "GET", f"/api/meetings/{mid}/clip/quote?t0_ms=0&t1_ms=6000", _auth())
    assert st_q == 200 and hdrs_q["cache-control"] == "no-store"
    quote = json.loads(raw_q)
    assert quote["segments_count"] == 1 and quote["has_screen_frame"] is True and quote["frame_t_ms"] == 0

    # Exportação: auth, validação (bool/float/format vazio) e binário com Content-Disposition + no-store + CORS
    assert _req(server, "POST", f"/api/meetings/{mid}/clip/export", body={"t0_ms": 0, "t1_ms": 3000, "format": "wav"})[0] == 401
    assert _req(server, "POST", f"/api/meetings/{mid}/clip/export", _auth(), {"t0_ms": True, "t1_ms": 3000})[0] == 400
    assert _req(server, "POST", f"/api/meetings/{mid}/clip/export", _auth(), {"t0_ms": 1.5, "t1_ms": 3000})[0] == 400
    assert _req(server, "POST", f"/api/meetings/{mid}/clip/export", _auth(), {"t0_ms": 0, "t1_ms": 300, "format": "wav"})[0] == 400
    assert _req(server, "POST", f"/api/meetings/{mid}/clip/export", _auth(), {"t0_ms": 0, "t1_ms": 3000, "format": ""})[0] == 400
    assert _req(server, "POST", f"/api/meetings/{mid}/clip/export", _auth(), {"t0_ms": 0, "t1_ms": 3000, "format": "ogg"})[0] == 400

    cors_auth = {**_auth(), "Origin": "http://127.0.0.1:5173"}
    st_w, hdrs_w, wav = _req(server, "POST", f"/api/meetings/{mid}/clip/export", cors_auth, {"t0_ms": 0, "t1_ms": 3000, "format": "wav"})
    assert st_w == 200 and wav.startswith(b"RIFF")
    assert hdrs_w["content-type"] == "audio/wav" and hdrs_w["cache-control"] == "no-store"
    assert "Content-Disposition" in hdrs_w.get("access-control-expose-headers", "")
    assert "attachment;" in hdrs_w.get("content-disposition", "") and ".wav" in hdrs_w.get("content-disposition", "")

    st_v, hdrs_v, mp4 = _req(server, "POST", f"/api/meetings/{mid}/clip/export", _auth(), {"t0_ms": 0, "t1_ms": 3000, "format": "mp4"})
    assert st_v == 200 and b"ftyp" in mp4[:32]
    assert hdrs_v["content-type"] == "video/mp4" and hdrs_v["cache-control"] == "no-store"
    assert ".mp4" in hdrs_v.get("content-disposition", "")

    # Após apagar a tela, /screen/frame responde 404 e /clip/quote sinaliza has_screen_frame=False
    store.screen.delete_for_meeting(mid)
    monkeypatch.undo()
    assert _req(server, "GET", f"/api/meetings/{mid}/screen/frame?t_ms=0", _auth())[0] == 404
    st_q2, _, raw_q2 = _req(server, "GET", f"/api/meetings/{mid}/clip/quote?t0_ms=0&t1_ms=6000", _auth())
    assert st_q2 == 200 and json.loads(raw_q2)["has_screen_frame"] is False

    logged = " ".join(r.getMessage() for r in caplog.records)
    assert "Segredo" not in logged and "Confidencial" not in logged and "Ana Silva" not in logged and "meta" not in logged
