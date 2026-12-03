"""Barramento de eventos em tempo real (SSE) para o serviço local (F6, D-126): seguro entre threads, com fila limitada
por cliente e encerramento limpo."""
from __future__ import annotations

import json
import queue
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import suppress
from dataclasses import dataclass
from typing import Any

MAX_QUEUE = 128
HEARTBEAT_S = 15.0
# A janela `toast` nasce depois do evento que a abriu (F6.3, 1D.4 a destrói ao esconder): ela puxa os avisos recentes ao
# montar, e o `id` deduplica contra os que chegarem pelo SSE (0.22.1, D-132)
TOAST_TTL_S = 6.0
TOAST_KEEP = 5
RECORDING_DEVICE_EVENT = "recording.device"
DEVICES_CHANGED_EVENT = "devices.changed"


@dataclass(frozen=True, slots=True)
class EventMessage:
    event: str
    data: dict[str, Any]
    seq: int
    ts: float


class EventBus:
    """Publica eventos de estado (gravação, medidores, legendas, fila, avisos) para todos os clientes SSE conectados."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._clients: set[queue.Queue[EventMessage | None]] = set()
        self._seq = 0
        self._closed = False
        self._toasts: deque[EventMessage] = deque(maxlen=TOAST_KEEP)
        self._pending: list[tuple[str, dict[str, Any]]] = []

    @property
    def subscriber_count(self) -> int:
        """Quantidade de clientes SSE conectados no momento (F6.3, Contrato 12)."""
        with self._lock:
            return len(self._clients)

    def _record_locked(self, event: str, data: dict[str, Any]) -> tuple[EventMessage, list[queue.Queue[EventMessage | None]]]:
        self._seq += 1
        if event == "toast":
            data = {**data, "id": self._seq}
        msg = EventMessage(event=event, data=data, seq=self._seq, ts=time.time())
        if event == "toast":
            self._toasts.append(msg)
        return msg, list(self._clients)

    @staticmethod
    def _deliver(msg: EventMessage, clients: list[queue.Queue[EventMessage | None]]) -> None:
        for q in clients:
            try:
                q.put_nowait(msg)
            except queue.Full:
                with suppress(queue.Empty):
                    q.get_nowait()
                with suppress(queue.Full):
                    q.put_nowait(msg)

    def publish(self, event: str, data: dict[str, Any]) -> int:
        with self._lock:
            if self._closed:
                return self._seq
            msg, clients = self._record_locked(event, data)
        self._deliver(msg, clients)
        return msg.seq

    def publish_when_subscribed(self, event: str, data: dict[str, Any]) -> int | None:
        """Publica já se há assinante SSE; senão guarda até o primeiro `subscribe()` (F6.5, U-217)."""
        with self._lock:
            if self._closed:
                return None
            if not self._clients:
                self._pending.append((event, dict(data)))
                return None
            msg, clients = self._record_locked(event, data)
        self._deliver(msg, clients)
        return msg.seq

    def recent_toasts(self, max_age_s: float = TOAST_TTL_S) -> list[dict[str, Any]]:
        """Avisos `toast` dos últimos `max_age_s` segundos, do mais antigo ao mais novo, cada um com o seu `id`."""
        now = time.time()
        with self._lock:
            return [dict(m.data) for m in self._toasts if now - m.ts <= max_age_s]

    def subscribe(self) -> queue.Queue[EventMessage | None]:
        q: queue.Queue[EventMessage | None] = queue.Queue(maxsize=MAX_QUEUE)
        pending: list[tuple[str, dict[str, Any]]] = []
        with self._lock:
            if self._closed:
                q.put_nowait(None)
            else:
                self._clients.add(q)
                if self._pending:
                    pending = self._pending
                    self._pending = []
        for event, data in pending:
            self.publish(event, data)
        return q

    def unsubscribe(self, q: queue.Queue[EventMessage | None]) -> None:
        with self._lock:
            self._clients.discard(q)

    def stream(
        self,
        q: queue.Queue[EventMessage | None],
        *,
        heartbeat_s: float = HEARTBEAT_S,
        is_alive: Callable[[], bool] | None = None,
    ) -> Iterator[bytes]:
        """Itera linhas SSE (`event:`, `id:`, `data:`) até o cliente sair ou o barramento fechar."""
        step = min(heartbeat_s, 0.4) if is_alive is not None else heartbeat_s
        idle = 0.0
        try:
            while True:
                if is_alive is not None and not is_alive():
                    break
                try:
                    msg = q.get(timeout=step)
                except queue.Empty:
                    idle += step
                    if idle >= heartbeat_s:
                        idle = 0.0
                        yield b": heartbeat\n\n"
                    continue
                idle = 0.0
                if msg is None:
                    break
                payload = json.dumps(msg.data, ensure_ascii=False, default=str)
                yield f"id: {msg.seq}\nevent: {msg.event}\ndata: {payload}\n\n".encode()
        finally:
            self.unsubscribe(q)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._pending.clear()
            clients = list(self._clients)
            self._clients.clear()
        for q in clients:
            while True:
                try:
                    q.put_nowait(None)
                    break
                except queue.Full:
                    try:
                        q.get_nowait()
                    except queue.Empty:
                        break
