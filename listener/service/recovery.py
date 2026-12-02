"""Partida que recupera e trava por pasta de banco do serviço local (F6.5: A, A2, A3; D-141).

Ordem no `run_service`:
1. `claim_service_lock`: pega `platform.claim_instance(service_lock_name(resolved_dir))` ANTES de abrir o `Store`
   e de escrever o handshake (se outro serviço já usa a pasta, sai com `EXIT_ALREADY_RUNNING`).
2. `recover_startup`: roda DEPOIS de `attach_file` e ANTES de `bg_thread.start()` e `serve_forever()`.
   Se o app antigo (PySide6) está vivo na mesma pasta que ele usaria, pula sem alterar o banco nem a lease.
"""
from __future__ import annotations

import hashlib
import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from ..config import bootstrap
from ..log import get_logger
from . import queue_ops

if TYPE_CHECKING:
    from ..platform.base import Platform
    from .runtime import ServiceRuntime

log = get_logger("service.recovery")

# Convenção `sysexits.h` (como `EXIT_STALLED = 70` em `worker.py`, D-058): 75 = EX_TEMPFAIL (pasta ocupada por outro serviço).
EXIT_ALREADY_RUNNING = 75

SERVICE_LOCK_PREFIX = "listener-meet-svc-"
SERVICE_LOCK_HEX = 16
# Mesma fórmula de `listener/ui/instance.py:channel_name`, repetida aqui para nunca importar `listener.ui` no serviço.
LEGACY_LOCK_PREFIX = "listener-meet-"
LEGACY_LOCK_HEX = 12


@dataclass(frozen=True, slots=True)
class RecoveryReport:
    """Resumo da recuperação na partida do serviço (F6.5, B4)."""

    interrupted: int
    enqueued: int
    missing_audio: int
    skipped_reason: str | None
    duration_ms: float


def canonical_db_dir(db_dir: Path) -> str:
    """Caminho real da pasta normalizado com `casefold`: unifica 8.3, maiúsculas e `a/../a` sem criar a pasta."""
    return os.path.realpath(os.fspath(db_dir)).casefold()


def service_lock_name(db_dir: Path) -> str:
    """Nome da trava por pasta de banco: `listener-meet-svc-` + 16 hex do sha256 do caminho real (sem PII no nome)."""
    digest = hashlib.sha256(canonical_db_dir(db_dir).encode("utf-8")).hexdigest()
    return f"{SERVICE_LOCK_PREFIX}{digest[:SERVICE_LOCK_HEX]}"


def legacy_lock_name(config_dir: Path) -> str:
    """Nome da trava do app antigo (`listener/ui/instance.py:channel_name`), sem importar `listener.ui`."""
    digest = hashlib.sha256(str(config_dir).casefold().encode("utf-8")).hexdigest()
    return f"{LEGACY_LOCK_PREFIX}{digest[:LEGACY_LOCK_HEX]}"


def default_legacy_db_dir(plat: Platform) -> Path:
    """Pasta do banco que o app antigo (`ui/app.py:168`, `wizard.py:97`) e `--service` sem `--db` resolvem."""
    return bootstrap.read_db_dir(plat.config_dir()) or plat.data_dir_suggestion()


def same_dir_as_legacy(db_dir: Path, plat: Platform) -> bool:
    """True quando `db_dir` resolve para a mesma pasta que o app antigo usaria."""
    return canonical_db_dir(db_dir) == canonical_db_dir(default_legacy_db_dir(plat))


def claim_service_lock(plat: Platform, db_dir: Path) -> bool:
    """Pega a trava de serviço único para `db_dir` sem tocar o sistema de arquivos antes de confirmar a exclusividade."""
    if plat.claim_instance(service_lock_name(db_dir)):
        return True
    log.warning("serviço: outro serviço já está ativo nesta pasta de banco; saindo (código %d)", EXIT_ALREADY_RUNNING)
    return False


def recovery_toast_text(interrupted: int, enqueued: int) -> str:
    """Texto do aviso U-217 (F6.5, B6), com plural certo e trecho da fila só quando algo foi enfileirado."""
    suffix = " e está na fila." if enqueued > 0 else "."
    if interrupted == 1:
        return f"1 gravação interrompida foi recuperada{suffix}"
    suffix_pl = " e estão na fila." if enqueued > 0 else "."
    return f"{interrupted} gravações interrompidas foram recuperadas{suffix_pl}"


def _run_step[T](name: str, fn: Callable[[], T], default: T, errors: list[str]) -> T:
    """Executa um passo da recuperação isoladamente; falha vai ao log sem derrubar os demais."""
    try:
        return fn()
    except Exception:
        errors.append(name)
        log.exception("serviço: falha no passo %s da recuperação na partida; seguindo subida", name)
        return default


def recover_startup(rt: ServiceRuntime, db_dir: Path | None = None) -> RecoveryReport:
    """Recupera gravações interrompidas na subida antes dos pedidos HTTP e dos atalhos globais (F6.5, B3/B4/B6).
    Cada passo é isolado: uma falha tardia não derruba o aviso U-217 nem zera o relatório (D-142)."""
    t0 = time.perf_counter()
    target = db_dir or rt.store.base_dir
    try:
        legacy = same_dir_as_legacy(target, rt.platform) and rt.platform.instance_exists(legacy_lock_name(rt.platform.config_dir()))
    except Exception:
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        log.exception("serviço: falha ao consultar app antigo na partida (%.1f ms); recuperação pulada", elapsed_ms)
        return RecoveryReport(0, 0, 0, "error", elapsed_ms)
    if legacy:
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        log.info("serviço: app antigo ativo na mesma pasta; recuperação na partida pulada (%.1f ms)", elapsed_ms)
        return RecoveryReport(0, 0, 0, "legacy_app_running", elapsed_ms)

    errors: list[str] = []
    interrupted = _run_step("mark_interrupted", rt.store.mark_interrupted, 0, errors)
    _run_step("clear_lease", lambda: queue_ops.clear_lease(rt), None, errors)
    enqueued = _run_step("enqueue_leftovers", lambda: queue_ops.enqueue_leftovers(rt), 0, errors)
    missing_audio = _run_step("missing_audio_files", lambda: len(rt.store.missing_audio_files()), 0, errors)
    if missing_audio:
        log.error("serviço: %d arquivo(s) de áudio citado(s) por reuniões ausente(s) da pasta", missing_audio)
    if interrupted > 0:
        _run_step(
            "publish_toast",
            lambda: rt.bus.publish_when_subscribed("toast", {"kind": "info", "text": recovery_toast_text(interrupted, enqueued)}),
            None,
            errors,
        )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    log.info(
        "serviço: recuperação na partida concluída em %.1f ms (%d interrompida(s), %d na fila, %d arquivo(s) ausente(s))",
        elapsed_ms, interrupted, enqueued, missing_audio,
    )
    return RecoveryReport(interrupted, enqueued, missing_audio, "error" if errors else None, elapsed_ms)
