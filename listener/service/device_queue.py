"""Fila dedicada dos aparelhos de áudio no serviço local (F6.6, Etapa 2 / B, D-148, D-149).

Em produção (`run_service`), a thread principal do processo roda `DeviceQueue.run_forever()` do começo ao fim, acordando
pelo menos a cada 200 ms para sinais e parada, enquanto o `ThreadingHTTPServer` atende na thread `service-http`. Nos
testes sem `run_service`, a mesma fila corre numa thread dedicada (`service-devices`). Pedidos vencidos recebem 503 e
são descartados sem nunca executar depois; pausa, mudo, marcador e o salvamento da parada (`SAVING`/`Recorder.stop()`)
nunca passam por aqui (apenas o desligamento de `keep_awake(False)` é agendado via `post()` na mesma thread que o ligou).
"""
from __future__ import annotations

import queue
import threading
from collections.abc import Callable
from contextlib import suppress
from typing import TYPE_CHECKING, Any, cast

from ..log import get_logger

if TYPE_CHECKING:
    from .server import ServiceServer

log = get_logger("service.device_queue")

READ_TIMEOUT_S = 3.0
ACTION_TIMEOUT_S = 10.0
WAKE_INTERVAL_S = 0.2


class DeviceQueueTimeoutError(TimeoutError):
    """Prazo da fila dos aparelhos estourado (traduzido para HTTP 503 em `server.py`)."""


class _QueueTask[T]:
    __slots__ = ("cancelled", "done", "error", "fn", "lock", "log_errors", "result", "started")

    def __init__(self, fn: Callable[[], T], *, log_errors: bool = False) -> None:
        self.fn = fn
        self.done = threading.Event()
        self.lock = threading.Lock()
        self.log_errors = log_errors
        self.started = False
        self.cancelled = False
        self.result: T | None = None
        self.error: BaseException | None = None

    def cancel(self) -> bool:
        """Marca como descartado se ainda não começou; devolve True se impediu a execução."""
        with self.lock:
            if self.started:
                return False
            self.cancelled = True
            return True

    def fail(self, err: BaseException) -> None:
        with self.lock:
            if self.started or self.cancelled:
                return
            self.cancelled = True
            self.error = err
        self.done.set()

    def run(self) -> None:
        with self.lock:
            if self.cancelled:
                return
            self.started = True
        try:
            self.result = self.fn()
        except BaseException as exc:
            self.error = exc
            if self.log_errors and isinstance(exc, Exception):
                log.warning("fila de aparelhos: tarefa agendada falhou (%s)", type(exc).__name__)
        finally:
            self.done.set()


