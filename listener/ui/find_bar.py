"""Barra de busca local `Ctrl+F` na reunião aberta (`FindBar`, F6 Lote 6A, U-190): busca sem distinção de maiúsculas nem
acentos na aba ativa (`TranscriptTab`, `TextTab` de ata/resumo, `ActionsTab`, `MarkersTab` e `VoicesPane`), com navegação
por `Enter` (próximo), `Shift+Enter` (anterior), `Esc` (fechar) e contador `n de m` / `Sem resultado`."""
from __future__ import annotations

import functools
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, override

import shiboken6
from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtGui import QKeyEvent, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QHBoxLayout, QLabel, QLineEdit, QListWidget, QPlainTextEdit,
                               QPushButton, QTableWidget, QTabWidget, QTextBrowser, QTextEdit, QWidget)

from .theme import Tone, note, qcolor, surface_tokens

if TYPE_CHECKING:
    from .minutes_view import TextTab
    from .transcript import TranscriptTab

ENTER_KEYS = (Qt.Key.Key_Return, Qt.Key.Key_Enter)
type TextWidget = QTextBrowser | QPlainTextEdit


def fold_text(text: str) -> str:
    """Normaliza removendo acentos (NFD sem marcas combinantes) e convertendo para minúsculas (`casefold`)."""
    decomposed = unicodedata.normalize("NFD", text)
    return "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn").casefold()


def find_spans(haystack: str, needle: str) -> list[tuple[int, int]]:
    """Ocorrências não sobrepostas de `needle` em `haystack`, sem diferenciar maiúsculas nem acentos, em índices originais."""
    target = fold_text(needle.strip())
    if not target or not haystack:
        return []
    folded_chars: list[str] = []
    orig_index: list[int] = []
    for idx, ch in enumerate(haystack):
        for piece in fold_text(ch):
            folded_chars.append(piece)
            orig_index.append(idx)
    folded = "".join(folded_chars)
    spans: list[tuple[int, int]] = []
    pos = 0
    step = len(target)
    while (hit := folded.find(target, pos)) >= 0:
        start = orig_index[hit]
        end = orig_index[hit + step - 1] + 1
        spans.append((start, end))
        pos = hit + step
    return spans


class FindBar(QWidget):
    """Barra compacta de busca local acima das abas da reunião (`Ctrl+F`)."""

    query_changed = Signal(str)
    next_requested = Signal()
    prev_requested = Signal()
    closed = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("findBar")
        self.edit = QLineEdit()
        self.edit.setObjectName("findEdit")
        self.edit.setPlaceholderText("Buscar nesta aba…")
        self.edit.setClearButtonEnabled(True)
        self.edit.installEventFilter(self)
        self.count_label = QLabel("")
        self.count_label.setObjectName("findCount")
        note(self.count_label)
        self.btn_prev = QPushButton("Anterior")
        self.btn_prev.setToolTip("Ocorrência anterior (Shift+Enter)")
        self.btn_next = QPushButton("Próximo")
        self.btn_next.setToolTip("Próxima ocorrência (Enter)")
        self.btn_close = QPushButton("Fechar")
        self.btn_close.setToolTip("Fechar busca (Esc)")
        for btn in (self.btn_prev, self.btn_next, self.btn_close):
            btn.setAutoDefault(False)
        self.btn_prev.setEnabled(False)
        self.btn_next.setEnabled(False)
        self.edit.textChanged.connect(self.query_changed.emit)
        self.btn_prev.clicked.connect(self.prev_requested.emit)
        self.btn_next.clicked.connect(self.next_requested.emit)
        self.btn_close.clicked.connect(self.close_bar)
        row = QHBoxLayout(self)
        row.setContentsMargins(6, 4, 6, 4)
        row.addWidget(self.edit, 1)
        row.addWidget(self.count_label)
        for btn in (self.btn_prev, self.btn_next, self.btn_close):
            row.addWidget(btn)

    def query(self) -> str:
        return self.edit.text()

    def open_find(self, text: str | None = None) -> None:
        self.setVisible(True)
        if text is not None:
            self.edit.setText(text)
        self.edit.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self.edit.selectAll()

    def close_bar(self) -> None:
        self.setVisible(False)
        self.closed.emit()

    def set_status(self, current: int, total: int) -> None:
        has_query = bool(self.edit.text().strip())
        if not has_query:
            self.count_label.setText("")
        elif total <= 0:
            self.count_label.setText("Sem resultado")
        else:
            self.count_label.setText(f"{current} de {total}")
        self.btn_prev.setEnabled(total > 0)
        self.btn_next.setEnabled(total > 0)

    @override
    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.close_bar()
            event.accept()
            return
        super().keyPressEvent(event)

    @override
    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self.__dict__.get("edit") and event.type() == QEvent.Type.KeyPress and isinstance(event, QKeyEvent):
            if event.key() == Qt.Key.Key_Escape:
                self.close_bar()
                return True
            if event.key() in ENTER_KEYS:
                if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                    self.prev_requested.emit()
                else:
                    self.next_requested.emit()
                return True
        return super().eventFilter(watched, event)


