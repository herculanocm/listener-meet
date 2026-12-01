"""Testes do ao vivo (--live), resumo parcial, sugestões ao vivo + tela e dossiê no serviço local (Lote W1.1, F6 / D-126)."""
from __future__ import annotations

import ast
import asyncio
import json
import queue
import subprocess
import threading
import time
import urllib.error
import urllib.request
from collections.abc import AsyncIterator, Iterator, Mapping
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from listener.live.protocol import BYE, CAPTION, CPU, ERROR, READY, STATE
from listener.llm.base import LlmStream
from listener.llm.types import Capability, Completion, ProviderKind, Request, Usage
from listener.model import EventType, ScreenSource, ScreenStatus, SummaryKind
from listener.platform.screen_types import Frame, MeetingWindow, ScreenRect
from listener.service import ServiceRuntime, ServiceServer, screen_capture
from listener.store import Store
from listener.store.actions import ActionInsert
from listener.store.captions import CaptionInsert
from listener.store.summaries import SummaryInsert
from tests.fake_platform import FakePlatform

TEST_AUTH = "unit-w11-key"
LLM_KEY = "AIzaSy-teste-servico-w11-1234567890"


class _ScriptedStdout:
    def __init__(self, q: queue.Queue[bytes | None]) -> None:
        self._q = q

    def readline(self, size: int = -1, /) -> bytes:
        del size
        item = self._q.get()
        return b"" if item is None else item

    def close(self) -> None:
        pass


class _ScriptedStdin:
    def __init__(self, child: _ScriptedChild) -> None:
        self._child = child

    def write(self, data: bytes, /) -> int:
        if self._child.closed.is_set():
            raise BrokenPipeError("filho encerrado")
        self._child.received.extend(data)
        return len(data)

    def flush(self) -> None:
        pass

    def close(self) -> None:
        self._child.eof_seen.set()
        if self._child.exit_on_eof and not self._child.ignore_eof:
            if self._child.emit_bye_on_eof:
                self._child.push({"type": BYE, "captions": self._child.captions_sent, "dropped": 0})
            self._child.finish(0)


class _ScriptedChild:
    def __init__(self, argv: list[str], env: Mapping[str, str] | None, pid: int, *,
                 ignore_eof: bool = False, exit_on_eof: bool = True, emit_bye_on_eof: bool = True) -> None:
        self.argv, self.env, self.pid = list(argv), dict(env or {}), pid
        self.ignore_eof, self.exit_on_eof, self.emit_bye_on_eof = ignore_eof, exit_on_eof, emit_bye_on_eof
        self.received = bytearray()
        self.eof_seen = threading.Event()
        self.closed = threading.Event()
        self.killed = False
        self.returncode: int | None = None
        self.captions_sent = 0
        self._q: queue.Queue[bytes | None] = queue.Queue()
        self.stdin = _ScriptedStdin(self)
        self.stdout = _ScriptedStdout(self._q)

    def push(self, msg: dict[str, Any]) -> None:
        if msg.get("type") == CAPTION:
            self.captions_sent += 1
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
            raise subprocess.TimeoutExpired(self.argv, timeout or 0.0)
        return int(self.returncode or 0)

    def kill(self) -> None:
        self.killed = True
        self.finish(-9)

    def terminate(self) -> None:
        self.kill()


class _ScriptedSuggestProvider:
    id = "gemini"
    kind = ProviderKind.GEMINI
    capabilities = frozenset({Capability.TEXT, Capability.JSON, Capability.STREAMING, Capability.IMAGE_IN})

    def __init__(self, pieces: list[str], *, hang: bool = False) -> None:
        self.pieces, self.hang = pieces, hang
        self.requests: list[Request] = []

    def stream(self, req: Request) -> LlmStream:
        self.requests.append(req)

        async def chunks() -> AsyncIterator[str]:
            for piece in self.pieces:
                yield piece
                await asyncio.sleep(0.01)
            if self.hang:
                await asyncio.sleep(30.0)

        return LlmStream(chunks(), lambda text: Completion(text, None, Usage(300, 90), "gemini-2.5-flash", 10))

    async def aclose(self) -> None:
        return None


