"""F6.22. Uma operação por serviço, com estado recuperável após reconexão do Workspace."""
from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from ..model import AppState
from ..store.backup_check import BackupError
from ..store.maintenance import backup_db

if TYPE_CHECKING:
    from .runtime import ServiceRuntime


class BackupController:
    def __init__(self, rt: ServiceRuntime) -> None:
        self.rt = rt
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None
        self._state: dict[str, Any] = {"service_id": uuid4().hex, "id": "", "seq": 0, "status": "idle",
                                       "files": [], "percent": 0}
        self._closed = False

    def snapshot(self) -> dict[str, Any]:
        with self.rt._lock:
            return self._state.copy()

    @property
    def busy(self) -> bool:
        return self._state["status"] in ("running", "cancelling")

    def _update(self, **fields: Any) -> None:
        with self.rt._lock:
            self._state = {**self._state, **fields, "seq": self._state["seq"] + 1}
            self.rt.bus.publish("storage.backup", self._state.copy())

    def start(self, target: Any) -> dict[str, Any]:
        if not isinstance(target, str) or not Path(target.strip()).is_absolute():
            raise ValueError("Informe o caminho completo de uma pasta nova ou vazia.")
        with self.rt._lock:
            if self._closed or self.busy:
                raise ValueError("Já existe um backup em andamento ou o serviço está encerrando.")
            if self.rt.state != AppState.IDLE:
                raise ValueError("Encerre a gravação antes de fazer o backup.")
            self._cancel.clear()
            self._update(id=uuid4().hex, status="running", files=[], percent=0, current="", error="", total_bytes=0, meetings_count=0)
            worker = threading.Thread(target=self._run, args=(Path(target.strip()),), name="backup")
            try:
                worker.start()
            except RuntimeError:
                self._update(status="failed", error="Não foi possível iniciar a cópia.")
                raise
            self._thread = worker
            return self.snapshot()

    def cancel(self, operation: str) -> dict[str, Any]:
        with self.rt._lock:
            if self._state["id"] != operation:
                raise ValueError("O backup mudou. Confira o andamento atual.")
            if self.busy:
                self._cancel.set()
                self._update(status="cancelling")
            return self.snapshot()

    def shutdown(self) -> None:
        with self.rt._lock:
            self._closed = True
            self.cancel(self._state["id"])
        if self._thread:
            self._thread.join()

    def _progress(self, done: int, total: int, name: str) -> None:
        percent = min(99, done * 100 // total)
        state = self.snapshot()
        files = {f["name"]: f for f in state["files"]}
        stage = "verified" if done > total // 2 else "copied" if done % 100 == 0 and done > 0 else "copying"
        if state["percent"] == percent and files.get(name, {}).get("stage") == stage:
            return
        files[name] = {"name": name, "stage": stage}
        self._update(percent=percent, current=name, files=list(files.values()))

    def _run(self, dst: Path) -> None:
        try:
            result = backup_db(self.rt.store, dst, on_progress=self._progress, cancelled=self._cancel.is_set)
            if result.cancelled:
                self._update(status="cancelled")
            else:
                self._update(status="done", percent=100, total_bytes=result.total_bytes, meetings_count=result.meetings_count)
        except BackupError as exc:
            self._update(status="failed", error=str(exc))
        except sqlite3.OperationalError:
            self._update(status="failed", error="O banco está ocupado ou indisponível. Confira o espaço e tente novamente.")
        except Exception:
            # Erros dos codecs e do sistema podem conter caminhos particulares.
            self._update(status="failed", error="Falha ao copiar ou verificar os arquivos. Confira a pasta e a integridade da base.")
        finally:
            self.rt.store.close_thread()
