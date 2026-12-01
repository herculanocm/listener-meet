"""Testes HTTP de conexão SQLite por requisição e Nagle/TCP_NODELAY no serviço (F6.3, 0A.1, 0A.2)."""
from __future__ import annotations

import http.client
import json
import statistics
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from listener.service import ServiceRuntime, ServiceServer
from listener.store import Store
from tests.fake_platform import FakePlatform

TEST_AUTH = "unit-http-key"


@pytest.fixture
def svc(store: Store, tmp_path: Path) -> Iterator[tuple[ServiceServer, Store]]:
    plat = FakePlatform(tmp_path / "plat")
    rt = ServiceRuntime(store, plat)
    server = ServiceServer(rt, port=0, token=TEST_AUTH)
    t = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    t.start()
    try:
        yield server, store
    finally:
        server.shutdown()
        server.server_close()
        rt.shutdown()
        t.join(timeout=2.0)


def _host_port(server: ServiceServer) -> tuple[str, int]:
    raw_host, port = server.server_address[0], int(server.server_address[1])
    host = raw_host.decode("ascii") if isinstance(raw_host, bytes) else str(raw_host)
    return host, port


def test_each_tcp_connection_closes_its_sqlite_connection(svc: tuple[ServiceServer, Store]) -> None:
    """F6.3 (0A.1): 300 conexões TCP novas não deixam conexões SQLite presas por thread."""
    server, store = svc
    host, port = _host_port(server)
    headers = {"Authorization": f"Bearer {TEST_AUTH}", "Connection": "close"}
    for _ in range(300):
        conn = http.client.HTTPConnection(host, port, timeout=5.0)
        try:
            conn.request("GET", "/api/status", headers=headers)
            resp = conn.getresponse()
            raw = resp.read()
            assert resp.status == 200 and json.loads(raw.decode("utf-8"))["ok"] is True
        finally:
            conn.close()
    deadline = time.monotonic() + 2.0
    while len(store.core._conns) > 8 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert len(store.core._conns) <= 8


def test_small_json_reply_in_keep_alive_is_fast(svc: tuple[ServiceServer, Store]) -> None:
    """F6.3 (0A.2): `TCP_NODELAY` evita a espera de Nagle + ACK atrasado em keep-alive."""
    server, _store = svc
    host, port = _host_port(server)
    headers = {"Authorization": f"Bearer {TEST_AUTH}"}
    conn = http.client.HTTPConnection(host, port, timeout=5.0)
    samples: list[float] = []
    try:
        conn.request("GET", "/api/status", headers=headers)
        warm = conn.getresponse()
        warm.read()
        assert warm.status == 200
        for _ in range(20):
            t0 = time.perf_counter()
            conn.request("GET", "/api/status", headers=headers)
            resp = conn.getresponse()
            raw = resp.read()
            samples.append(time.perf_counter() - t0)
            assert resp.status == 200 and json.loads(raw.decode("utf-8"))["ok"] is True
    finally:
        conn.close()
    assert statistics.median(samples) < 0.015
