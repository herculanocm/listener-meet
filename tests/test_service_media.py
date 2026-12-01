"""Testes do fluxo de áudio por Range com cache LRU e waveform incremental (F6.3, 1B.1-1B.2 / Contratos 6 e 7)."""
from __future__ import annotations

import contextlib
import gc
import http.client
import json
import threading
import tracemalloc
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from listener.capture.audio import encode_flac
from listener.model import MeetingStatus
from listener.service import ServiceRuntime, ServiceServer
from listener.service.media_storage import compute_waveform, mix_meeting_audio, pcm_to_wav_bytes
from listener.service.media_stream import (
    AUDIO_WINDOW_CACHE_MAX,
    WAVEFORM_CACHE_MAX,
    StreamBody,
    _caches_for,
    stream_meeting_audio,
)
from listener.store import Store
from tests.fake_platform import FakePlatform

TEST_AUTH = "unit-media-key"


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


def _host_port(server: ServiceServer) -> tuple[str, int]:
    raw_host, port = server.server_address[0], int(server.server_address[1])
    return (raw_host.decode("ascii") if isinstance(raw_host, bytes) else str(raw_host)), port


def _get(server: ServiceServer, path: str, headers: dict[str, str] | None = None) -> tuple[int, dict[str, str], bytes]:
    host, port = _host_port(server)
    conn = http.client.HTTPConnection(host, port, timeout=15.0)
    try:
        conn.request("GET", path, headers={"Authorization": f"Bearer {TEST_AUTH}", **(headers or {})})
        resp = conn.getresponse()
        body = resp.read()
        hdrs = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, hdrs, body
    finally:
        conn.close()


