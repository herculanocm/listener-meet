"""Auxiliares da leitura formatada e guarda de edição da `TextTab` (`ui/minutes_view.py`, F5.28 U-185), separados para o
arquivo da aba seguir abaixo de 400 linhas."""
from __future__ import annotations

import re

from PySide6.QtCore import QRegularExpression
from PySide6.QtGui import QTextCharFormat, QTextCursor, QTextDocument, QTextFormat
from PySide6.QtWidgets import QMessageBox, QTextBrowser, QWidget

from .theme import font_for, qcolor, surface_tokens

HEADING_GAP = 12                 # px lógicos antes de cada título da leitura (o primeiro, colado no topo)
STAMP = r"\[(\d{2,}):(\d{2})\]"  # A-24: o `[mm:ss]` da ata (`llm.render`), minutos com dois algarismos ou mais
PLAY_LINK = "listener://play?t="
PLAY_RE = re.compile(r"listener://play\?t=(\d{1,9})")
UNSAVED_TEXT = "Há alterações não salvas."


def render_markdown(reader: QTextBrowser, md: str, owner: QWidget, with_links: bool) -> None:
    """A leitura (A-15): o Markdown formatado pelo `QTextDocument`, com respiro antes de cada título e links `[mm:ss]`."""
    reader.setMarkdown(md)
    doc = reader.document()
    cursor = QTextCursor(doc)
    heading = QTextCharFormat()
    heading.setFont(font_for("body_strong"))                 # U-119: um passo abaixo do título da janela (20 px)
    heading.setProperty(QTextFormat.Property.FontSizeAdjustment, 0)
    block = doc.begin()
    while block.isValid():
        if block.blockFormat().headingLevel():
            fmt = block.blockFormat()
            fmt.setTopMargin(HEADING_GAP if block.blockNumber() else 0)
            fmt.setBottomMargin(HEADING_GAP / 3)
            cursor.setPosition(block.position())
            cursor.setBlockFormat(fmt)
            cursor.setPosition(block.position() + max(0, block.length() - 1), QTextCursor.MoveMode.KeepAnchor)
            cursor.mergeCharFormat(heading)
        block = block.next()
    if with_links:
        link_stamps(doc, owner)
    doc.setModified(False)


def link_stamps(doc: QTextDocument, owner: QWidget) -> None:
    """U-104 (A-24): cada `[mm:ss]` da leitura vira `listener://play?t=<ms>`, na cor do destaque dos tokens."""
    link = QTextCharFormat()
    link.setForeground(qcolor(surface_tokens(owner).accent))
    link.setFontUnderline(True)
    link.setAnchor(True)
    expr = QRegularExpression(STAMP)
    cursor = doc.find(expr)
    while not cursor.isNull():
        m = re.fullmatch(STAMP, cursor.selectedText())
        if m is not None:
            link.setAnchorHref(f"{PLAY_LINK}{(int(m.group(1)) * 60 + int(m.group(2))) * 1000}")
            cursor.mergeCharFormat(link)
        cursor = doc.find(expr, cursor)


def ask_unsaved_edits(parent: QWidget | None) -> str:
    """F5.28 (U-185): pergunta "Há alterações não salvas." com "Salvar" (padrão), "Descartar" e "Cancelar" (Esc)."""
    box = QMessageBox(
        QMessageBox.Icon.Question, "Alterações não salvas", UNSAVED_TEXT,
        QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel, parent,
    )
    btn_save = box.button(QMessageBox.StandardButton.Save)
    btn_discard = box.button(QMessageBox.StandardButton.Discard)
    btn_cancel = box.button(QMessageBox.StandardButton.Cancel)
    btn_save.setText("Salvar")
    btn_discard.setText("Descartar")
    btn_cancel.setText("Cancelar")
    box.setDefaultButton(QMessageBox.StandardButton.Save)
    box.setEscapeButton(QMessageBox.StandardButton.Cancel)
    try:
        box.exec()
        clicked = box.clickedButton()
        if clicked is btn_save:
            return "save"
        if clicked is btn_discard:
            return "discard"
        return "cancel"
    finally:
        box.deleteLater()


__all__ = ["HEADING_GAP", "PLAY_LINK", "PLAY_RE", "STAMP", "UNSAVED_TEXT", "ask_unsaved_edits", "link_stamps", "render_markdown"]