@dataclass(slots=True)
class _TextHit:
    widget: TextWidget
    start: int
    end: int


class TabFinder:
    """Executa busca local e navegação na aba ativa da `MeetingWindow`."""

    def __init__(self) -> None:
        self._kind = ""
        self._target: Any = None
        self._hits: list[Any] = []
        self._index = -1
        self._highlighted: list[TextWidget] = []

    def clear(self) -> None:
        for w in self._highlighted:
            if shiboken6.isValid(w):
                w.setExtraSelections([])
        self._highlighted.clear()
        self._hits.clear()
        self._index = -1
        self._kind = ""
        self._target = None

    def search(self, kind: str, target: Any, query: str) -> tuple[int, int]:
        self.clear()
        needle = fold_text(query.strip())
        if not needle:
            return 0, 0
        self._kind, self._target = kind, target
        if kind == "transcript":
            self._hits = _match_transcript(target, needle)
        elif kind == "text":
            self._hits = _match_text_tabs(target, query)
        elif kind == "actions":
            self._hits = _match_table(target, needle)
        elif kind == "list":
            self._hits = _match_list(target, needle)
        if not self._hits:
            return 0, 0
        self._index = 0
        self._apply()
        return 1, len(self._hits)

    def step(self, delta: int) -> tuple[int, int]:
        if not self._hits:
            return 0, 0
        self._index = (self._index + delta) % len(self._hits)
        self._apply()
        return self._index + 1, len(self._hits)

    def _apply(self) -> None:
        hit = self._hits[self._index]
        if self._kind == "transcript":
            tab: TranscriptTab = self._target
            idx = tab.model.index(int(hit))
            tab.view.setCurrentIndex(idx)
            tab._when_laid_out(idx, functools.partial(tab.view.scrollTo, idx, QAbstractItemView.ScrollHint.PositionAtCenter))
        elif self._kind == "text":
            self._apply_text()
        elif self._kind == "actions":
            table: QTableWidget = self._target
            row = int(hit)
            table.selectRow(row)
            item = table.item(row, 0)
            if item is not None:
                table.scrollToItem(item, QAbstractItemView.ScrollHint.PositionAtCenter)
        elif self._kind == "list":
            lst: QListWidget = self._target
            row = int(hit)
            lst.setCurrentRow(row)
            list_item = lst.item(row)
            if list_item is not None:
                lst.scrollToItem(list_item, QAbstractItemView.ScrollHint.PositionAtCenter)

    def _apply_text(self) -> None:
        grouped: dict[TextWidget, list[tuple[int, _TextHit]]] = {}
        for i, hit in enumerate(self._hits):
            grouped.setdefault(hit.widget, []).append((i, hit))
        self._highlighted = list(grouped)
        for widget, entries in grouped.items():
            tok = surface_tokens(widget)
            other_fmt = QTextCharFormat()
            other_fmt.setBackground(qcolor(tok.background(Tone.WARNING)))
            cur_fmt = QTextCharFormat()
            cur_fmt.setBackground(qcolor(tok.accent))
            cur_fmt.setForeground(qcolor(tok.on_accent))
            selections: list[QTextEdit.ExtraSelection] = []
            for idx, hit in entries:
                sel = QTextEdit.ExtraSelection()
                cursor = widget.textCursor()
                cursor.setPosition(hit.start)
                cursor.setPosition(hit.end, QTextCursor.MoveMode.KeepAnchor)
                sel.cursor = cursor
                sel.format = cur_fmt if idx == self._index else other_fmt
                selections.append(sel)
            widget.setExtraSelections(selections)
        active: _TextHit = self._hits[self._index]
        cur = active.widget.textCursor()
        cur.setPosition(active.start)
        cur.setPosition(active.end, QTextCursor.MoveMode.KeepAnchor)
        active.widget.setTextCursor(cur)
        active.widget.ensureCursorVisible()


