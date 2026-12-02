"""Coordenação do encerramento gracioso e respostas HTTP explícitas do serviço (F6.3, 0A.4/1D.1)."""
from __future__ import annotations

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
    from .runtime import ServiceRuntime
    from .server import ServiceServer

log = get_logger("service.lifecycle")

_SAVING_WAIT_S = 25.0
_SAVING_WARN_S = 10.0


@dataclass(frozen=True, slots=True)
class JsonReply:
    """Resposta JSON com código HTTP explícito (F6.3, 0A.4)."""

    status: int
    payload: Any


class ShutdownCoordinator:
    """Executa a parada graciosa fora da thread HTTP, salvando eventual gravação ativa (F6.3, 0A.4)."""

    def __init__(self, runtime: ServiceRuntime, server: ServiceServer) -> None:
        self._runtime = runtime
        self._server = server
        self._lock = threading.Lock()
        self._started = False

    def request_shutdown(self) -> JsonReply:
        """Agenda a parada graciosa uma única vez e responde 202 imediatamente."""
        with self._lock:
            if not self._started:
                self._started = True
                threading.Thread(target=self._run, name="service-shutdown", daemon=True).start()
        return JsonReply(HTTPStatus.ACCEPTED, {"ok": True, "stopping": True})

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
            with suppress(Exception):
                self._server.shutdown()
        finally:
            # F6.3 (0A.1): fecha a conexão SQLite aberta pela thread de encerramento
            with suppress(Exception):
                self._runtime.store.close_thread()


_REGISTRY_LOCK = threading.Lock()
_REGISTRY: WeakKeyDictionary[ServiceRuntime, ShutdownCoordinator] = WeakKeyDictionary()


def attach(runtime: ServiceRuntime, server: ServiceServer) -> ShutdownCoordinator:
    """Associa um coordenador de parada ao runtime do serviço (F6.3, 0A.4)."""
    coord = ShutdownCoordinator(runtime, server)
    with _REGISTRY_LOCK:
        _REGISTRY[runtime] = coord
    return coord


def request_shutdown(runtime: ServiceRuntime) -> JsonReply:
    """Dispara a parada graciosa do servidor associado ao runtime."""
    with _REGISTRY_LOCK:
        coord = _REGISTRY.get(runtime)
    if coord is None:
        raise RuntimeError("servidor não associado ao encerramento")
    return coord.request_shutdown()
