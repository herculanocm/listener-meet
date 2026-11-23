"""F5.20 (U-158) e F6.2 (U-195): `MemoBox` (memorandos `suggest.memo` e `minutes.memo`) e `TermsBox` (promoção explícita
de termos corrigidos ao glossário, CP3) para a página Prompts das Configurações."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QHBoxLayout, QCheckBox, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget

from ..config.defaults import SPECS
from ..llm.feedback_learn import TermSuggestion, extract_corrected_terms, promote_glossary_term
from ..llm.types import LlmTask
from ..log import get_logger
from . import theme
from .keys import note
from .theme import Tone, role

if TYPE_CHECKING:
    from ..store import Store

log = get_logger("ui.settings")

EDITOR_H = 150
MEMO_KEY, MEMO_MAX = "suggest.memo", 600
MEMO_TITLE = "O que o assistente aprendeu"
MEMO_NONE = "Ainda nenhum: entra com 10 avaliações das sugestões ao vivo."
MINUTES_MEMO_TITLE = "O que o assistente aprendeu na ata"
MINUTES_MEMO_NONE = "Ainda nenhum: entra com 3 edições em atas, ações descartadas ou títulos."
TERMS_TITLE = "Termos corrigidos sugeridos"
TERMS_EMPTY = "Nenhum termo corrigido pendente para o glossário."


@dataclass(frozen=True, slots=True)
class MemoSpec:
    key: str
    at_key: str
    count_key: str
    learn_key: str
    title: str
    none_text: str
    count_label: str
    learn_note: str
    log_kind: str
    editable_learn: bool = False


SUGGEST_MEMO_SPEC = MemoSpec(
    MEMO_KEY, "suggest.memo_at", "suggest.memo_ratings", "suggest.learn", MEMO_TITLE, MEMO_NONE,
    "avaliações", "Aprender com as avaliações: {state} (página Ao vivo).", "das sugestões",
)
MINUTES_MEMO_SPEC = MemoSpec(
    "minutes.memo", "minutes.memo_at", "minutes.memo_edits", "minutes.learn", MINUTES_MEMO_TITLE, MINUTES_MEMO_NONE,
    "edições", "Aprender estilo da ata: {state}.", "da ata", editable_learn=True,
)
MEMO_BY_TASK: dict[LlmTask, MemoSpec] = {LlmTask.SUGGEST_MEMO: SUGGEST_MEMO_SPEC, LlmTask.MINUTES_MEMO: MINUTES_MEMO_SPEC}


class MemoBox(QWidget):
    """F5.20 (U-158) e F6.2 (U-195): memorando editável com "Limpar", contagem e opção de aprender; o Salvar grava (`save`)."""

    def __init__(self, store: Store, spec: MemoSpec = SUGGEST_MEMO_SPEC) -> None:
        super().__init__()
        self.store = store
        self.spec = spec
        self.saved = str(store.get(SPECS[spec.key]))
        self._saved_learn = bool(store.get(SPECS[spec.learn_key]))
        heading = QLabel(spec.title)
        role(heading, "body_strong")
        self.learn_box: QCheckBox | None = None
        if spec.editable_learn:
            self.learn_box = QCheckBox(SPECS[spec.learn_key].label)
            self.learn_box.setChecked(self._saved_learn)
            self.learn_box.toggled.connect(self._refresh_info)
        self.info = note(self._info())
        self.edit = QPlainTextEdit(self.saved)
        self.edit.setAccessibleName(spec.title)
        self.edit.setFixedHeight(EDITOR_H)
        self.edit.setTabChangesFocus(True)
        self.edit.textChanged.connect(self._changed)
        self.clear = QPushButton("Limpar")
        self.clear.setToolTip("Esvazia o memorando (grava ao salvar); o histórico fica")
        self.clear.clicked.connect(self.edit.clear)
        self.count = QLabel("")
        row = QHBoxLayout()
        row.addWidget(self.clear)
        row.addStretch(1)
        row.addWidget(self.count)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 8, 0, 0)
        lay.addWidget(heading)
        if self.learn_box is not None:
            lay.addWidget(self.learn_box)
        lay.addWidget(self.info)
        lay.addWidget(self.edit)
        lay.addLayout(row)
        self._changed()

    def _info(self) -> str:
        at = str(self.store.get(SPECS[self.spec.at_key]))
        n = int(self.store.get(SPECS[self.spec.count_key]))
        active = self.learn_box.isChecked() if self.learn_box is not None else bool(self.store.get(SPECS[self.spec.learn_key]))
        state = "ligado" if active else "desligado"
        try:
            when = (f"Refeito em {datetime.fromisoformat(at).strftime('%d/%m/%Y às %H:%M')} com {n} {self.spec.count_label}."
                    if at else self.spec.none_text)
        except ValueError:
            when = self.spec.none_text
        return f"{when} {self.spec.learn_note.format(state=state)}"

    def _refresh_info(self) -> None:
        self.info.setText(self._info())

    def text(self) -> str:
        return self.edit.toPlainText().strip()

    def problem(self) -> str | None:
        n = len(self.text())
        return f"o memorando tem {n:,} caracteres; o limite é {MEMO_MAX}.".replace(",", ".") if n > MEMO_MAX else None

    def save(self) -> bool:
        changed = False
        if self.text() != self.saved.strip():
            self.store.set_setting(self.spec.key, self.text())
            self.saved = self.text()
            log.info("configurações: memorando %s editado (%d caracteres)", self.spec.log_kind, len(self.text()))
            changed = True
        if self.learn_box is not None and self.learn_box.isChecked() != self._saved_learn:
            self._saved_learn = self.learn_box.isChecked()
            self.store.set_setting(self.spec.learn_key, self._saved_learn)
            log.info("configurações: %s = %s", self.spec.learn_key, self._saved_learn)
            changed = True
        return changed

    def _changed(self) -> None:
        n = len(self.text())
        self.count.setText(f"{n} de {MEMO_MAX} caracteres")
        theme.note(self.count, Tone.DANGER if n > MEMO_MAX else Tone.SECONDARY)
        self.clear.setEnabled(bool(n))


class TermsBox(QWidget):
    """F6.2 (U-195, CP3): bloco discreto de termos corrigidos sugeridos para inclusão explícita em `pipeline.glossary`."""
    promoted = Signal(str)

    def __init__(self, store: Store) -> None:
        super().__init__()
        self.store = store
        self.suggestions: list[TermSuggestion] = []
        self.buttons: dict[str, QPushButton] = {}
        heading = QLabel(TERMS_TITLE)
        role(heading, "body_strong")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 8, 0, 0)
        lay.setSpacing(6)
        lay.addWidget(heading)
        self._rows = QVBoxLayout()
        self._rows.setSpacing(4)
        lay.addLayout(self._rows)
        self.refresh()

    def refresh(self) -> None:
        while self._rows.count():
            item = self._rows.takeAt(0)
            w = item.widget() if item is not None else None
            if w is not None:
                w.deleteLater()
        self.buttons.clear()
        self.suggestions = extract_corrected_terms(self.store)
        if not self.suggestions:
            self._rows.addWidget(note(TERMS_EMPTY))
            return
        for sug in self.suggestions:
            row_w = QWidget()
            row = QHBoxLayout(row_w)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(8)
            lbl = QLabel(f"{sug.term} (antes: {sug.replaced}, {sug.count}x)")
            btn = QPushButton("Adicionar ao glossário")
            btn.setProperty("term", sug.term)
            btn.clicked.connect(self._on_promote)
            row.addWidget(lbl, 1)
            row.addWidget(btn)
            self._rows.addWidget(row_w)
            self.buttons[sug.term] = btn

    def _on_promote(self) -> None:
        sender = self.sender()
        term = str(sender.property("term") or "") if sender is not None else ""
        if term and promote_glossary_term(self.store, term):
            self.promoted.emit(term)
            self.refresh()


__all__ = [
    "MEMO_BY_TASK", "MEMO_KEY", "MEMO_MAX", "MEMO_NONE", "MEMO_TITLE",
    "MINUTES_MEMO_NONE", "MINUTES_MEMO_SPEC", "MINUTES_MEMO_TITLE",
    "SUGGEST_MEMO_SPEC", "TERMS_EMPTY", "TERMS_TITLE",
    "MemoBox", "MemoSpec", "TermsBox",
]