def _match_transcript(tab: TranscriptTab, needle: str) -> list[int]:
    return [i for i, row in enumerate(tab.model.rows)
            if needle in fold_text(row.shown_text) or needle in fold_text(row.name)]


def _active_text_widget(tab: TextTab) -> TextWidget | None:
    if tab.edit_mode:
        return tab.editor
    if tab.summary_id is not None:
        return tab.reader
    return None


def _match_text_tabs(tabs: tuple[TextTab, ...], query: str) -> list[_TextHit]:
    hits: list[_TextHit] = []
    for tab in tabs:
        widget = _active_text_widget(tab)
        if widget is None:
            continue
        for start, end in find_spans(widget.toPlainText(), query):
            hits.append(_TextHit(widget, start, end))
    return hits


def _match_table(table: QTableWidget, needle: str) -> list[int]:
    matches: list[int] = []
    for r in range(table.rowCount()):
        parts: list[str] = []
        for c in range(table.columnCount()):
            item = table.item(r, c)
            if item is not None:
                parts.append(item.text())
            cell = table.cellWidget(r, c)
            if isinstance(cell, QComboBox):
                parts.append(cell.currentText())
        if needle in fold_text(" ".join(parts)):
            matches.append(r)
    return matches


def _match_list(lst: QListWidget, needle: str) -> list[int]:
    return [i for i in range(lst.count()) if needle in fold_text(lst.item(i).text())]


class FindController(QObject):
    """Liga `FindBar` e `TabFinder` a um `QTabWidget`, cuidando de foco e troca de aba."""

    def __init__(self, host: QWidget, tabs: QTabWidget, resolver: Callable[[], tuple[str, Any]],
                 fallback_focus: Callable[[], Any]):
        super().__init__(host)
        self._host = host
        self._resolver = resolver
        self._fallback = fallback_focus
        self._finder = TabFinder()
        self._before: QWidget | None = None
        self.bar = FindBar(host)
        self.bar.setVisible(False)
        self.bar.query_changed.connect(self.search)
        self.bar.next_requested.connect(self.next_hit)
        self.bar.prev_requested.connect(self.prev_hit)
        self.bar.closed.connect(self._closed)
        tabs.currentChanged.connect(self._tab_changed)

    def open(self) -> None:
        focused = self._host.focusWidget()
        if focused is not None and not self.bar.isAncestorOf(focused) and focused is not self.bar:
            self._before = focused
        self.bar.open_find()
        if self.bar.query().strip():
            self.search(self.bar.query())

    def search(self, text: str) -> None:
        kind, target = self._resolver()
        cur, total = self._finder.search(kind, target, text) if kind else (0, 0)
        self.bar.set_status(cur, total)

    def next_hit(self) -> None:
        self.bar.set_status(*self._finder.step(1))

    def prev_hit(self) -> None:
        self.bar.set_status(*self._finder.step(-1))

    def _closed(self) -> None:
        self._finder.clear()
        prev = self._before
        self._before = None
        if prev is not None and shiboken6.isValid(prev) and prev.isVisible():
            prev.setFocus(Qt.FocusReason.OtherFocusReason)
        else:
            self._fallback()

    def _tab_changed(self, _index: int) -> None:
        self._finder.clear()
        if self.bar.isVisible():
            self.search(self.bar.query())


__all__ = ["FindBar", "FindController", "TabFinder", "find_spans", "fold_text"]
