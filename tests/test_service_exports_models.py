"""Testes de exportações (.docx/áudio/MP4), trava de vozes, teste HF e preparo de modelos no serviço (Lote W1.4, D-126)."""
from __future__ import annotations

import base64
import io
import json
import queue
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import av
import docx
import numpy as np
import pytest

from listener.capture.audio import encode_flac
from listener.model import HEAVY_JOB_KINDS, Attribution, ClusterStatus, JobStatus, MeetingStatus, SegmentSource, SummaryKind
from listener.pipeline import hf_check
from listener.platform.screen_types import Frame
from listener.screen_rec.segment import SegmentEncoder
from listener.service import ServiceRuntime, ServiceServer
from listener.store import Store
from listener.store.segments import ClusterInsert, SegmentInsert
from listener.store.summaries import SummaryInsert
from tests.fake_platform import FakePlatform
from tests.log_privacy import leaks

TEST_AUTH = "unit-w14-key"


class _LineChild:
    """Subprocesso simulado para `--hf-check` e `--prepare-rag`."""

    def __init__(self, argv: list[str], env: Mapping[str, str] | None, pid: int, *, on_stdin: Any = None) -> None:
        self.argv, self.env, self.pid = list(argv), dict(env or {}), pid
        self.received = bytearray()
        self.killed = False
        self.closed = threading.Event()
        self.returncode: int | None = None
        self._q: queue.Queue[bytes | None] = queue.Queue()
        self._on_stdin = on_stdin
        self.stdin = _FakeIn(self)
        self.stdout = _FakeOut(self._q)

    def push(self, msg: dict[str, Any]) -> None:
        self._q.put((json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8"))

    def finish(self, code: int) -> None:
        if not self.closed.is_set():
            self.returncode = code
            self.closed.set()
            self._q.put(None)

    def poll(self) -> int | None:
        return self.returncode if self.closed.is_set() else None

    def wait(self, timeout: float | None = None) -> int:
        if not self.closed.wait(timeout):
            raise TimeoutError("filho em execução")
        return int(self.returncode or 0)

    def kill(self) -> None:
        self.killed = True
        self.finish(-9)

    def terminate(self) -> None:
        self.kill()


class _FakeIn:
    def __init__(self, child: _LineChild) -> None:
        self._child = child

    def write(self, data: bytes, /) -> int:
        self._child.received.extend(data)
        return len(data)

    def flush(self) -> None:
        pass

    def close(self) -> None:
        if self._child._on_stdin is not None:
            self._child._on_stdin(self._child, self._child.received.decode("utf-8", errors="replace").strip())


class _FakeOut:
    def __init__(self, q: queue.Queue[bytes | None]) -> None:
        self._q = q

    def readline(self, size: int = -1, /) -> bytes:
        del size
        item = self._q.get()
        return b"" if item is None else item

    def close(self) -> None:
        pass


@pytest.fixture
def svc_exp(store: Store, tmp_path: Path) -> Iterator[tuple[ServiceServer, ServiceRuntime, FakePlatform, Store]]:
    plat = FakePlatform(tmp_path / "plat")
    rt = ServiceRuntime(store, plat)
    ui_dir = tmp_path / "ui"
    ui_dir.mkdir()
    (ui_dir / "index.html").write_text("<html></html>", encoding="utf-8")
    server = ServiceServer(rt, port=0, token=TEST_AUTH, ui_dir=ui_dir)
    t = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    t.start()
    try:
        yield server, rt, plat, store
    finally:
        server.shutdown()
        server.server_close()
        rt.shutdown()
        t.join(timeout=2.0)


def _req(server: ServiceServer, method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, Any, Any]:
    headers = {"Authorization": f"Bearer {TEST_AUTH}", "Origin": "http://127.0.0.1:5173"}
    data = json.dumps(body).encode("utf-8") if body is not None else None
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{server.base_url}{path}", data=data, headers=headers, method=method)  # noqa: S310
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:  # noqa: S310
            raw = resp.read()
            ctype = resp.headers.get("Content-Type", "")
            payload = json.loads(raw.decode("utf-8")) if "json" in ctype else raw
            return resp.status, payload, dict(resp.headers.items())
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8")), {}


def _wait_event(q: Any, want: str, pred: Any = None, timeout: float = 10.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            msg = q.get(timeout=0.05)
        except queue.Empty:
            continue
        if msg is not None and msg.event == want and (pred is None or pred(msg.data)):
            return msg.data
    raise AssertionError(f"evento {want!r} não chegou em {timeout}s")


def _seed_meeting_media(store: Store, *, pending: bool = False, with_screen: bool = False) -> tuple[int, int, int]:
    store.upsert_me("Ana", "ana@ex.com", "CTO", "Acme")
    other_id = store.people.create_person("Bruno", "bruno@ex.com", "PM", "Acme")
    mid = store.create_meeting("Planejamento W14", "ms-teams.exe", None, "Bruno", language="pt-BR")
    t = np.linspace(0, 1.5, 24000, endpoint=False, dtype=np.float32)
    tone = (0.25 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
    store.insert_chunk(mid, "L", 0, 0, 1500, 16000, 24000, encode_flac(tone, 16000))
    store.insert_chunk(mid, "R", 0, 0, 1500, 16000, 24000, encode_flac(tone, 16000))
    store.finish_meeting(mid, 1500, MeetingStatus.PROCESSED)
    jid = store.jobs.enqueue(mid)
    store.jobs.claim(pid=1, kinds=HEAVY_JOB_KINDS)
    store.jobs.finish(jid, JobStatus.DONE)
    vec = np.ones(8, dtype=np.float32)
    status = ClusterStatus.UNNAMED if pending else ClusterStatus.CONFIRMED
    pid = None if pending else other_id
    cids = store.segments.insert_clusters([ClusterInsert(mid, jid, "R", "SPEAKER_00", 1200, vec, "emb", status, pid, 0.9, None)])
    cid = cids["SPEAKER_00"]
    store.segments.insert_segments([
        SegmentInsert(mid, jid, "R", 100, 1400, "Vamos fechar o escopo hoje.", Attribution.PYANNOTE,
                      SegmentSource.FINAL, "SPEAKER_00", cid, pid),
    ])
    store.summaries.insert(SummaryInsert(mid, SummaryKind.MINUTES, "{}", "## Resumo\nEscopo aprovado.", "gemini",
                                         "gemini-2.5-flash", "minutes/1.0", None, None, "pt-BR"))
    if with_screen:
        store.screen.ensure_file(mid)
        enc = SegmentEncoder(320, 180, 1920, 5)
        bgra = np.full((180, 320, 4), 120, dtype=np.uint8)
        bgra[:, :160, 0] = 30
        bgra[..., 3] = 255
        enc.add(Frame(bgra.tobytes(), 320, 180, 320 * 4), 0)
        seg = enc.close()
        assert seg is not None
        store.screen.insert_chunk(mid, idx=0, t_start_ms=0, t_end_ms=1500, frames=seg.frames,
                                  width=seg.width, height=seg.height, codec=seg.codec, data=seg.data)
    return mid, cid, other_id


def test_export_docx_and_audio_with_progress_sse(svc_exp: Any) -> None:
    server, rt, _plat, store = svc_exp
    mid, _cid, _pid = _seed_meeting_media(store, pending=False, with_screen=False)
    sub = rt.bus.subscribe()

    code, opts, _ = _req(server, "GET", f"/api/meetings/{mid}/export-options")
    assert code == 200 and opts["docx_available"] is True and opts["has_audio"] is True
    assert any(f["key"] == "wav" for f in opts["audio_formats"])

    code, doc_res, _ = _req(server, "POST", f"/api/meetings/{mid}/export", {"format": "docx"})
    assert code == 200 and doc_res["filename"].endswith(".docx") and doc_res["content_b64"]
    opened = docx.Document(io.BytesIO(base64.b64decode(doc_res["content_b64"])))
    full_text = "\n".join(p.text for p in opened.paragraphs)
    assert "Planejamento W14" in full_text and "Escopo aprovado" in full_text and "Bruno" in full_text

    code, started, _ = _req(server, "POST", f"/api/meetings/{mid}/export-media", {"kind": "audio", "format": "wav"})
    assert code == 200 and started["ok"] is True
    done = _wait_event(sub, "export.progress", lambda d: d.get("state") == "done")
    assert done["percent"] == 100 and done["export_id"] == started["export_id"]

    code, wav_bytes, hdrs = _req(server, "GET", started["download_url"])
    assert code == 200 and wav_bytes[:4] == b"RIFF"
    assert "attachment;" in hdrs.get("Content-Disposition", "")
    rt.bus.unsubscribe(sub)


def test_export_video_blocks_pending_voices_and_generates_mp4_after_review(svc_exp: Any) -> None:
    server, rt, _plat, store = svc_exp
    mid, cid, pid = _seed_meeting_media(store, pending=True, with_screen=True)
    sub = rt.bus.subscribe()

    code, blocked, _ = _req(server, "POST", f"/api/meetings/{mid}/export-media", {"kind": "video"})
    assert code == 200 and blocked["ok"] is False and blocked["blocked"] == "pending_voices" and blocked["pending_voices"] == 1

    assert _req(server, "POST", f"/api/meetings/{mid}/review/confirm", {"cluster_id": cid, "person_id": pid})[0] == 200
    code, started, _ = _req(server, "POST", f"/api/meetings/{mid}/export-media",
                            {"kind": "video", "prefer_llm": True, "with_text_track": True, "with_screen": True})
    assert code == 200 and started["ok"] is True
    done = _wait_event(sub, "export.progress", lambda d: d.get("state") == "done")
    assert done["kind"] == "video" and done["percent"] == 100

    code, mp4_bytes, _ = _req(server, "GET", started["download_url"])
    assert code == 200 and len(mp4_bytes) > 1000
    with av.open(io.BytesIO(mp4_bytes), mode="r") as container:
        assert len(container.streams.video) == 1 and len(container.streams.audio) == 1
        assert (container.streams.video[0].width, container.streams.video[0].height) == (1920, 1080)
    rt.bus.unsubscribe(sub)


def test_export_media_cancel(svc_exp: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from listener.media import audio as media_audio

    server, rt, _plat, store = svc_exp
    mid, _cid, _pid = _seed_meeting_media(store, pending=False, with_screen=False)
    entered = threading.Event()
    sub = rt.bus.subscribe()

    def slow_write(_store: Store, _plan: Any, _target: Path, _fmt: Any, tick: Any) -> Path:
        entered.set()
        while True:
            if tick("peak", 0.2):
                raise media_audio.ExportCancelledError
            time.sleep(0.02)

    monkeypatch.setattr(media_audio, "write_audio", slow_write)
    code, started, _ = _req(server, "POST", f"/api/meetings/{mid}/export-media", {"kind": "audio", "format": "wav"})
    assert code == 200 and started["ok"] is True
    assert entered.wait(2.0)

    assert _req(server, "POST", f"/api/exports/{started['export_id']}/cancel")[0] == 200
    ev = _wait_event(sub, "export.progress", lambda d: d.get("state") == "cancelled")
    assert ev["export_id"] == started["export_id"]
    rt.bus.unsubscribe(sub)


def test_huggingface_token_check_via_child_and_timeout(svc_exp: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    server, rt, plat, _store = svc_exp
    code, empty_res, _ = _req(server, "POST", "/api/providers/huggingface/test", {"token": ""})
    assert code == 200 and empty_res["ok"] is False and empty_res["status"] == "invalid"

    children: list[_LineChild] = []

    def spawn(argv: list[str], env: Mapping[str, str] | None = None) -> Any:
        def respond(child: _LineChild, secret: str) -> None:
            replies = {
                "hf_ok": (hf_check.result(hf_check.Status.OK, hf_check.OK_TEXT), 0),
                "hf_gated": (hf_check.result(hf_check.Status.GATED, hf_check.gated_text(hf_check.EMBEDDING_REPO),
                                             hf_check.EMBEDDING_REPO), 1),
            }
            if secret in replies:
                msg, code = replies[secret]
                child.push(msg)
                child.finish(code)

        c = _LineChild(argv, env, 8100 + len(children), on_stdin=respond)
        children.append(c)
        return c

    monkeypatch.setattr(plat, "spawn_child", spawn)

    code, ok_res, _ = _req(server, "POST", "/api/providers/huggingface/test", {"token": "hf_ok"})
    assert code == 200 and ok_res["ok"] is True and ok_res["badge"] == "Conectado"
    assert "--hf-check" in children[0].argv and not any("hf_ok" in a for a in children[0].argv)
    assert children[0].received.decode().strip() == "hf_ok"

    code, gated_res, _ = _req(server, "POST", "/api/providers/huggingface/test", {"token": "hf_gated"})
    assert code == 200 and gated_res["ok"] is False and gated_res["badge"] == "Falta aceitar os termos"

    rt.models.hf_deadline_s = 0.12
    code, timeout_res, _ = _req(server, "POST", "/api/providers/huggingface/test", {"token": "hf_slow"})
    assert code == 200 and timeout_res["ok"] is False and timeout_res["status"] == "timeout"
    assert children[-1].killed is True


def test_models_prepare_progress_cancel_and_interrupt_on_recording(svc_exp: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    server, rt, plat, _store = svc_exp
    children: list[_LineChild] = []

    def spawn(argv: list[str], env: Mapping[str, str] | None = None) -> Any:
        c = _LineChild(argv, env, 8200 + len(children))
        children.append(c)
        return c

    monkeypatch.setattr(plat, "spawn_child", spawn)
    sub = rt.bus.subscribe()

    code, st, _ = _req(server, "GET", "/api/models/status")
    assert code == 200 and "live" not in st and "rag" in st and "pyannote" in st

    assert _req(server, "POST", "/api/models/prepare", {"what": "live"})[0] == 400

    code, prep, _ = _req(server, "POST", "/api/models/prepare", {"what": "rag"})
    assert code == 200 and prep["ok"] is True and "--prepare-rag" in children[0].argv
    children[0].push({"type": "progress", "model": "e5-small", "status": "baixando", "fraction": 0.5})
    assert _wait_event(sub, "models.prepare", lambda d: d.get("fraction") == 0.5)["model"] == "e5-small"
    children[0].push({"type": "done"})
    children[0].finish(0)
    assert _wait_event(sub, "models.prepare", lambda d: d.get("state") == "done")["fraction"] == 1.0

    assert _req(server, "POST", "/api/models/prepare", {"what": "rag"})[0] == 200
    assert _req(server, "POST", "/api/models/prepare", {"what": "rag"})[1]["blocked"] == "running"
    assert _req(server, "POST", "/api/models/cancel")[0] == 200
    assert children[1].killed is True
    assert _wait_event(sub, "models.prepare", lambda d: d.get("state") == "error")["state"] == "error"

    assert _req(server, "POST", "/api/models/prepare", {"what": "rag"})[0] == 200
    assert _req(server, "POST", "/api/recording/start", {"source_kind": "system"})[0] == 200
    assert children[2].killed is True
    ev_int = _wait_event(sub, "models.prepare", lambda d: "interrompido" in str(d.get("message")))
    assert ev_int["state"] == "error"
    assert _req(server, "POST", "/api/recording/stop")[0] == 200
    rt.bus.unsubscribe(sub)


def test_w14_modules_respect_log_privacy() -> None:
    root = Path(__file__).resolve().parent.parent
    targets = (
        root / "listener" / "service" / "export_controller.py",
        root / "listener" / "service" / "models_controller.py",
        root / "listener" / "media" / "pil_frames.py",
        root / "listener" / "media" / "guards.py",
    )
    assert {p.name: leaks(p) for p in targets} == {p.name: [] for p in targets}
