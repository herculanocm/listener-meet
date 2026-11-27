"""F6 (D-117): serviço local HTTP JSON + SSE em `127.0.0.1` para a interface moderna (Tauri v2 / Web), sem Qt e sem `torch`."""
from __future__ import annotations

from .events import EventBus
from .runtime import ServiceRuntime
from .server import ServiceServer, run_service

__all__ = ["EventBus", "ServiceRuntime", "ServiceServer", "run_service"]
