"""Testes da F6.8: rotas de reprodução da tela gravada (`/api/meetings/{id}/screen/chunks` e `/{idx}`)."""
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

TEST_AUTH = "f68-test-auth"
FAKE_MP4_0 = b"\x00\x00\x00\x18ftypisom" + bytes(range(256)) * 4
FAKE_MP4_1 = b"\x00\x00\x00\x18ftypmp42" + bytes(range(255, -1, -1)) * 2


@pytest.fixture
def screen_srv(tmp_path: Path) -> Iterator[tuple[ServiceServer, Store, int]]:
    store = Store(tmp_path / "db")
    plat = FakePlatform(tmp_path / "plat")
    rt = ServiceRuntime(store, plat)
    mid = store.create_meeting("Demo com tela", "teams", None, None)
    store.finish_meeting(mid, 120_000)
    flac = encode_flac(np.zeros(16000, dtype=np.float32), 16000)
    store.audio.insert_chunk(mid, "L", 0, 0, 16000, 16000, 0, flac)
    store.screen.ensure_file(mid)
    store.screen.insert_chunk(
        mid, idx=0, t_start_ms=0, t_end_ms=60_000, frames=60, width=1920, height=1080, codec="libx264", data=FAKE_MP4_0,
    )
    store.screen.insert_chunk(
        mid, idx=1, t_start_ms=70_000, t_end_ms=120_000, frames=50, width=1280, height=720, codec="libx264", data=FAKE_MP4_1,
    )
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


def _raw(server: ServiceServer, method: str, path: str, headers: dict[str, str] | None = None) -> tuple[int, dict[str, str], bytes]:
    host, port = server.server_address[:2]
    conn = http.client.HTTPConnection(str(host), int(port), timeout=5)
    try:
        conn.request(method, path, headers=headers or {})
        resp = conn.getresponse()
        body = resp.read()
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, body
    finally:
        conn.close()


def _auth() -> dict[str, str]:
    return {"Authorization": f"Bearer {TEST_AUTH}"}


def test_screen_chunks_list_returns_metadata_and_clears_has_screen_after_delete(screen_srv: Any) -> None:
    """Critério 1: lista ordenada sem blob MP4, 404 sem reunião e `has_screen` vira `False` após apagar a tela."""
    server, _store, mid = screen_srv
    status, _hdrs, raw = _raw(server, "GET", f"/api/meetings/{mid}", _auth())
    assert status == 200 and json.loads(raw)["has_screen"] is True

    st_list, _h2, raw_list = _raw(server, "GET", f"/api/meetings/{mid}/screen/chunks", _auth())
    assert st_list == 200
    payload = json.loads(raw_list)
    assert payload["meeting_id"] == mid and len(payload["chunks"]) == 2
    c0, c1 = payload["chunks"]
    assert c0 == {
        "idx": 0, "t_start_ms": 0, "t_end_ms": 60_000, "frames": 60,
        "width": 1920, "height": 1080, "codec": "libx264", "bytes": len(FAKE_MP4_0),
    }
    assert c1["idx"] == 1 and c1["t_start_ms"] == 70_000 and c1["bytes"] == len(FAKE_MP4_1)
    assert "mp4" not in c0 and "data" not in c0

    assert _raw(server, "GET", "/api/meetings/99999/screen/chunks", _auth())[0] == 404

    st_del, _, _ = _raw(server, "DELETE", f"/api/meetings/{mid}/screen", _auth())
    assert st_del == 200
    assert json.loads(_raw(server, "GET", f"/api/meetings/{mid}", _auth())[2])["has_screen"] is False
    assert json.loads(_raw(server, "GET", f"/api/meetings/{mid}/screen/chunks", _auth())[2])["chunks"] == []


def test_screen_chunk_stream_supports_range_etag_no_store_auth_and_404(screen_srv: Any) -> None:
    """Critério 2: `video/mp4`, `Range` 206/416, `If-Range`, `ETag`, `Cache-Control: no-store`, auth e 404."""
    server, _store, mid = screen_srv
    # Sem token -> 401
    assert _raw(server, "GET", f"/api/meetings/{mid}/screen/chunks/0")[0] == 401
    # Token via query string (como <video src="...?token=...">) -> 200 completo
    st, hdrs, body = _raw(server, "GET", f"/api/meetings/{mid}/screen/chunks/0?token={TEST_AUTH}")
    assert st == 200 and body == FAKE_MP4_0
    assert hdrs["content-type"] == "video/mp4"
    assert hdrs["accept-ranges"] == "bytes"
    assert hdrs["cache-control"] == "no-store"
    etag = hdrs["etag"]
    assert etag

    # Range parcial -> 206
    st2, hdrs2, body2 = _raw(server, "GET", f"/api/meetings/{mid}/screen/chunks/0", {**_auth(), "Range": "bytes=0-15"})
    assert st2 == 206 and body2 == FAKE_MP4_0[:16]
    assert hdrs2["content-range"] == f"bytes 0-15/{len(FAKE_MP4_0)}"
    assert hdrs2["cache-control"] == "no-store"

    # If-Range divergente -> 200 completo
    st3, _hdrs3, body3 = _raw(
        server, "GET", f"/api/meetings/{mid}/screen/chunks/0", {**_auth(), "Range": "bytes=0-15", "If-Range": '"other"'},
    )
    assert st3 == 200 and body3 == FAKE_MP4_0

    # Range fora do arquivo -> 416 mantendo no-store
    st4, hdrs4, _ = _raw(server, "GET", f"/api/meetings/{mid}/screen/chunks/0", {**_auth(), "Range": "bytes=999999-"})
    assert st4 == 416 and hdrs4["content-range"] == f"bytes */{len(FAKE_MP4_0)}"
    assert hdrs4["cache-control"] == "no-store"

    # Pedaço ou reunião inexistente -> 404; índice inválido -> 400
    assert _raw(server, "GET", f"/api/meetings/{mid}/screen/chunks/99", _auth())[0] == 404
    assert _raw(server, "GET", "/api/meetings/99999/screen/chunks/0", _auth())[0] == 404
    assert _raw(server, "GET", f"/api/meetings/{mid}/screen/chunks/abc", _auth())[0] == 400


def test_screen_playback_does_not_import_av_and_audio_keeps_cache_header(screen_srv: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """Invariantes: servir MP4 da tela não importa PyAV (`av`) e áudio mantém `private, no-cache`."""
    server, _store, mid = screen_srv
    monkeypatch.setitem(sys.modules, "av", None)
    st, hdrs, body = _raw(server, "GET", f"/api/meetings/{mid}/screen/chunks/1", _auth())
    assert st == 200 and body == FAKE_MP4_1 and hdrs["cache-control"] == "no-store"

    st_a, hdrs_a, _ = _raw(server, "GET", f"/api/meetings/{mid}/audio", _auth())
    assert st_a == 200 and hdrs_a["cache-control"] == "private, no-cache"
