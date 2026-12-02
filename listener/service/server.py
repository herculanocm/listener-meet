"""Servidor HTTP JSON + SSE em `127.0.0.1` (F6, D-126): token efêmero por sessão, bloqueio de Origin externo,
entrega opcional do bundle estático `ui/dist/` e CLI `--service`."""
from __future__ import annotations

import argparse
import contextlib
import hmac
import json
import mimetypes
import os
import re
import secrets
import select
import signal
import socket
import sys
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, cast
from urllib.parse import parse_qs, quote, urlsplit

from ..config import bootstrap
from ..log import attach_file, detach_file, get_logger, log_versions, setup
from ..platform import get_platform
from ..platform.base import AudioDevice, Monitor, Platform, PlayingApp
from ..platform.common import paths
from ..store import Store
from . import device_queue, lifecycle, recovery
from .media_stream import RangeNotSatisfiableError, StreamBody, parse_byte_range
from .router import dispatch_api
from .runtime import ServiceRuntime


class _HeadlessPlatform:
    """Fallback somente para sistemas sem adaptador de captura (Linux/macOS antes da F7): permite abrir o Workspace e a API."""

    def config_dir(self) -> Path:
        return paths.config_dir()
    def data_dir_suggestion(self) -> Path:
        return paths.data_dir_suggestion()
    def list_input_devices(self) -> list[AudioDevice]:
        return []
    def default_input_device(self) -> AudioDevice | None:
        return None
    def audio_endpoints(self) -> Any:
        return None
    def default_output_id(self) -> str | None:
        return None
    def list_playing_apps(self) -> list[PlayingApp]:
        return []
    def monitors(self) -> tuple[Monitor, ...]:
        return ()
    def watched_apps(self) -> tuple[Any, ...]:
        return ()
    def audio_activity(self, _titles_for: frozenset[str] = frozenset(), _degraded: bool = False) -> Any:
        return None
    def close_audio_activity(self) -> None:
        return None
    def mic_watch(self) -> Any:
        return None
    def memory_rss(self) -> int | None:
        return None
    def claim_instance(self, _name: str) -> bool:
        return True
    def instance_exists(self, _name: str) -> bool:
        return False


def _resolve_platform() -> Platform:
    try:
        return get_platform()
    except NotImplementedError:
        log.info("serviço: plataforma nativa indisponível; rodando em modo workspace sem captura local")
        return cast(Platform, _HeadlessPlatform())

log = get_logger("service.server")

LOCAL_ORIGIN_RE = re.compile(r"^(https?://(127\.0\.0\.1|localhost)(:\d+)?|tauri://localhost|https?://tauri\.localhost)$")
MAX_BODY_BYTES = 2 * 1024 * 1024


def allowed_origin(origin: str | None) -> bool:
    return not origin or bool(LOCAL_ORIGIN_RE.match(origin.strip()))


class ServiceServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, runtime: ServiceRuntime, *, host: str = "127.0.0.1", port: int = 0,
                 token: str | None = None, ui_dir: Path | None = None) -> None:
        self.runtime = runtime
        self.token = token or secrets.token_urlsafe(32)
        self.ui_dir = ui_dir.resolve() if ui_dir and ui_dir.exists() else None
        self.lifecycle = lifecycle.attach(runtime, self)
        super().__init__((host, int(port)), _RequestHandler)

    @property
    def base_url(self) -> str:
        host, port = self.server_address[0], self.server_address[1]
        host_str = host.decode("ascii") if isinstance(host, bytes) else str(host)
        return f"http://{host_str}:{port}"


