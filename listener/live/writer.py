"""F5.28 (D-094): fila dedicada para gravar `captions` fora da thread do Whisper no processo `--live`.

Uma única thread escritora (`live-db`) dorme bloqueada em `SimpleQueue.get()` (0 % de CPU entre legendas), grava cada
legenda na sua conexão thread-local do SQLite, obtém o `id` real e emite a linha `caption` no stdout. No fecho do stdin
(antes de `live_stopped` e `bye`), `drain()` aguarda a fila esvaziar com prazo e fecha a conexão da thread."""
from __future__ import annotations

import queue
import threading
from collections.abc import Callable
from contextlib import suppress
from typing import TYPE_CHECKING, Any

from ..log import get_logger

if TYPE_CHECKING:
    from ..store import Store
    from ..store.captions import CaptionInsert

log = get_logger("live")
CAPTION_DRAIN_S = 3.0

type _Item = tuple["CaptionInsert", Any, dict[str, Any]]


class CaptionWriter:
    """Escritor assíncrono em série de legendas no SQLite + emissão no stdout com o `id` gravado."""

    def __init__(self, store: Store, insert: Callable[[CaptionInsert, Any], int | None],
                 emit: Callable[[dict[str, Any]], None], meeting_id: int) -> None:
        self._store = store
        self._insert = insert
        self._emit = emit
        self._meeting_id = meeting_id
        self._q: queue.SimpleQueue[_Item | None] = queue.SimpleQueue()
        self._thread: threading.Thread | None = None
        self._closed = False

    def put(self, row: CaptionInsert, job: Any, msg: dict[str, Any]) -> None:
        if self._closed:
            return
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="live-db", daemon=True)
            self._thread.start()
        self._q.put((row, job, msg))

    def _run(self) -> None:
        try:
            while True:
                item = self._q.get()
                if item is None:
                    break
                row, job, msg = item
                caption_id = self._insert(row, job)
                self._emit({**msg, "id": caption_id})
        finally:
            with suppress(Exception):
                self._store.close_thread()

    def drain(self, timeout_s: float = CAPTION_DRAIN_S) -> int:
        """Sinaliza o fim da fila e espera até `timeout_s`; devolve quantas legendas ainda ficaram pendentes (0 = tudo salvo)."""
        if self._closed:
            return 0
        self._closed = True
        thread = self._thread
        if thread is None:
            return 0
        self._q.put(None)
        thread.join(timeout=max(0.0, float(timeout_s)))
        if thread.is_alive():
            left = self._q.qsize() + 1
            log.warning("reunião %s: fila de legendas não esvaziou em %.1f s (%d pendente(s))",
                        self._meeting_id, timeout_s, left)
            return left
        return 0
