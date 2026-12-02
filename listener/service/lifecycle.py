"""Coordenação do encerramento gracioso, vigia do processo pai e respostas HTTP explícitas (F6.3, F6.5 D/E)."""
from __future__ import annotations

import os
import socketserver
import threading
import time
from contextlib import suppress
from dataclasses import dataclass
from http import HTTPStatus
from typing import TYPE_CHECKING, Any
from weakref import WeakKeyDictionary

from ..log import get_logger
from ..model import AppState

if TYPE_CHECKING:
    from ..platform.base import ProcessExitWaiter
    from .runtime import ServiceRuntime
    from .server import ServiceServer

log = get_logger("service.lifecycle")

_SAVING_WAIT_S = 25.0
_SAVING_WARN_S = 10.0
_SERVER_INIT_WAIT_S = 5.0
PARENT_PID_ENV = "LISTENER_PARENT_PID"


def _parse_parent_pid(raw: str | None) -> int | None:
    if not raw:
        return None
    text = raw.strip()
    if not text.isdigit():
        return None
    pid = int(text)
    return pid if pid > 0 and pid != os.getpid() else None


@dataclass(frozen=True, slots=True)
class JsonReply:
    """Resposta JSON com código HTTP explícito (F6.3, 0A.4)."""

    status: int
    payload: Any


class ShutdownCoordinator:
    """Executa a parada graciosa fora da thread HTTP, salvando eventual gravação ativa (F6.3, F6.5 D/E)."""

    def __init__(self, runtime: ServiceRuntime, server: ServiceServer) -> None:
        self._runtime = runtime
        self._server = server
        self._lock = threading.Lock()
        self._started = False
        self._stop_watch = threading.Event()

    def request_shutdown(self) -> JsonReply:
        """Agenda a parada graciosa uma única vez e responde 202 imediatamente."""
        with self._lock:
            self._stop_watch.set()
            if not self._started:
                self._started = True
                threading.Thread(target=self._run, name="service-shutdown", daemon=True).start()
        return JsonReply(HTTPStatus.ACCEPTED, {"ok": True, "stopping": True})

    def start_parent_watch(self) -> bool:
        """F6.5 (E): abre o processo de `LISTENER_PARENT_PID` na partida e dispara a parada graciosa se ele encerrar."""
        pid = _parse_parent_pid(os.environ.get(PARENT_PID_ENV))
        if pid is None:
            return False
        watch_fn = getattr(self._runtime.platform, "watch_process", None)
        waiter: ProcessExitWaiter | None = watch_fn(pid) if callable(watch_fn) else None
        if waiter is None:
            return False
        threading.Thread(target=self._watch_parent, args=(pid, waiter), name="service-parent-watch", daemon=True).start()
        return True

    def _watch_parent(self, pid: int, waiter: ProcessExitWaiter) -> None:
        try:
            exited = waiter.wait(self._stop_watch)
        except Exception:
            log.debug("serviço: vigia do processo pai falhou")
            return
        finally:
            with suppress(Exception):
                waiter.close()
        if exited is not True or self._stop_watch.is_set():
            return
        with self._lock:
            if self._started:
                return
        log.warning("serviço: processo pai (pid %d) encerrou sem parada pedida; iniciando parada graciosa", pid)
        self.request_shutdown()

    def _wait_server_ready(self) -> None:
        """Aguarda `super().__init__` do `ServiceServer` terminar antes de chamar `server.shutdown()` (`server.py:100-101`)."""
        if not isinstance(self._server, socketserver.BaseServer):
            return
        deadline = time.monotonic() + _SERVER_INIT_WAIT_S
        while not hasattr(self._server, "server_port") and time.monotonic() < deadline:
            time.sleep(0.01)

    def _wait_saving(self) -> None:
        if self._runtime.state != AppState.SAVING:
            return
        t0 = time.monotonic()
        deadline = t0 + _SAVING_WAIT_S
        warned = False
        elapsed = 0.0
        while self._runtime.state == AppState.SAVING:
            now = time.monotonic()
            elapsed = now - t0
            if not warned and elapsed >= _SAVING_WARN_S:
                warned = True
                log.warning("serviço: salvamento na parada já leva %.1f s (prazo %.0f s)", elapsed, _SAVING_WAIT_S)
            if now >= deadline:
                break
            time.sleep(0.05)
        if self._runtime.state == AppState.SAVING:
            log.error("serviço: salvamento na parada passou do prazo (%.1f s); seguindo encerramento", elapsed)

    def _run(self) -> None:
        try:
            self._wait_saving()
            if self._runtime.state != AppState.IDLE:
                t_stop = time.monotonic()
                try:
                    self._runtime.stop_recording()
                except ValueError:
                    pass
                except Exception:
                    log.exception("serviço: falha ao salvar gravação na parada")
                else:
                    elapsed = time.monotonic() - t_stop
                    if elapsed > _SAVING_WARN_S:
                        log.warning("serviço: salvamento na parada levou %.1f s", elapsed)
            with suppress(Exception):
                self._runtime.bus.close()
            self._wait_server_ready()
            with suppress(Exception):
                self._server.shutdown()
        finally:
            # F6.3 (0A.1): fecha a conexão SQLite aberta pela thread de encerramento
            with suppress(Exception):
                self._runtime.store.close_thread()


_REGISTRY_LOCK = threading.Lock()
_REGISTRY: WeakKeyDictionary[ServiceRuntime, ShutdownCoordinator] = WeakKeyDictionary()


def attach(runtime: ServiceRuntime, server: ServiceServer) -> ShutdownCoordinator:
    """Associa um coordenador de parada ao runtime do serviço e liga a vigia do pai se configurada (F6.3, F6.5 E)."""
    coord = ShutdownCoordinator(runtime, server)
    with _REGISTRY_LOCK:
        _REGISTRY[runtime] = coord
    coord.start_parent_watch()
    return coord


def request_shutdown(runtime: ServiceRuntime) -> JsonReply:
    """Dispara a parada graciosa do servidor associado ao runtime."""
    with _REGISTRY_LOCK:
        coord = _REGISTRY.get(runtime)
    if coord is None:
        raise RuntimeError("servidor não associado ao encerramento")
    return coord.request_shutdown()