class _RequestHandler(BaseHTTPRequestHandler):
    server: ServiceServer
    protocol_version = "HTTP/1.1"
    # F6.3 (0A.2): desliga Nagle (TCP_NODELAY) para respostas JSON curtas em keep-alive
    disable_nagle_algorithm = True

    def finish(self) -> None:
        try:
            super().finish()
        finally:
            # F6.3 (0A.1): fecha a conexão SQLite da thread HTTP ao encerrar a conexão TCP
            with contextlib.suppress(Exception):
                self.server.runtime.store.close_thread()

    def log_message(self, _format: str, *_args: object) -> None:
        return

    def do_OPTIONS(self) -> None:
        origin = self.headers.get("Origin")
        if not allowed_origin(origin):
            self._send_json(HTTPStatus.FORBIDDEN, {"error": "origem não permitida"})
            return
        self.send_response(HTTPStatus.NO_CONTENT)
        self._cors_headers(origin, preflight=True)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:
        self._handle("GET")

    def do_POST(self) -> None:
        self._handle("POST")

    def do_PATCH(self) -> None:
        self._handle("PATCH")

    def do_PUT(self) -> None:
        self._handle("PUT")

    def do_DELETE(self) -> None:
        self._handle("DELETE")

    def _cors_headers(self, origin: str | None, *, preflight: bool = False) -> None:
        if origin and allowed_origin(origin):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, PATCH, PUT, DELETE, OPTIONS")
            if preflight:
                # F6.3 (0A.5): evita preflight OPTIONS repetido por 2 horas no WebView2
                self.send_header("Access-Control-Max-Age", "7200")

    def _authorized(self, query: dict[str, str]) -> bool:
        auth = self.headers.get("Authorization", "")
        candidate = auth[7:].strip() if auth.startswith("Bearer ") else query.get("token", "")
        return bool(candidate) and hmac.compare_digest(candidate, self.server.token)

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or "0")
        if length <= 0:
            return {}
        if length > MAX_BODY_BYTES:
            raise ValueError("corpo da requisição acima do limite")
        data = json.loads(self.rfile.read(length).decode("utf-8"))
        if not isinstance(data, dict):
            raise TypeError("esperava um objeto JSON")
        return data

    def _send_json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(status)
        self._cors_headers(self.headers.get("Origin"))
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_bytes(self, content_type: str, data: bytes, filename: str | None = None) -> None:
        self.send_response(HTTPStatus.OK)
        self._cors_headers(self.headers.get("Origin"))
        self.send_header("Content-Type", content_type)
        if filename:
            ascii_name = filename.encode("ascii", "ignore").decode("ascii").replace('"', "_") or "export"
            self.send_header("Content-Disposition", f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename)}")
        # Miniaturas e prévias são capturas de tela: nada no cache em disco do WebView2, fora do SQLite (CP9, 0.22.1)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _send_stream(self, body: StreamBody) -> None:
        """Entrega resposta em fluxo com `Range`, `If-Range`, 206/416 e parada limpa em aborto (F6.3, 0A.6)."""
        if_range = self.headers.get("If-Range")
        range_hdr = None if (if_range is not None and if_range.strip() != body.etag) else self.headers.get("Range")
        try:
            byte_range = parse_byte_range(range_hdr, body.total)
        except RangeNotSatisfiableError:
            self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
            self._cors_headers(self.headers.get("Origin"))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Range", f"bytes */{body.total}")
            self.send_header("ETag", body.etag)
            self.send_header("Cache-Control", "private, no-cache")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if byte_range is None:
            status, start, end, length = HTTPStatus.OK, 0, max(0, body.total - 1), body.total
        else:
            start, end = byte_range
            status, length = HTTPStatus.PARTIAL_CONTENT, end - start + 1
        self.send_response(status)
        self._cors_headers(self.headers.get("Origin"))
        self.send_header("Content-Type", body.content_type)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("ETag", body.etag)
        self.send_header("Cache-Control", "private, no-cache")
        if status == HTTPStatus.PARTIAL_CONTENT:
            self.send_header("Content-Range", f"bytes {start}-{end}/{body.total}")
        self.send_header("Content-Length", str(length))
        self.end_headers()
        if length <= 0:
            return
        try:
            for chunk in body.iter_range(start, end):
                if chunk:
                    self.wfile.write(chunk)
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            self.close_connection = True
        except device_queue.DeviceQueueTimeoutError as e:
            self._send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": str(e)})
        except Exception as e:
            log.warning("serviço: erro no fluxo de mídia (%s)", type(e).__name__)
            self.close_connection = True

    def _sse_peer_alive(self) -> bool:
        try:
            readable, _, _ = select.select([self.connection], [], [], 0.0)
            if not readable:
                return True
            return self.connection.recv(1, socket.MSG_PEEK) != b""
        except (BlockingIOError, InterruptedError):
            return True
        except OSError:
            return False

    def _serve_sse(self) -> None:
        self.send_response(HTTPStatus.OK)
        self._cors_headers(self.headers.get("Origin"))
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        q = self.server.runtime.bus.subscribe()
        try:
            self.wfile.write(b"event: ready\ndata: {\"ok\": true}\n\n")
            self.wfile.flush()
            for chunk in self.server.runtime.bus.stream(q, is_alive=self._sse_peer_alive):
                self.wfile.write(chunk)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            self.server.runtime.bus.unsubscribe(q)

    def _serve_static(self, path: str) -> None:
        ui_dir = self.server.ui_dir
        if ui_dir is None:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "interface estática não encontrada"})
            return
        rel = path.lstrip("/") or "index.html"
        target = (ui_dir / rel).resolve()
        if not str(target).startswith(str(ui_dir)) or not target.is_file():
            target = ui_dir / "index.html"
        if not target.is_file():
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "index.html ausente"})
            return
        mime, _ = mimetypes.guess_type(str(target))
        self._send_bytes(mime or "application/octet-stream", target.read_bytes())

    def _handle(self, method: str) -> None:
        origin = self.headers.get("Origin")
        if not allowed_origin(origin):
            self._send_json(HTTPStatus.FORBIDDEN, {"error": "origem não permitida"})
            return
        parsed = urlsplit(self.path)
        path = parsed.path
        query = {k: v[0] for k, v in parse_qs(parsed.query).items() if v}
        if not path.startswith("/api/"):
            if method == "GET":
                self._serve_static(path)
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "rota não encontrada"})
            return
        if not self._authorized(query):
            self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "token inválido ou ausente"})
            return
        if method == "GET" and path == "/api/events":
            self._serve_sse()
            return
        try:
            body = self._read_json() if method in ("POST", "PATCH", "PUT") else {}
            result = dispatch_api(self.server.runtime, method, path, query, body)
        except KeyError as e:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": str(e.args[0] if e.args else e)})
        except (ValueError, TypeError) as e:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(e)})
        except device_queue.DeviceQueueTimeoutError as e:
            self._send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": str(e)})
        except Exception as e:
            log.exception("serviço: falha em %s %s", method, path)
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"{type(e).__name__}: {e}"})
        else:
            if isinstance(result, StreamBody):
                self._send_stream(result)
            elif isinstance(result, lifecycle.JsonReply):
                self._send_json(result.status, result.payload)
            elif isinstance(result, tuple) and len(result) == 3 and isinstance(result[0], str) and isinstance(result[1], bytes):
                self._send_bytes(result[0], result[1], str(result[2]) if result[2] else None)
            elif isinstance(result, tuple) and len(result) == 2 and isinstance(result[0], str) and isinstance(result[1], bytes):
                self._send_bytes(result[0], result[1])
            else:
                self._send_json(HTTPStatus.OK, result)