@pytest.fixture
def svc_live(
    store: Store, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> Iterator[tuple[ServiceServer, ServiceRuntime, FakePlatform, Store]]:
    monkeypatch.setenv("LISTENER_LIVE", "fake")
    monkeypatch.setenv("LISTENER_LLM", "fake")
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


def _req(server: ServiceServer, method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, Any]:
    headers = {"Authorization": f"Bearer {TEST_AUTH}", "Origin": "http://127.0.0.1:5173"}
    data = json.dumps(body).encode("utf-8") if body is not None else None
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{server.base_url}{path}", data=data, headers=headers, method=method)  # noqa: S310
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:  # noqa: S310
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8"))


def _wait_event(q: Any, want: str, pred: Any = None, timeout: float = 3.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            msg = q.get(timeout=0.05)
        except queue.Empty:
            continue
        if msg is not None and msg.event == want and (pred is None or pred(msg.data)):
            return msg.data
    raise AssertionError(f"evento {want!r} não chegou em {timeout}s")


def _ready_gemini(store: Store) -> None:
    store.providers.update_provider("gemini", api_key=LLM_KEY, fast_model="gemini-2.5-flash", strong_model="gemini-2.5-pro")
    store.providers.set_price("gemini", "gemini-2.5-flash", 0.30, 2.50, 0.075)


def test_live_child_spawns_receives_captions_cpu_and_closes_on_stop(svc_live: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    server, rt, plat, store = svc_live
    store.upsert_me("Ana")
    children: list[_ScriptedChild] = []

    def spawn(argv: list[str], env: Mapping[str, str] | None = None) -> Any:
        c = _ScriptedChild(argv, env, 7001 + len(children))
        children.append(c)
        return c

    monkeypatch.setattr(plat, "spawn_child", spawn)
    sub = rt.bus.subscribe()
    code, started = _req(server, "POST", "/api/recording/start", {"title": "Daily", "source_kind": "system", "live_enabled": True})
    assert code == 200 and started["active"] is True and len(children) == 1
    mid = started["meeting_id"]
    child = children[0]
    assert "--live" in child.argv

    child.push({"type": READY, "model": "small", "names": True})
    assert _wait_event(sub, "live.state", lambda d: d.get("state") == "live")["state"] == "live"
    child.push({"type": STATE, "state": "names_ready"})
    assert _wait_event(sub, "live.state", lambda d: d.get("state") == "names_ready")["state"] == "names_ready"
    child.push({"type": CAPTION, "id": 10, "channel": "R", "t_start_ms": 100, "t_end_ms": 900, "text": "Bom dia"})
    cap = _wait_event(sub, "live.caption")
    assert cap["text"] == "Bom dia" and cap["meeting_id"] == mid
    child.push({"type": CPU, "app_pct": 1.2, "live_pct": 4.5})
    time.sleep(0.05)

    code, snap = _req(server, "GET", "/api/recording/state")
    assert code == 200 and snap["live_status"] == "live" and snap["live_names_status"] == "ok"

    code, _ = _req(server, "POST", "/api/recording/stop")
    assert code == 200
    assert child.eof_seen.wait(2.0) and not child.killed
    assert any(e["type"] == EventType.LIVE_CPU for e in store.list_events(mid))
    rt.bus.unsubscribe(sub)


def test_live_missing_models_marks_unavailable_and_keeps_recording(svc_live: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    server, rt, _plat, store = svc_live
    store.upsert_me("Ana")
    monkeypatch.delenv("LISTENER_LIVE", raising=False)
    store.set_setting("pipeline.models_dir", str(tmp_path / "sem_modelos"))
    sub = rt.bus.subscribe()
    code, started = _req(server, "POST", "/api/recording/start", {"title": "Sem ao vivo", "source_kind": "system", "live_enabled": True})
    assert code == 200 and started["active"] is True and started["live_status"] == "unavailable"
    assert _wait_event(sub, "toast")["kind"] == "warning"
    assert _req(server, "POST", "/api/recording/stop")[0] == 200
    rt.bus.unsubscribe(sub)


def test_live_crash_retries_once_then_marks_crashed(svc_live: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    server, rt, plat, store = svc_live
    store.upsert_me("Ana")
    children: list[_ScriptedChild] = []

    def spawn(argv: list[str], env: Mapping[str, str] | None = None) -> Any:
        c = _ScriptedChild(argv, env, 7100 + len(children))
        children.append(c)
        return c

    monkeypatch.setattr(plat, "spawn_child", spawn)
    sub = rt.bus.subscribe()
    try:
        assert _req(server, "POST", "/api/recording/start", {"source_kind": "system", "live_enabled": True})[0] == 200
        assert len(children) == 1
        children[0].push({"type": ERROR, "message": "queda simulada", "retry": True})
        children[0].finish(-1)
        # F6.4 (E, D-135): o 1º `starting` já está na fila; esperar `restarting` e depois o `starting` da retentativa
        assert _wait_event(sub, "live.state", lambda d: d.get("state") == "restarting", timeout=10.0)["state"] == "restarting"
        assert _wait_event(sub, "live.state", lambda d: d.get("state") == "starting", timeout=10.0)["state"] == "starting"
        assert len(children) == 2
        children[1].finish(-1)
        assert _wait_event(sub, "toast", timeout=10.0)["kind"] == "error"
        assert _req(server, "GET", "/api/recording/state")[1]["live_status"] == "crashed"
        assert _req(server, "POST", "/api/recording/stop")[0] == 200
    finally:
        rt.bus.unsubscribe(sub)


def test_cancel_recording_terminates_live_child(svc_live: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    server, _rt, plat, store = svc_live
    store.upsert_me("Ana")
    children: list[_ScriptedChild] = []

    def spawn(argv: list[str], env: Mapping[str, str] | None = None) -> Any:
        c = _ScriptedChild(argv, env, 7200, ignore_eof=True)
        children.append(c)
        return c

    monkeypatch.setattr(plat, "spawn_child", spawn)
    code, started = _req(server, "POST", "/api/recording/start", {"source_kind": "system", "live_enabled": True})
    assert code == 200 and len(children) == 1
    code, cancelled = _req(server, "POST", "/api/recording/cancel")
    assert code == 200 and cancelled["cancelled"] is True
    assert children[0].killed is True and store.get_meeting(started["meeting_id"]) is None


def test_partial_manual_and_shared_budget_stops_partial_and_suggest(svc_live: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    server, rt, plat, store = svc_live
    store.upsert_me("Eu")
    _ready_gemini(store)
    monkeypatch.setattr(plat, "spawn_child", lambda argv, env=None: _ScriptedChild(argv, env, 7300))
    sub = rt.bus.subscribe()
    _, started = _req(server, "POST", "/api/recording/start", {"source_kind": "system", "live_enabled": True})
    mid = started["meeting_id"]
    rt.live._on_live_message(rt.live._live, {"type": READY, "model": "small"})
    store.captions.insert(CaptionInsert(mid, "R", 1000, 4000, "Vamos fechar sexta", None, "Bruno"))

    code, res = _req(server, "POST", "/api/recording/partial")
    assert code == 200 and res["ok"] is True
    upd = _wait_event(sub, "partial.updated")
    assert upd["meeting_id"] == mid and store.summaries.current(mid, SummaryKind.PARTIAL) is not None

    store.set_setting("llm.cost_alert_usd", "0.00001")
    store.captions.insert(CaptionInsert(mid, "R", 5000, 8000, "Nova fala fora do orçamento", None, "Bruno"))
    _req(server, "POST", "/api/recording/partial")
    sug_state = _wait_event(sub, "suggest.state")
    assert sug_state["budget_stopped"]
    assert _req(server, "GET", "/api/recording/state")[1]["suggest"]["budget_stopped"]
    code, blocked = _req(server, "POST", "/api/recording/suggest", {"mode": "fala"})
    assert code == 400 and "metade do alerta" in blocked["error"]
    _req(server, "POST", "/api/recording/stop")
    rt.bus.unsubscribe(sub)


def test_suggest_streams_options_rates_goal_and_cancels(svc_live: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    server, rt, plat, store = svc_live
    store.upsert_me("Carla", role="CTO")
    _ready_gemini(store)
    monkeypatch.setattr(plat, "spawn_child", lambda argv, env=None: _ScriptedChild(argv, env, 7400))
    sub = rt.bus.subscribe()
    _, started = _req(server, "POST", "/api/recording/start", {"source_kind": "system", "live_enabled": True})
    mid = started["meeting_id"]
    rt.live._on_live_message(rt.live._live, {"type": READY, "model": "small"})
    cid = store.captions.insert(CaptionInsert(mid, "R", 1000, 3000, "Qual o SLA de resposta?", None, "Ana"))

    code, g = _req(server, "POST", "/api/recording/goal", {"goal": "Fechar SLA 24h"})
    assert code == 200 and g["goal"] == "Fechar SLA 24h"
    payload = json.dumps({"thread_summary": "Alinhando SLA", "options": [
        {"kind": "Perguntar", "text": "O prazo de 24h vale aos finais de semana?", "facts": [cid]},
        {"kind": "Propor o próximo passo", "text": "Vamos registrar SLA de 24h úteis.", "facts": [cid]},
    ]}, ensure_ascii=False)
    rt.live.suggest.provider = _ScriptedSuggestProvider([payload[:55], payload[55:]])

    code, req_res = _req(server, "POST", "/api/recording/suggest", {"mode": "fala", "chips": ["mais curta"], "nudge": "direta"})
    assert code == 200 and req_res["in_flight"] is True
    assert _wait_event(sub, "suggest.option")["kind"] == "Perguntar"
    done = _wait_event(sub, "suggest.done")
    assert done["outcome"] == "done" and len(done["options"]) == 2
    oid = done["options"][0]["id"]

    code, rated = _req(server, "POST", "/api/recording/suggest/rate", {"option_id": oid, "rating": 0, "reason": "tom errado", "used": True})
    assert code == 200 and rated["option"]["rating"] == 0 and rated["option"]["reason"] == "tom errado" and rated["option"]["used"] == 1
    assert _wait_event(sub, "suggest.rated")["option_id"] == oid

    rt.live.suggest.provider = _ScriptedSuggestProvider([payload[:30]], hang=True)
    assert _req(server, "POST", "/api/recording/suggest", {"mode": "situar"})[0] == 200
    assert _req(server, "POST", "/api/recording/suggest/cancel")[1]["cancelled"] is True
    assert _wait_event(sub, "suggest.done")["outcome"] == "cancelled"
    _req(server, "POST", "/api/recording/stop")
    rt.bus.unsubscribe(sub)


def test_suggest_with_screen_consent_capture_empty_and_covered(svc_live: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    server, rt, plat, store = svc_live
    store.upsert_me("Carla")
    _ready_gemini(store)
    store.set_setting("suggest.screen", "1")
    plat.meeting_win = MeetingWindow(ScreenRect(0, 0, 800, 600), plat.screen_monitors[0], (), "ms-teams.exe")
    monkeypatch.setattr(plat, "spawn_child", lambda argv, env=None: _ScriptedChild(argv, env, 7500))
    sub = rt.bus.subscribe()
    _, started = _req(server, "POST", "/api/recording/start", {"source_kind": "system", "live_enabled": True})
    mid = started["meeting_id"]
    rt.live._on_live_message(rt.live._live, {"type": READY, "model": "small"})
    cid = store.captions.insert(CaptionInsert(mid, "R", 1000, 3000, "Olhem o gráfico", None, "Ana"))

    code, consent = _req(server, "POST", "/api/recording/suggest", {"mode": "fala", "screen": True})
    assert code == 200 and consent == {"ok": False, "needs_consent": True, "provider": "Gemini"}
    assert store.suggestions.list_for_meeting(mid) == []

    payload = json.dumps({"thread_summary": "Gráfico", "screen_summary": "Slide Q4", "options": [
        {"kind": "Perguntar", "text": "O pico no slide é outubro?", "facts": [cid], "screen": True},
    ]}, ensure_ascii=False)
    rt.live.suggest.provider = _ScriptedSuggestProvider([payload])
    code, ok = _req(server, "POST", "/api/recording/suggest", {"mode": "fala", "screen": True, "confirm_screen": True})
    assert code == 200 and ok["with_screen"] is True
    scr_ev = _wait_event(sub, "suggest.screen")
    assert scr_ev["status"] == ScreenStatus.SENT and scr_ev["thumb_b64"]
    done = _wait_event(sub, "suggest.done")
    assert done["outcome"] == "done" and done["with_screen"] is True
    # F6.3 (1A.4 / Contrato 14): snapshot entrega thumb_url sem thumb_b64 inline.
    snap_item = _req(server, "GET", "/api/recording/state")[1]["suggest"]["items"][0]
    assert snap_item["screen"]["thumb_url"] == f"/api/live/suggestions/{snap_item['id']}/thumb"
    assert "thumb_b64" not in snap_item["screen"]

    # Preta / vazia e >= 80% coberta em `screen_capture.prepare`
    target = screen_capture.Target(ScreenRect(0, 0, 200, 100), ScreenSource.WINDOW, "janela do Teams")
    black = Frame(bytes([0, 0, 0, 255] * 200 * 100), 200, 100, 200 * 4)
    assert screen_capture.prepare(black, target, keep=False).status == ScreenStatus.EMPTY
    cov = screen_capture.Target(ScreenRect(0, 0, 200, 100), ScreenSource.WINDOW, "janela do Teams",
                                covered=(ScreenRect(0, 0, 180, 100),))
    grad = np.full((100, 200, 4), 128, dtype=np.uint8)
    grad[:, :100, 0] = 20
    assert screen_capture.prepare(Frame(grad.tobytes(), 200, 100, 200 * 4), cov, keep=False).note == screen_capture.COVERED_NOTE
    _req(server, "POST", "/api/recording/stop")
    rt.bus.unsubscribe(sub)


def test_live_caption_refreshes_dossier_and_triggers_name_hint(svc_live: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    server, rt, plat, store = svc_live
    store.upsert_me("Carla", role="CTO")
    bruno_id = store.people.create_person("Bruno", role="PM")
    old_mid = store.create_meeting("Anterior", "ms-teams.exe", None, "Bruno")
    old_sid = store.summaries.insert(SummaryInsert(old_mid, SummaryKind.MINUTES, "{}", "## Ata", "gemini",
                                                   "gemini-2.5-flash", "minutes/1.0", None, None, "pt-BR"))
    store.actions.insert_many([ActionInsert(old_mid, old_sid, "Enviar contrato revisado", "Bruno", bruno_id, None, None, None, None)])
    store.finish_meeting(old_mid, 1000)
    children: list[_ScriptedChild] = []

    def spawn(argv: list[str], env: Mapping[str, str] | None = None) -> Any:
        c = _ScriptedChild(argv, env, 7600)
        children.append(c)
        return c

    monkeypatch.setattr(plat, "spawn_child", spawn)
    sub = rt.bus.subscribe()

    assert _req(server, "POST", "/api/recording/start", {"source_kind": "system", "live_enabled": True, "suggest_enabled": True})[0] == 200
    children[0].push({"type": CAPTION, "id": 5, "channel": "R", "person_id": bruno_id, "label": "Bruno",
                      "t_start_ms": 200, "t_end_ms": 1500, "text": "Carla, você consegue revisar hoje?"})
    assert _wait_event(sub, "suggest.hint")["active"] is True
    deadline = time.monotonic() + 2.0
    while not (rt.live.suggest._dossier and "Enviar contrato revisado" in rt.live.suggest._dossier) and time.monotonic() < deadline:
        time.sleep(0.02)
    assert rt.live.suggest._dossier and "Enviar contrato revisado" in rt.live.suggest._dossier
    assert _req(server, "GET", "/api/recording/state")[1]["suggest"]["name_hint"] is True
    _req(server, "POST", "/api/recording/stop")
    rt.bus.unsubscribe(sub)


def test_service_modules_never_import_qt_torch_or_top_level_sdks() -> None:
    root = Path(__file__).resolve().parent.parent / "listener" / "service"
    banned = {"PySide6", "torch", "faster_whisper", "pyannote", "onnxruntime", "google", "openai", "anthropic", "httpx", "truststore"}
    lazy_boot_only = {"PIL", "numpy", "scipy"}
    eager_allowed = {"review_people_api.py"}
    offenders: list[str] = []
    for path in sorted(root.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.Import):
                mods = [a.name.split(".")[0] for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                if node.level >= 2 and mod.startswith("ui"):
                    offenders.append(f"{path.name}: {mod}")
                mods = [mod.split(".")[0]]
            else:
                continue
            blocked = banned if path.name in eager_allowed else (banned | lazy_boot_only)
            offenders += [f"{path.name}: {m}" for m in mods if m in blocked]
    assert offenders == []
