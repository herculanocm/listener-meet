"""Indicador vivo da fila no rodapé da barra lateral da `MainWindow` (F6, D-120, U-191).

Exibe os quatro estados sem QSS global (D-061), usando apenas tokens (`theme.tone`) e ícones SVG (`icons.set_icon`):
- Ociosa: "Fila: ociosa" (tom neutro)
- Processando: "Processando 1 de N…" ou "Fila: N pendente(s)" (tom accent)
- Pausada: "Fila: pausada (N)" (tom warning)
- Erro: "Fila: N com erro" (tom danger)"""
from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QPushButton, QSizePolicy, QWidget

from ..config.defaults import SPECS
from ..fmt import plural
from ..log import get_logger
from ..model import JobKind, JobStatus
from .icons import set_icon
from .theme import Tone, role, tone

if TYPE_CHECKING:
    from ..store import Store

log = get_logger("ui.queue_indicator")

INDEX_KINDS: tuple[str, ...] = (str(JobKind.INDEX),)
IDLE_TEXT = "Fila: ociosa"


def queue_status(summary: Mapping[str, Any], *, paused: bool = False) -> tuple[str, str, Tone, str]:
    """Deriva `(estado, texto, tom, icone)` a partir de `store.jobs.summary(...)` ou de um dicionário de contagens."""
    active = int(summary.get("active") or 0)
    pending = int(summary.get("pending") or 0)
    errors = int(summary.get("errors") or 0)
    paused_count = int(summary.get("paused") or 0)
    running = summary.get("running")
    if isinstance(running, Mapping):
        running_paused = str(running.get("status") or "") == JobStatus.PAUSED
        running_active = not running_paused
    else:
        running_paused = False
        running_active = bool(int(running or 0))
    total = max(active, pending + (1 if running_active else 0) + paused_count)
    if paused or paused_count > 0 or running_paused:
        count = max(total, paused_count)
        if count > 0 or paused:
            return ("paused", f"Fila: pausada ({count})", Tone.WARNING, "pause")
    if running_active:
        return ("processing", f"Processando 1 de {max(1, total)}…", Tone.ACCENT, "queue")
    if pending > 0 or total > 0:
        return ("processing", f"Fila: {plural(max(pending, total), 'pendente')}", Tone.ACCENT, "queue")
    if errors > 0:
        return ("error", f"Fila: {errors} com erro", Tone.DANGER, "error")
    return ("idle", IDLE_TEXT, Tone.NEUTRAL, "queue")


class QueueIndicator(QPushButton):
    """Botão clicável no rodapé da barra lateral da `MainWindow` mostrando o estado vivo da fila."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(IDLE_TEXT, parent)
        self.state = "idle"
        self.current_tone = Tone.NEUTRAL
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFlat(True)
        role(self, "caption")
        self.update_from_summary({})

    def update_from_summary(self, summary: Mapping[str, Any], *, paused: bool = False) -> None:
        """Atualiza texto, tom, ícone e dica a partir do resumo da fila (aceita `store.jobs.summary` ou `dict[str, int]`)."""
        state, text, value, icon_name = queue_status(summary, paused=paused)
        self.state = state
        self.current_tone = value
        self.setText(text)
        self.setAccessibleName(text)
        tone(self, value)
        set_icon(self, icon_name, value, 16)
        errors = int(summary.get("errors") or 0)
        extra = f" ({errors} com erro)" if errors and state != "error" else ""
        self.setToolTip(f"{text}{extra} — clique para abrir a fila de processamento.")

    def refresh(self, store: Store) -> None:
        """Lê `store.jobs.summary(exclude_kinds=INDEX_KINDS)` e o estado manual de pausa direto do banco."""
        try:
            summary = store.jobs.summary(exclude_kinds=INDEX_KINDS)
            paused = bool(store.get(SPECS["pipeline.paused_manual"]))
        except RuntimeError as e:
            log.debug("indicador da fila sem leitura (%s)", type(e).__name__)
            return
        self.update_from_summary(summary, paused=paused)


__all__ = ["IDLE_TEXT", "INDEX_KINDS", "QueueIndicator", "queue_status"]