def _start_background_worker(rt: ServiceRuntime, bg_lock: threading.Lock, stop_bg: threading.Event) -> None:
    """Inicia hotkeys, sensor de chamadas e vigia da fila fora da thread principal (F6.3, 0A.3)."""
    try:
        with bg_lock:
            if not stop_bg.is_set():
                rt.start_background()
    except Exception:
        log.exception("serviço: falha ao iniciar tarefas de fundo")
    finally:
        # F6.3 (0A.1): fecha eventual conexão SQLite aberta na thread de inicialização
        with contextlib.suppress(Exception):
            rt.store.close_thread()


def run_service(db_dir: Path | None = None, *, port: int = 0, token: str | None = None,
                ui_dir: Path | None = None, open_browser: bool = False) -> int:
    setup("INFO")
    plat = _resolve_platform()
    resolved_dir = db_dir or bootstrap.read_db_dir(plat.config_dir()) or plat.data_dir_suggestion()
    if not recovery.claim_service_lock(plat, resolved_dir):
        return recovery.EXIT_ALREADY_RUNNING
    store = Store(resolved_dir)
    rt = ServiceRuntime(store, plat)
    if (dev_q := getattr(rt, "device_queue", None)) is not None:
        dev_q.bind_current_thread()
    server = ServiceServer(rt, port=port, token=token, ui_dir=ui_dir or (Path(__file__).resolve().parents[2] / "ui" / "dist"))
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(ValueError):
            signal.signal(sig, lambda _s, _f: server.lifecycle.request_shutdown())
    handshake = {"url": server.base_url, "token": server.token, "pid": os.getpid()}
    sys.stdout.write(json.dumps(handshake, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    if open_browser:
        webbrowser.open(f"{server.base_url}/#token={server.token}")
    try:
        attach_file(store.get_setting("log.path") or str(store.default_log_path()),
                    store.get_setting("log.level") or "INFO")
    except Exception as e:
        log.warning("serviço: log em arquivo indisponível (%s)", type(e).__name__)
    # F6.5 (A): recuperação síncrona depois do log e antes de atalhos/fila e de aceitar o 1º pedido HTTP
    recovery.recover_startup(rt, resolved_dir)
    threading.Thread(target=log_versions, args=({"papel": "service"},), name="service-log-ver", daemon=True).start()
    # F6.3 (0A.3): serve_forever entra no ar antes de start_background bloquear em hotkeys/calls/queue
    bg_lock, stop_bg = threading.Lock(), threading.Event()
    bg_thread = threading.Thread(target=_start_background_worker, args=(rt, bg_lock, stop_bg), name="service-bg-start", daemon=True)
    bg_thread.start()
    try:
        device_queue.serve_with_device_loop(server, dev_q)
    finally:
        stop_bg.set()
        server.server_close()
        bg_thread.join(timeout=5.0)
        with bg_lock:
            rt.shutdown()
        detach_file()
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="listener --service", description="Serviço local HTTP/SSE do listener-meet (F6)")
    ap.add_argument("--db", help="Pasta do banco SQLite")
    ap.add_argument("--port", type=int, default=0, help="Porta em 127.0.0.1 (0 = efêmera)")
    ap.add_argument("--token", help="Token Bearer fixo (padrão: aleatório por sessão)")
    ap.add_argument("--ui-dir", help="Pasta do build estático da interface")
    ap.add_argument("--open-browser", action="store_true", help="Abre a interface no navegador padrão")
    args = ap.parse_args(argv)
    return run_service(Path(args.db) if args.db else None, port=args.port, token=args.token,
                       ui_dir=Path(args.ui_dir) if args.ui_dir else None, open_browser=args.open_browser)
