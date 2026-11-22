"""F5.28 (U-187): vista "Parcial" dentro da bandeja de legendas (`CaptionTray`, fora da captura de tela).
Exibe o resumo parcial atual (`SummaryKind.PARTIAL`) com `HtmlView` nos tokens do tema, sem ativar a janela nem repetir
o texto em dicas."""
from __future__ import annotations

import functools
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Qt, QUrl
from PySide6.QtWidgets import QButtonGroup, QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QToolButton, QVBoxLayout, QWidget

from ..config.defaults import SPECS
from ..llm.prompts.common import stamp
from ..log import get_logger
from ..model import SummaryKind
from .components import HtmlView
from .live_text import KIND_TITLE, MarkItem, Refresh, hhmm, partial_data, partial_html
from .suggest_option import chip_button, plain
from .theme import note

if TYPE_CHECKING:
    from ..store import Store
    from .caption_chat import CaptionChat

log = get_logger("ui.captions")


class CaptionPartial(QWidget):
    """Resumo parcial exibido na aba "Parcial" da `CaptionTray` (já excluída da captura de tela)."""

    def __init__(self, store: Store, meeting_id: int, *, partial_auto: bool = False, on_mark_item: MarkItem | None = None,
                 on_refresh: Refresh | None = None, marked_items: set[tuple[str, str]] | None = None,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.store = store
        self.meeting_id = meeting_id
        self.partial_auto = partial_auto
        self.on_mark_item = on_mark_item
        self.on_refresh = on_refresh
        self.marked_items = marked_items if marked_items is not None else set()
        self.finished = False
        self.partial: dict[str, Any] = {}
        self.partial_row: dict[str, Any] | None = None

        self.when = QLabel("")
        self.when.setTextFormat(Qt.TextFormat.PlainText)
        self.when.setWordWrap(True)
        note(self.when)
        self.btn_refresh = QPushButton("Atualizar")
        plain(self.btn_refresh).clicked.connect(self._refresh)
        self.btn_refresh.setVisible(on_refresh is not None)
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(6)
        head.addWidget(self.when, 1)
        head.addWidget(self.btn_refresh)

        self.view = HtmlView()
        self.view.setOpenLinks(False)
        self.view.setOpenExternalLinks(False)
        self.view.setFrameShape(QFrame.Shape.NoFrame)
        self.view.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.view.viewport().setAutoFillBackground(False)
        self.view.anchorClicked.connect(self._anchor)

        self.status = QLabel("")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        note(self.status)
        self.status.hide()

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        lay.addLayout(head)
        lay.addWidget(self.view, 1)
        lay.addWidget(self.status)

    def has_content(self) -> bool:
        return self.partial_row is not None

    def reload(self) -> bool:
        """Lê o resumo parcial atual no SQLite e atualiza a vista; True se houver resumo."""
        try:
            row = self.store.summaries.current(self.meeting_id, SummaryKind.PARTIAL)
        except Exception as e:
            log.debug("bandeja: parcial não lido: %s", e)
            return self.partial_row is not None
        self.partial_row = dict(row) if row else None
        self.partial = partial_data(row)
        self._render()
        return self.partial_row is not None

    def _render(self) -> None:
        row = self.partial_row
        if row is None:
            interval = int(self.store.get(SPECS["live.summary_interval_min"]))
            self.when.setText("")
            self.when.hide()
            hint = (f"o primeiro sai em até {interval} min de legendas." if self.partial_auto and interval > 0
                    else "o automático está desligado nesta gravação.")
            self.view.setHtml(f"<p class='note'>Ainda sem resumo parcial: {hint}</p>")
            return
        until = row.get("t_until_ms")
        self.when.setText(f"atualizado às {hhmm(row.get('created_at'))}"
                          + (f" · até [{stamp(int(until))}]" if until is not None else ""))
        self.when.show()
        self.view.setHtml(partial_html(self.partial, self.marked_items, not self.finished and self.on_mark_item is not None))

    def _set_status(self, text: str) -> None:
        self.status.setText(text)
        self.status.setVisible(bool(text))

    def _refresh(self) -> None:
        if self.on_refresh is not None and not self.finished:
            self._set_status(self.on_refresh())

    def _anchor(self, url: QUrl) -> None:
        parts = url.toString().split(":")
        if len(parts) != 3 or parts[0] != "mark" or parts[1] not in KIND_TITLE:
            return
        kind = parts[1]
        try:
            item = (self.partial.get(kind) or [])[int(parts[2])]
        except (ValueError, IndexError):
            return
        if self.finished or self.on_mark_item is None or not isinstance(item, Mapping):
            return
        until = (self.partial_row or {}).get("t_until_ms")
        ok, message = self.on_mark_item(kind, item, int(until) if until is not None else None)
        self._set_status(message)
        if ok:
            self._render()

    def on_partial_state(self, state: object) -> bool:
        """Recebe estado do resumo parcial; devolve True quando há conteúdo ou atualização."""
        st = dict(state) if isinstance(state, Mapping) else {}
        if st.get("meeting_id") not in (None, self.meeting_id):
            return False
        match st.get("state"):
            case "running":
                self._set_status("atualizando o resumo parcial…")
                self.btn_refresh.setEnabled(False)
                return True
            case "done":
                self.reload()
                self._set_status("")
                self.btn_refresh.setEnabled(not self.finished)
                return True
            case "stopped":
                self._set_status(str(st.get("message") or "resumo parcial parado nesta reunião"))
                self.btn_refresh.setEnabled(False)
                return False
            case _:
                if st.get("message"):
                    self._set_status(str(st["message"]))
                self.btn_refresh.setEnabled(not self.finished)
                return False

    def set_finished(self) -> None:
        self.finished = True
        self.btn_refresh.setEnabled(False)
        self._render()


class TrayPartialMixin:
    """F5.28 (U-187): alternância "Legendas | Parcial" no topo da `CaptionTray`, fora de `caption_tray.py` para manter o
    arquivo abaixo de 400 linhas."""
    if TYPE_CHECKING:
        chat: CaptionChat
        partial: CaptionPartial
        partial_enabled: bool
        collapsed: bool
        stale: bool

        def isHidden(self) -> bool: ...
        def load_new(self) -> None: ...

    view_mode: str = "captions"
    view_bar: QWidget
    view_group: QButtonGroup
    btn_view_captions: QToolButton
    btn_view_partial: QToolButton

    def _build_view_bar(self) -> QWidget:
        bar = QWidget()
        self.btn_view_captions = chip_button("Legendas")
        self.btn_view_partial = chip_button("Parcial")
        for b in (self.btn_view_captions, self.btn_view_partial):
            b.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.view_group = QButtonGroup(bar)
        self.view_group.addButton(self.btn_view_captions)
        self.view_group.addButton(self.btn_view_partial)
        self.btn_view_captions.setChecked(True)
        self.btn_view_captions.clicked.connect(functools.partial(self.set_view, "captions"))
        self.btn_view_partial.clicked.connect(functools.partial(self.set_view, "partial"))
        row = QHBoxLayout(bar)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        row.addWidget(self.btn_view_captions)
        row.addWidget(self.btn_view_partial)
        row.addStretch(1)
        self.view_bar = bar
        return bar

    def partial_available(self) -> bool:
        return self.partial_enabled or self.partial.has_content()

    def set_view(self, mode: str, *_args: object) -> None:
        wanted = "partial" if mode == "partial" and self.partial_available() else "captions"
        self.view_mode = wanted
        (self.btn_view_partial if wanted == "partial" else self.btn_view_captions).setChecked(True)
        if wanted == "partial":
            self.partial.reload()
        elif self.stale and not self.collapsed and not self.isHidden():
            self.load_new()
        self._sync_view()

    def _sync_view(self) -> None:
        avail = self.partial_available()
        if self.view_mode == "partial" and not avail:
            self.view_mode = "captions"
            self.btn_view_captions.setChecked(True)
        self.view_bar.setVisible(not self.collapsed and avail)
        self.chat.setVisible(not self.collapsed and self.view_mode == "captions")
        self.partial.setVisible(not self.collapsed and self.view_mode == "partial")

    def set_partial_enabled(self, enabled: bool) -> None:
        self.partial_enabled = bool(enabled)
        self.partial.partial_auto = bool(enabled)
        self._sync_view()

    def reload_partial(self) -> bool:
        has_it = self.partial.reload()
        self._sync_view()
        return has_it

    def on_partial_state(self, state: object) -> None:
        self.partial.on_partial_state(state)
        self._sync_view()


__all__ = ["CaptionPartial", "TrayPartialMixin"]