def _post(server: ServiceServer, path: str, payload: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
    host, port = _host_port(server)
    conn = http.client.HTTPConnection(host, port, timeout=10.0)
    try:
        raw = json.dumps(payload or {}).encode("utf-8")
        hdrs = {"Authorization": f"Bearer {TEST_AUTH}", "Content-Type": "application/json"}
        conn.request("POST", path, body=raw, headers=hdrs)
        resp = conn.getresponse()
        return resp.status, json.loads(resp.read().decode("utf-8"))
    finally:
        conn.close()


def _sine_flac(freq: float, seconds: float, sr: int = 16000, amp: float = 0.25) -> tuple[bytes, int]:
    frames = round(seconds * sr)
    t = np.linspace(0.0, seconds, frames, endpoint=False, dtype=np.float32)
    return encode_flac((np.sin(2.0 * np.pi * freq * t) * amp).astype(np.float32), sr), frames


def _seed_minutes(store: Store, minutes: int, *, with_r: bool = True) -> int:
    mid = store.create_meeting(f"Audio {minutes}m", "system", None, None)
    flac_l, frames = _sine_flac(220.0, 60.0)
    flac_r, _ = _sine_flac(330.0, 60.0)
    for idx in range(minutes):
        store.insert_chunk(mid, "L", idx, idx * 60_000, frames, 16000, 0, flac_l)
        if with_r:
            store.insert_chunk(mid, "R", idx, idx * 60_000, frames, 16000, 0, flac_r)
    store.finish_meeting(mid, minutes * 60_000, MeetingStatus.PROCESSED)
    return mid


def _seed_edge_case(store: Store, kind: str) -> int:
    mid = store.create_meeting(f"Borda {kind}", "system", None, None)
    f5_l, n5 = _sine_flac(210.0, 5.0)
    f5_r, _ = _sine_flac(340.0, 5.0)
    if kind == "gap_10_5s":
        store.insert_chunk(mid, "L", 0, 0, n5, 16000, 0, f5_l)
        store.insert_chunk(mid, "L", 1, 15_500, n5, 16000, 0, f5_l)
        store.insert_chunk(mid, "R", 0, 0, n5, 16000, 0, f5_r)
        store.finish_meeting(mid, 25_000, MeetingStatus.PROCESSED)
    elif kind == "misaligned_start":
        f2_l, n2 = _sine_flac(260.0, 2.0)
        store.insert_chunk(mid, "L", 0, -500, n2, 16000, 0, f2_l)
        store.insert_chunk(mid, "R", 0, 250, n5, 16000, 0, f5_r)
        store.finish_meeting(mid, 6_000, MeetingStatus.PROCESSED)
    elif kind == "r_shorter":
        f10_l, n10 = _sine_flac(190.0, 10.0)
        f3_r, n3 = _sine_flac(410.0, 3.0)
        store.insert_chunk(mid, "L", 0, 0, n10, 16000, 0, f10_l)
        store.insert_chunk(mid, "R", 0, 0, n3, 16000, 0, f3_r)
        store.finish_meeting(mid, 10_000, MeetingStatus.PROCESSED)
    elif kind == "last_partial":
        f60_l, n60 = _sine_flac(220.0, 60.0)
        store.insert_chunk(mid, "L", 0, 0, n60, 16000, 0, f60_l)
        store.insert_chunk(mid, "L", 1, 60_000, n5, 16000, 0, f5_l)
        store.insert_chunk(mid, "R", 0, 0, n60, 16000, 0, f60_l)
        store.finish_meeting(mid, 63_500, MeetingStatus.PROCESSED)
    elif kind == "no_r":
        store.insert_chunk(mid, "L", 0, 0, n5, 16000, 0, f5_l)
        store.finish_meeting(mid, 5_000, MeetingStatus.PROCESSED)
    elif kind == "dur_shorter_than_audio":
        f60_l, n60 = _sine_flac(220.0, 60.0)
        store.insert_chunk(mid, "L", 0, 0, n60, 16000, 0, f60_l)
        store.insert_chunk(mid, "L", 1, 60_000, n60, 16000, 0, f60_l)
        store.insert_chunk(mid, "R", 0, 0, n60, 16000, 0, f60_l)
        store.finish_meeting(mid, 45_000, MeetingStatus.PROCESSED)
    return mid


def test_audio_ranges_match_legacy_wav_bytes(svc: tuple[ServiceServer, ServiceRuntime, Store]) -> None:
    """F6.3 (1B.1): 5 faixas na reunião de 60 min e todas as bordas são idênticas byte a byte ao WAV legado."""
    server, _rt, store = svc
    mid60 = _seed_minutes(store, 60)
    legacy60 = pcm_to_wav_bytes(*mix_meeting_audio(store, mid60))
    total = len(legacy60)
    ranges = [(0, 43), (0, 99_999), (1_919_000, 1_922_000), (86_400_000, 86_465_535), (total - 4096, total - 1)]
    for a, b in ranges:
        code, hdrs, part = _get(server, f"/api/meetings/{mid60}/audio", {"Range": f"bytes={a}-{b}"})
        assert code == 206
        assert hdrs["accept-ranges"] == "bytes"
        assert hdrs["cache-control"] == "private, no-cache"
        assert hdrs["content-range"] == f"bytes {a}-{b}/{total}"
        assert part == legacy60[a:b + 1]

    for kind in ("gap_10_5s", "misaligned_start", "r_shorter", "last_partial", "no_r", "dur_shorter_than_audio"):
        mid = _seed_edge_case(store, kind)
        legacy = pcm_to_wav_bytes(*mix_meeting_audio(store, mid))
        code, hdrs, body = _get(server, f"/api/meetings/{mid}/audio")
        assert code == 200 and body == legacy, f"divergência na borda {kind}"
        assert hdrs["etag"].startswith(f'"a{mid}-')
        mid_off = len(legacy) // 2
        c2, _, sub = _get(server, f"/api/meetings/{mid}/audio", {"Range": f"bytes={mid_off}-{min(len(legacy) - 1, mid_off + 2500)}"})
        assert c2 == 206 and sub == legacy[mid_off:mid_off + 2501]

    # Trecho curto (?channel&t0_ms&t1_ms) continua idêntico (Contrato 6)
    mid_clip = _seed_edge_case(store, "r_shorter")
    clip_legacy = pcm_to_wav_bytes(*mix_meeting_audio(store, mid_clip, 100, 500, channel="L"))
    c_clip, _, clip_body = _get(server, f"/api/meetings/{mid_clip}/audio?channel=L&t0_ms=100&t1_ms=500")
    assert c_clip == 200 and clip_body == clip_legacy


def test_audio_seek_aborts_cleanly(svc: tuple[ServiceServer, ServiceRuntime, Store]) -> None:
    """F6.3 (1B.1 / Contrato 17): abortar leitura por seek ou apagar reunião no meio encerra sem travar o servidor."""
    server, _rt, store = svc
    mid = _seed_minutes(store, 4)
    host, port = _host_port(server)
    for off in (0, 44, 1_920_044, 3_840_044, 7_679_000):
        conn = http.client.HTTPConnection(host, port, timeout=5.0)
        conn.request("GET", f"/api/meetings/{mid}/audio", headers={"Authorization": f"Bearer {TEST_AUTH}", "Range": f"bytes={off}-"})
        resp = conn.getresponse()
        assert resp.status == 206
        assert len(resp.read(128)) == 128
        conn.close()

    # Reunião apagada no meio de um fluxo multi-janela encerra a conexão sem travar
    conn_del = http.client.HTTPConnection(host, port, timeout=5.0)
    conn_del.request("GET", f"/api/meetings/{mid}/audio", headers={"Authorization": f"Bearer {TEST_AUTH}"})
    resp_del = conn_del.getresponse()
    assert resp_del.status == 200
    assert len(resp_del.read(65_536)) == 65_536
    store.delete_meeting(mid)
    with contextlib.suppress(http.client.IncompleteRead):
        rest = resp_del.read()
        assert len(rest) < 7_680_044
    conn_del.close()

    code, _, raw = _get(server, "/api/status")
    assert code == 200 and json.loads(raw.decode("utf-8"))["ok"] is True


def test_audio_stream_memory_under_40_mb(store: Store, tmp_path: Path) -> None:
    """F6.3 (1B.1): fluxo completo de 60 min mantém pico de memória Python/numpy abaixo de 40 MB e LRU <= 16."""
    rt = ServiceRuntime(store, FakePlatform(tmp_path / "plat"))
    try:
        mid = _seed_minutes(store, 60)
        import soundfile  # noqa: F401
        gc.collect()
        tracemalloc.start()
        body = stream_meeting_audio(rt, mid, {})
        assert isinstance(body, StreamBody)
        total_read = sum(len(chunk) for chunk in body.iter_range(0, body.total - 1))
        _cur, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        assert total_read == body.total
        assert peak < 40 * 1024 * 1024, f"pico acima de 40 MB: {peak / (1024 * 1024):.2f} MB"
        assert len(_caches_for(rt)._windows) <= AUDIO_WINDOW_CACHE_MAX
    finally:
        rt.shutdown()


def test_waveform_matches_legacy_peaks(svc: tuple[ServiceServer, ServiceRuntime, Store]) -> None:
    """F6.3 (1B.2 / Contrato 7): picos incrementais são idênticos ao `compute_waveform` e respeitam LRU de 8 reuniões."""
    server, rt, store = svc
    for kind in ("gap_10_5s", "r_shorter", "last_partial", "no_r", "dur_shorter_than_audio"):
        mid = _seed_edge_case(store, kind)
        samples, sr = mix_meeting_audio(store, mid)
        for bars in (40, 160):
            code, _, raw = _get(server, f"/api/meetings/{mid}/waveform?bars={bars}")
            assert code == 200
            data = json.loads(raw.decode("utf-8"))
            assert data["meeting_id"] == mid
            assert data["duration_ms"] == round(len(samples) * 1000 / sr)
            assert data["peaks"] == compute_waveform(samples, bars)

    empty_mid = store.create_meeting("Vazia", "system", None, None)
    code, _, raw = _get(server, f"/api/meetings/{empty_mid}/waveform")
    assert code == 200 and json.loads(raw.decode("utf-8")) == {"meeting_id": empty_mid, "duration_ms": 0, "peaks": []}

    # Evicção LRU acima de 8 reuniões
    for _ in range(WAVEFORM_CACHE_MAX + 2):
        m = _seed_edge_case(store, "no_r")
        code, _, _ = _get(server, f"/api/meetings/{m}/waveform")
        assert code == 200
    assert len(_caches_for(rt)._waveforms) <= WAVEFORM_CACHE_MAX


def test_waveform_pending_while_recording(svc: tuple[ServiceServer, ServiceRuntime, Store]) -> None:
    """F6.3 (1B.2 / Contrato 7): sem cache e gravando responde `pending: true`; com cache ou ao parar entrega os picos."""
    server, _rt, store = svc
    store.upsert_me("Ana")
    mid_cached = _seed_edge_case(store, "no_r")
    mid_uncached = _seed_edge_case(store, "r_shorter")

    code, _, raw_cached = _get(server, f"/api/meetings/{mid_cached}/waveform")
    assert code == 200 and json.loads(raw_cached.decode("utf-8"))["peaks"]

    st_start, _ = _post(server, "/api/recording/start", {"title": "Ativa", "source_kind": "system"})
    assert st_start == 200
    try:
        c_pend, _, raw_pend = _get(server, f"/api/meetings/{mid_uncached}/waveform")
        pend = json.loads(raw_pend.decode("utf-8"))
        assert c_pend == 200 and pend == {"meeting_id": mid_uncached, "duration_ms": 10_000, "peaks": [], "pending": True}

        c_hit, _, raw_hit = _get(server, f"/api/meetings/{mid_cached}/waveform")
        hit = json.loads(raw_hit.decode("utf-8"))
        assert c_hit == 200 and "pending" not in hit and len(hit["peaks"]) > 0
    finally:
        _post(server, "/api/recording/stop")

    c_after, _, raw_after = _get(server, f"/api/meetings/{mid_uncached}/waveform")
    after = json.loads(raw_after.decode("utf-8"))
    assert c_after == 200 and "pending" not in after and len(after["peaks"]) > 0
