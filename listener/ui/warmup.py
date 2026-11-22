"""Fachada `WarmupDialog` sobre `WarmupPane` (F6, D-120, U-191): preserva 100 % dos atributos, métodos e comportamento
modal dos testes existentes e aceita `non_modal=True` (fora da captura, D-065) com sinal `record_ready` para quando aberto
por chamada ativa sem travar o restante do app."""
from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any, override

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QCloseEvent, QShowEvent
from PySide6.QtWidgets import QCheckBox, QComboBox, QDialog, QDialogButtonBox, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from ..llm.glossary_task import GlossaryResult, request_glossary
from .common import fit_to_screen, keep_until_destroyed
from .components import Card, Collapsible, InfoBar
from .devices import ElidedCombo
from .sources import SourceTable
from .theme import primary
from .warmup_live import LiveBoxes
from .warmup_notice import SetupNotice
from .warmup_pane import (AUDIO_STRETCH, DIALOG_MARGIN, GLOSSARY_DEBOUNCE_MS, MEETING_STRETCH, MIC_NAME_CHARS, SOURCES_MIN_H,
                          SOURCES_MIN_W, WarmupConfig, WarmupPane)
from .warmup_screen import ScreenSection

if TYPE_CHECKING:
    from ..platform.base import Platform
    from ..store import Store

_PANE_MUTABLE = frozenset({"_glossary_inflight", "_glossary_seq", "_glossary_pending", "_testing", "_test_buffer",
                           "_r_buffer", "_accepted", "on_settings", "on_late_call", "glossary_result"})


def _dialog_request_glossary(*args: Any, **kwargs: Any) -> GlossaryResult:
    """Resolve `request_glossary` no módulo `warmup` (preserva monkeypatch em testes sem capturar `self`)."""
    return request_glossary(*args, **kwargs)


class WarmupDialog(QDialog):
    """Diálogo "Antes de gravar" (modal ou não-modal) delegando toda a interface ao `WarmupPane`."""
    record_ready = Signal(object)   # emitido ao confirmar (útil em `non_modal=True`), levando WarmupConfig
    mic_box: Card
    mic_combo: ElidedCombo
    src_box: Card
    sources: SourceTable
    meet_box: Card
    preset_combo: QComboBox
    save_preset_btn: QPushButton
    test_btn: QPushButton
    title_edit: QLineEdit
    participants_edit: QLineEdit
    people_edit: QLineEdit
    language_combo: QComboBox
    lang_combo: QComboBox
    room_check: QCheckBox
    live: LiveBoxes
    live_check: QCheckBox
    names_check: QCheckBox
    partial_check: QCheckBox
    suggest_check: QCheckBox
    goal_edit: QLineEdit
    screen_box: ScreenSection
    glossary_edit: QLineEdit
    glossary_status: QLabel
    more_options: Collapsible
    buttons: QDialogButtonBox
    record_btn: QPushButton
    cancel_btn: QPushButton | None
    notice: SetupNotice
    hint_bar: InfoBar | None
    mic_note: QLabel
    echo_label: QLabel
    setup_note: QLabel

    def __init__(self, platform: Platform, store: Store, parent: QWidget | None = None, on_settings: Any = None,
                 on_late_call: Callable[[int], Any] | None = None, source_hint: str | None = None,
                 *, non_modal: bool = False) -> None:
        super().__init__(parent)
        self.setWindowTitle("Antes de gravar")
        self.non_modal = non_modal
        if non_modal:
            self.setModal(False)
            self.setWindowModality(Qt.WindowModality.NonModal)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.pane = WarmupPane(platform, store, self, on_settings=on_settings, on_late_call=on_late_call,
                               source_hint=source_hint, show_cancel=True, hint_layout=lay,
                               glossary_requester=_dialog_request_glossary)
        lay.addWidget(self.pane, 1)
        # Ligações nos métodos do diálogo para preservar monkeypatches em testes (`test_enter_keys`, `EscWarmup`)
        self.pane.test_btn.clicked.disconnect(self.pane._test_mic)
        self.pane.test_btn.clicked.connect(self._test_mic)
        self.pane.save_preset_btn.clicked.disconnect(self.pane._save_preset)
        self.pane.save_preset_btn.clicked.connect(self._save_preset)
        self.pane.buttons.accepted.disconnect(self.pane._on_record_clicked)
        self.pane.buttons.accepted.connect(self.accept)
        self.pane.buttons.rejected.disconnect(self.pane._on_cancel_clicked)
        self.pane.buttons.rejected.connect(self.reject)
        primary(self, self.pane.record_btn)
        keep_until_destroyed(self)

    def __getattr__(self, name: str) -> Any:
        if "pane" in self.__dict__:
            return getattr(self.pane, name)
        raise AttributeError(f"{type(self).__name__!r} object has no attribute {name!r}")

    def __setattr__(self, name: str, value: Any) -> None:
        if name in _PANE_MUTABLE and "pane" in self.__dict__:
            setattr(self.pane, name, value)
            return
        super().__setattr__(name, value)

    # ---------------------------------------------------------------- fachada pública e ganchos
    def bar(self, slot: str) -> InfoBar:
        return self.pane.bar(slot)

    def meeting_language(self) -> str:
        return self.pane.meeting_language()

    def request_glossary(self) -> None:
        self.pane.request_glossary()

    def result_config(self) -> WarmupConfig:
        return self.pane.result_config()

    def _test_mic(self) -> None:
        self.pane._test_mic()

    def _save_preset(self) -> None:
        self.pane._save_preset()

    def _finish_test(self) -> None:
        self.pane._finish_test()

    def _refresh_devices(self) -> None:
        self.pane._refresh_devices()

    def _on_glossary(self, seq: int, result: Any) -> None:
        self.pane._on_glossary(seq, result)

    def _set_echo(self, text: str, kind: str = "info") -> None:
        self.pane._set_echo(text, kind)

    def _shutdown(self) -> None:
        self.pane.shutdown()

    # ---------------------------------------------------------------- ciclo do diálogo
    @override
    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        fit_to_screen(self)
        self.pane.activate()

    @override
    def closeEvent(self, event: QCloseEvent) -> None:
        self._shutdown()
        super().closeEvent(event)

    @override
    def accept(self) -> None:
        result = self.pane.submit()
        if result is None:
            return
        self._shutdown()
        super().accept()
        self.record_ready.emit(result)

    @override
    def reject(self) -> None:
        self._shutdown()
        super().reject()


__all__ = ["AUDIO_STRETCH", "DIALOG_MARGIN", "GLOSSARY_DEBOUNCE_MS", "MEETING_STRETCH", "MIC_NAME_CHARS", "SOURCES_MIN_H",
           "SOURCES_MIN_W", "WarmupConfig", "WarmupDialog", "WarmupPane", "request_glossary"]