class DeviceQueue:
    """Executa chamadas de aparelhos sempre na mesma thread (principal no serviço; dedicada nos testes)."""

    def __init__(self, *, on_thread_exit: Callable[[], None] | None = None) -> None:
        self._q: queue.SimpleQueue[_QueueTask[Any] | None] = queue.SimpleQueue()
        self._stop_ev = threading.Event()
        self._ready_ev = threading.Event()
        self._lock = threading.Lock()
        self._owner_tid: int | None = None
        self._bound = False
        self._thread: threading.Thread | None = None
        self._on_thread_exit = on_thread_exit

    @property
    def thread_ident(self) -> int | None:
        with self._lock:
            return self._owner_tid

    def bind_current_thread(self) -> None:
        """Amarra a fila à thread atual (thread principal do `run_service`) antes de aceitar pedidos HTTP."""
        with self._lock:
            self._owner_tid = threading.get_ident()
            self._bound = True
            self._stop_ev.clear()

    def start_background(self) -> int:
        """Inicia uma thread dedicada rodando o mesmo `run_forever()` (usado nos testes sem `run_service`)."""
        with self._lock:
            if self._stop_ev.is_set():
                raise DeviceQueueTimeoutError("fila de aparelhos encerrada")
            if self._bound and self._owner_tid is not None:
                return self._owner_tid
            if self._thread is None:
                self._ready_ev.clear()
                t = threading.Thread(target=self.run_forever, name="service-devices", daemon=True)
                self._thread = t
                t.start()
        self._ready_ev.wait(timeout=5.0)
        with self._lock:
            if self._stop_ev.is_set():
                raise DeviceQueueTimeoutError("fila de aparelhos encerrada")
            if self._owner_tid is None:
                raise RuntimeError("thread dedicada de aparelhos não iniciou")
            return self._owner_tid

    def _enqueue[T](self, fn: Callable[[], T], *, label: str) -> _QueueTask[T] | None:
        """Enfileira `fn` atomicamente sob trava; devolve None se já estamos na thread dona."""
        cur_tid = threading.get_ident()
        with self._lock:
            if self._owner_tid is not None and cur_tid == self._owner_tid:
                return None
            if self._stop_ev.is_set():
                raise DeviceQueueTimeoutError(f"serviço em encerramento ({label})")
            need_bg = not self._bound and self._owner_tid is None
        if need_bg:
            self.start_background()
        with self._lock:
            if self._owner_tid is not None and cur_tid == self._owner_tid:
                return None
            if self._stop_ev.is_set():
                raise DeviceQueueTimeoutError(f"serviço em encerramento ({label})")
            task: _QueueTask[T] = _QueueTask(fn)
            self._q.put(task)
            return task

    def call[T](self, fn: Callable[[], T], *, timeout_s: float = READ_TIMEOUT_S, label: str = "aparelhos") -> T:
        """Executa `fn` na thread dona dos aparelhos dentro de `timeout_s`, descartando o pedido se expirar na fila."""
        task = self._enqueue(fn, label=label)
        if task is None:
            return fn()
        if not task.done.wait(timeout=max(0.01, float(timeout_s))):
            task.cancel()
            raise DeviceQueueTimeoutError(f"aparelhos ocupados: prazo de {timeout_s:g} s esgotado ({label})")
        if task.error is not None:
            raise task.error
        return cast(T, task.result)

    def post(self, fn: Callable[[], Any], *, wait_s: float = 0.0) -> bool:
        """Agenda `fn` na thread dos aparelhos sem cancelar no prazo; com `wait_s > 0` (ou na thread dona), retorna True
        só se concluiu sem erro; com `wait_s <= 0` fora da thread dona, retorna True ao enfileirar."""
        cur_tid = threading.get_ident()
        task: _QueueTask[Any] | None = None
        with self._lock:
            if self._owner_tid is not None and cur_tid == self._owner_tid:
                pass
            elif self._stop_ev.is_set() or (not self._bound and self._thread is None):
                return False
            else:
                task = _QueueTask(fn, log_errors=True)
                self._q.put(task)
        if task is None:
            try:
                fn()
            except Exception as exc:
                log.warning("fila de aparelhos: tarefa agendada falhou (%s)", type(exc).__name__)
                return False
            return True
        return bool(task.done.wait(timeout=wait_s) and task.error is None) if wait_s > 0 else True

    def _drain_pending(self) -> None:
        err = DeviceQueueTimeoutError("fila de aparelhos encerrada")
        while True:
            try:
                item = self._q.get_nowait()
            except queue.Empty:
                return
            if item is not None:
                item.fail(err)

    def run_forever(self) -> None:
        """Laço único da thread dos aparelhos; acorda pelo menos a cada 200 ms para sinais e parada."""
        with self._lock:
            self._owner_tid = threading.get_ident()
        self._ready_ev.set()
        try:
            while not self._stop_ev.is_set():
                try:
                    task = self._q.get(timeout=WAKE_INTERVAL_S)
                except queue.Empty:
                    continue
                if task is None:
                    break
                task.run()
        finally:
            with self._lock:
                self._stop_ev.set()
                self._ready_ev.set()
            self._drain_pending()
            if self._on_thread_exit is not None:
                with suppress(Exception):
                    self._on_thread_exit()

    def stop(self, *, join_timeout_s: float = 5.0) -> None:
        """Encerra o laço e aguarda a thread dedicada (quando não estamos na própria thread dona)."""
        with self._lock:
            self._stop_ev.set()
            t = self._thread
            self._thread = None
        self._drain_pending()
        self._q.put(None)
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=join_timeout_s)


def serve_with_device_loop(server: ServiceServer, device_q: DeviceQueue | None, *, poll_interval: float = 0.25) -> None:
    """Roda o `ServiceServer` em thread própria e mantém a thread principal no `DeviceQueue.run_forever()`."""
    if device_q is None:
        server.serve_forever(poll_interval=poll_interval)
        return

    def _serve_http() -> None:
        try:
            server.serve_forever(poll_interval=poll_interval)
        finally:
            device_q.stop(join_timeout_s=0.0)

    http_thread = threading.Thread(target=_serve_http, name="service-http", daemon=True)
    http_thread.start()
    try:
        device_q.run_forever()
    except KeyboardInterrupt:
        with suppress(Exception):
            server.lifecycle.request_shutdown()
        http_thread.join(timeout=35.0)
    finally:
        if http_thread.is_alive():
            with suppress(Exception):
                server.shutdown()
            http_thread.join(timeout=5.0)
