"""Cartão compacto de briefing pré-reunião no `WarmupPane` (F6.1 Lote 1B, D-122, U-192).

Usa `Collapsible("Briefing pré-reunião", ...)`, começa recolhido e escondido quando não há dados
relevantes e exibe ações atrasadas/abertas, pontos em aberto/decisões recentes e o botão
`"Sugerir objetivo"` (1 clique preenche `goal_edit` sem estourar 720 px a 150 % DPI)."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ..llm.briefing import BriefingAction, PreMeetingBriefing
from .components import Collapsible
from .theme import Tone, note, role, tone

MAX_DISPLAY_ACTIONS = 3
MAX_DISPLAY_POINTS = 2
BASE_TITLE = "Briefing pré-reunião"


def _plural(count: int, singular: str, plural: str) -> str:
    return f"{count} {singular if count == 1 else plural}"


def _summary_text(briefing: PreMeetingBriefing) -> tuple[str, str]:
    """Retorna `(título_cabeçalho, resumo_compacto)` com contagens de ações, pontos e decisões."""
    n_over = len(briefing.overdue_actions)
    n_open = len(briefing.open_actions)
    n_pts = len(briefing.open_points)
    n_dec = len(briefing.decisions)
    header_parts: list[str] = []
    summary_parts: list[str] = []
    if n_over:
        header_parts.append(_plural(n_over, "atrasada", "atrasadas"))
        summary_parts.append(_plural(n_over, "ação atrasada", "ações atrasadas"))
    if n_open:
        header_parts.append(_plural(n_open, "aberta", "abertas"))
        summary_parts.append(_plural(n_open, "ação aberta", "ações abertas"))
    if n_pts:
        if not header_parts:
            header_parts.append(_plural(n_pts, "pendência", "pendências"))
        summary_parts.append(_plural(n_pts, "ponto em aberto", "pontos em aberto"))
    if n_dec:
        if not header_parts:
            header_parts.append(_plural(n_dec, "decisão", "decisões"))
        summary_parts.append(_plural(n_dec, "decisão recente", "decisões recentes"))
    header = f"{BASE_TITLE} ({' · '.join(header_parts)})" if header_parts else BASE_TITLE
    return header, " · ".join(summary_parts)


def _format_action(action: BriefingAction) -> str:
    prefix = "• [Atrasada] " if action.overdue else "• "
    meta_parts = [p for p in (action.owner, action.due) if p]
    meta = f" ({' · '.join(meta_parts)})" if meta_parts else ""
    return f"{prefix}{action.text}{meta}"


def _items_text(briefing: PreMeetingBriefing) -> str:
    lines = [_format_action(a) for a in (*briefing.overdue_actions, *briefing.open_actions)[:MAX_DISPLAY_ACTIONS]]
    extras = [*(("Pendência", p.text) for p in briefing.open_points),
              *(("Decisão", d.text) for d in briefing.decisions)][:MAX_DISPLAY_POINTS]
    lines.extend(f"• {kind}: {text}" for kind, text in extras)
    return "\n".join(lines)


class WarmupBriefingCard(QWidget):
    """Cartão recolhível de briefing pré-reunião (offline, sem folha de estilo, sem cores literais)."""
    goal_suggested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._briefing: PreMeetingBriefing | None = None
        self.collapsible = Collapsible(BASE_TITLE, self)
        self.summary_label = QLabel("", self.collapsible.body)
        self.summary_label.setWordWrap(True)
        self.summary_label.setTextFormat(Qt.TextFormat.PlainText)
        note(self.summary_label)
        self.items_label = QLabel("", self.collapsible.body)
        self.items_label.setWordWrap(True)
        self.items_label.setTextFormat(Qt.TextFormat.PlainText)
        role(self.items_label, "caption")
        self.btn_suggest_goal = QPushButton("Sugerir objetivo", self.collapsible.body)
        self.btn_suggest_goal.setToolTip("Preenche o campo Objetivo com as principais pendências deste briefing.")
        self.btn_suggest_goal.clicked.connect(self._on_suggest_clicked)
        self.btn_suggest_goal.setVisible(False)
        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(0, 0, 0, 0)
        btn_row.addWidget(self.btn_suggest_goal)
        btn_row.addStretch(1)
        self.collapsible.content.setContentsMargins(0, 4, 0, 0)
        self.collapsible.content.setSpacing(4)
        self.collapsible.content.addWidget(self.summary_label)
        self.collapsible.content.addWidget(self.items_label)
        self.collapsible.content.addLayout(btn_row)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self.collapsible)
        self.hide()

    def briefing(self) -> PreMeetingBriefing | None:
        return self._briefing

    def set_briefing(self, briefing: PreMeetingBriefing | None) -> None:
        """Atualiza o cartão; esconde e recolhe quando `briefing` é `None`."""
        self._briefing = briefing
        if briefing is None:
            self.collapsible.header.setText(BASE_TITLE)
            self.collapsible.header.setChecked(False)
            self.summary_label.setText("")
            self.items_label.setText("")
            self.btn_suggest_goal.setVisible(False)
            self.hide()
            return
        header, summary = _summary_text(briefing)
        self.collapsible.header.setText(header)
        self.summary_label.setText(summary)
        tone(self.summary_label, Tone.WARNING if briefing.overdue_actions else Tone.SECONDARY)
        items = _items_text(briefing)
        self.items_label.setText(items)
        self.items_label.setVisible(bool(items))
        has_goal = bool(briefing.suggested_goal.strip())
        self.btn_suggest_goal.setVisible(has_goal)
        self.btn_suggest_goal.setEnabled(has_goal)
        self.show()

    def _on_suggest_clicked(self) -> None:
        if self._briefing is not None and self._briefing.suggested_goal.strip():
            self.goal_suggested.emit(self._briefing.suggested_goal.strip())


__all__ = ["BASE_TITLE", "MAX_DISPLAY_ACTIONS", "MAX_DISPLAY_POINTS", "WarmupBriefingCard"]
