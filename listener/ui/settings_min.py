"""Configurações completas (CP8; F6): `SettingsPane(QWidget)` reutilizável na janela principal e `SettingsDialog(QDialog)`
como fachada fina compatível com o fluxo modal e todos os testes existentes.

- Navegação lateral com seleção arredondada (`NAV_PROP`, D-061), páginas com escopo explícito (U-074), editores tipados
  (U-073, A-14), atalhos por captura (`HotkeyEditor`), presets editáveis (`PresetsPanel`), glossário multilinha
  (`GlossaryEditor`), tema manual aplicado na hora (`U-014`), manutenção de banco com projeção/backup/mover (`U-010`) e
  botão "Restaurar padrões" (sem tocar nas chaves de acesso)."""
from __future__ import annotations

from collections.abc import Callable
from contextlib import suppress
from typing import TYPE_CHECKING, Any, override

from PySide6.QtCore import QSize, Qt, Signal, SignalInstance
from PySide6.QtGui import QPalette, QShowEvent
from PySide6.QtWidgets import (QAbstractButton, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QFrame,
                               QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton,
                               QSpinBox, QStackedWidget, QTableWidget, QVBoxLayout, QWidget)

from ..config.defaults import HF_PROVIDER_ID, HOTKEY_KEYS, SPECS, validate_setting
from ..llm.jobconfig import audio_capable
from ..log import get_logger
from . import theme
from .common import fit_to_screen
from .components import Badge, InfoBar, expand_ancestors
from .live_prepare import ModelPreparer, preparer
from .providers import ProviderTabs
from .settings_about import AboutPageMixin
from .settings_editors import SettingEditor, make_editor
from .settings_general import SUBTITLES, THEME_SETTING, TOAST_SECONDS, GeneralPagesMixin, audio_cost_text, breakable_path
from .settings_pages import SettingsPage
from .settings_prompts import PromptsMixin
from .settings_search import SearchMixin, vectors_note
from .style import NAV_PROP

if TYPE_CHECKING:
    from ..platform.base import Platform
    from ..store import Store
    from .donate import Support

log = get_logger("ui.settings")

REINDEX_TITLE = "Busca por sentido"
SIZE, MIN_SIZE = (960, 640), (720, 480)                     # U-071; A-17
NAV_WIDTH = 200


def offer_local_reindex(store: Store, parent: QWidget | None, on_launch: Callable[[bool], Any] | None) -> int:
    """A-12: terminado o preparo da busca local com o local ativo e pronto, "Reindexar agora" ou "Depois" com os minutos."""
    from ..rag.index import embedder_status, is_local, reindex_all, reindex_estimate

    status = embedder_status(store)
    if not status.ready or not is_local(status.model_key):
        return 0
    est = reindex_estimate(store)
    if not est.chunks and not est.without_chunks:
        return 0
    text = (f"A busca local está pronta.\n\nReindexar as reuniões nela: {est.text()}.\n\n{vectors_note(est)} A busca por palavra "
            "segue funcionando enquanto isso.")
    if not ask_reindex(parent, text, "Reindexar agora", "Depois"):
        return 0
    n = reindex_all(store)
    if n and on_launch is not None:
        on_launch(True)
    return n


def change_signal(widget: QWidget) -> SignalInstance | None:
    """R-09: o sinal de "o valor mudou" de cada tipo de campo que a validação marca (None nos outros)."""
    if isinstance(widget, QLineEdit | QSpinBox | QDoubleSpinBox | QPlainTextEdit):
        return widget.textChanged
    if isinstance(widget, QComboBox):
        return widget.currentTextChanged
    if isinstance(widget, QAbstractButton):
        return widget.toggled
    if isinstance(widget, QTableWidget):
        return widget.itemChanged
    return None


def ask_reindex(parent: QWidget | None, text: str, yes: str, no: str) -> bool:
    """Pergunta com dois botões nomeados; True = o primeiro. Separada para os testes trocarem."""
    box = QMessageBox(QMessageBox.Icon.Question, REINDEX_TITLE, text, parent=parent)
    accept = box.addButton(yes, QMessageBox.ButtonRole.AcceptRole)
    box.addButton(no, QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(accept)
    box.exec()
    return box.clickedButton() is accept


class SettingsPane(GeneralPagesMixin, SearchMixin, PromptsMixin, AboutPageMixin, QWidget):
    """Painel completo de Configurações reutilizável na janela principal e no `SettingsDialog`."""
    saved = Signal()
    db_moved = Signal(str)
    cancelled = Signal()

    def __init__(self, store: Store, platform: Platform, hotkey_errors: dict[str, str] | None = None,
                 parent: QWidget | None = None, on_launch: Callable[[bool], Any] | None = None, *, recording: bool = False,
                 model_preparer: ModelPreparer | None = None, support: Support | None = None,
                 show_cancel: bool = False) -> None:
        super().__init__(parent)
        self.store, self.platform, self.support = store, platform, support
        self.hotkey_errors = hotkey_errors or {}
        self.recording, self.on_launch, self.reindexed = recording, on_launch, 0
        self.preparer = model_preparer or preparer()
        self.audio_capable, self._show_cancel = audio_capable(store), show_cancel
        self._editors: dict[str, SettingEditor] = {}
        self.badges: dict[str, Badge] = {}
        self._invalid: list[QWidget] = []
        self._watched: list[QWidget] = []
        self._error_bar: InfoBar | None = None
        self.provider_tabs = ProviderTabs(store, on_launch)
        self.hf_token = QLineEdit(store.settings.provider_key(HF_PROVIDER_ID))
        built = (self._keys_page(), self._language_page(), self._capture_page(), self._hotkeys_page(), self._processing_page(),
                 self._llm_page(), self._prompts_page(), self._live_page(), self._search_page(), self._data_page(), self._about_page())
        self.pages: dict[str, SettingsPage] = {page.page_title: page for page in built}
        self._lay_out()
        self.refresh_index_status()
        self.preparer.changed.connect(self._on_prepare_changed)
        self._preparer_connected = True
        self._on_prepare_changed(self.preparer.state)

    @property
    def editors(self) -> dict[str, SettingEditor]:
        return self._editors

    # ---------------------------------------------------------------- moldura (U-071)
    def _lay_out(self) -> None:
        self.nav = QListWidget()
        self.nav.setAccessibleName("Páginas das Configurações")
        self.nav.setFrameShape(QFrame.Shape.NoFrame)
        self.nav.setFixedWidth(NAV_WIDTH)
        self.nav.setProperty(NAV_PROP, True)
        self.nav.viewport().setBackgroundRole(QPalette.ColorRole.Window)
        self.stack = QStackedWidget()
        for title, page in self.pages.items():
            item = QListWidgetItem(title)
            item.setSizeHint(QSize(0, theme.METRICS.list_item_h))
            self.nav.addItem(item)
            self.stack.addWidget(page)
        self.nav.currentRowChanged.connect(self.stack.setCurrentIndex)
        self.stack.currentChanged.connect(self._page_changed)
        self.nav.setCurrentRow(0)
        self.right = QVBoxLayout()
        self.right.setContentsMargins(0, 0, 0, 0)
        self.right.addWidget(self.stack, 1)
        body = QHBoxLayout()
        body.setContentsMargins(theme.METRICS.form_row, theme.METRICS.form_row, 0, 0)
        body.setSpacing(0)
        body.addWidget(self.nav)
        body.addLayout(self.right, 1)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addLayout(body, 1)
        outer.addLayout(self._build_footer())
        theme.primary(self, self.save_btn)

    def _build_footer(self) -> QHBoxLayout:
        self.restore_btn = QPushButton("Restaurar padrões")
        self.restore_btn.setToolTip("Restaura as configurações editáveis para os valores de fábrica (sem alterar chaves de acesso). "
                                    "Grava ao salvar.")
        self.restore_btn.clicked.connect(self.restore_defaults)
        std = (QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
               if self._show_cancel else QDialogButtonBox.StandardButton.Save)
        self.button_box = QDialogButtonBox(std)
        self.save_btn: QPushButton = self.button_box.button(QDialogButtonBox.StandardButton.Save)
        self.button_box.accepted.connect(self._save)
        if self._show_cancel:
            self.button_box.rejected.connect(self.cancelled.emit)
        footer = QHBoxLayout()
        m = theme.METRICS.margin
        footer.setContentsMargins(m, theme.METRICS.card_gap, m, m)
        footer.addWidget(self.restore_btn)
        footer.addStretch(1)
        footer.addWidget(self.button_box)
        return footer

    def page(self, title: str) -> SettingsPage:
        return self.pages[title]

    def select_page(self, name: str) -> None:
        if name in self.pages:
            self.nav.setCurrentRow(list(self.pages).index(name))

    show_page = select_page

    def _page_changed(self, index: int) -> None:
        self.prompt_page_shown(self.stack.widget(index))
        self.about_page_shown(self.stack.widget(index))

    def editor(self, key: str) -> SettingEditor:
        return self._editors[key]

    def _add(self, page: SettingsPage, form: QFormLayout, key: str, editor: SettingEditor | None = None,
             badge: tuple[str, theme.Tone] | None = None, *, compact: bool = False) -> SettingEditor:
        ed = editor if editor is not None else make_editor(key, self.store.get_setting(key))
        self._editors[key] = ed
        shown = page.add_row(form, ed, badge, compact=compact)
        if shown is not None:
            self.badges[key] = shown
        if ed.saved_error is not None:
            page.warn(f"Valor salvo inválido. {ed.saved_error}. Vale o padrão ({ed.shown_text()}), gravado ao salvar.")
            log.info("configurações: o valor salvo de %s não vale; o padrão é gravado ao salvar", key)
        return ed

    def _ask(self, text: str, yes: str, no: str) -> bool: return ask_reindex(self, text, yes, no)
    def _on_db_moved(self, new_dir: str) -> None: self.db_moved.emit(new_dir)

    def set_recording_active(self, active: bool) -> None:
        self.recording = active
        self._on_prepare_changed(self.preparer.state)

    def restore_defaults(self) -> None:
        """Restaura todos os editores de configuração para `SPECS[key].default_text`, sem tocar em chaves de acesso."""
        for ed in self._editors.values():
            ed.show(ed.spec.default_text)
        for label in list(self.detect_apps.added()):
            self.detect_apps.remove(label)
        for box in self.detect_apps.boxes().values():
            box.setChecked(True)

    def reload(self) -> None:
        """Recarrega editores, presets, índice e painel do banco a partir do `Store`."""
        for key, ed in self._editors.items():
            ed.set_raw(self.store.get_setting(key))
        self.hf_token.setText(self.store.settings.provider_key(HF_PROVIDER_ID))
        self.presets_panel.reload()
        self.db_panel.refresh()
        self.refresh_index_status()

    def shutdown(self) -> None:
        """Solta o preparador, encerra teste do token e cancela manutenção de banco em curso."""
        self.hf_test.close()
        self.db_panel.shutdown()
        if self._preparer_connected:
            self._preparer_connected = False
            with suppress(RuntimeError, TypeError):
                self.preparer.changed.disconnect(self._on_prepare_changed)

    # ---------------------------------------------------------------- validação e gravação
    def validation_problem(self) -> tuple[str, QWidget | None] | None:
        hotkeys: list[tuple[str, QWidget]] = []
        for key, ed in self._editors.items():
            value = ed.raw().strip()
            if key in HOTKEY_KEYS:
                err = self.platform.hotkeys().validate(value) if value else None
                if err:
                    return f"{SPECS[key].label}: {err}", ed.widget
                if value:
                    hotkeys.append((value.lower(), ed.widget))
                continue
            err = validate_setting(key, value)
            if err:
                return err, ed.widget
        seen: set[str] = set()
        for combo, widget in hotkeys:
            if combo in seen:
                return "Dois atalhos iguais.", widget
            seen.add(combo)
        if not self.log_path.text().strip():
            return "Informe o arquivo de log.", self.log_path
        return self.prompt_problem() or self.provider_tabs.validation_problem()

    def validation_error(self) -> str | None:
        problem = self.validation_problem()
        return problem[0] if problem is not None else None

    def language_code(self) -> str:
        return str(self.language_combo.currentData())

    @property
    def error_bar(self) -> InfoBar:
        if self._error_bar is None:
            self._error_bar = InfoBar("error")
            self._error_bar.hide()
            row = QHBoxLayout()
            m = theme.METRICS.margin
            row.setContentsMargins(m, theme.METRICS.card_gap, m, 0)
            row.addWidget(self._error_bar)
            self.right.insertLayout(0, row)
        return self._error_bar

    def show_problem(self, message: str, widget: QWidget | None) -> None:
        for old in self._invalid:
            theme.set_invalid(old, False)
        self._invalid = []
        page = next((p for p in self.pages.values() if widget is not None and p.isAncestorOf(widget)), None)
        if page is not None:
            self.nav.setCurrentRow(list(self.pages).index(page.page_title))
        if widget is not None:
            tab = self.provider_tabs.tab_of(widget)
            if tab is not None:
                self.provider_tabs.tabs.setCurrentWidget(tab)
            self.reveal_prompt(widget)
            expand_ancestors(widget)
            theme.set_invalid(widget, True)
            self._invalid.append(widget)
            self._watch(widget)
            if page is not None:
                page.ensureWidgetVisible(widget)
            widget.setFocus(Qt.FocusReason.OtherFocusReason)
        self.error_bar.set_text(message)
        self.error_bar.show()
        log.info("configurações: o Salvar parou num erro de validação (página %s)", page.page_title if page else "?")

    def _watch(self, widget: QWidget) -> None:
        signal = change_signal(widget)
        if signal is not None and not any(w is widget for w in self._watched):
            signal.connect(self._on_marked_changed)
            self._watched.append(widget)

    def _on_marked_changed(self, *_args: object) -> None:
        sender = self.sender()
        if isinstance(sender, QWidget) and sender in self._invalid:
            theme.set_invalid(sender, False)
            self._invalid.remove(sender)

    def save(self) -> bool:
        from ..rag.index import embedder_status

        problem = self.validation_problem()
        if problem is not None:
            self.show_problem(*problem)
            return False
        before = embedder_status(self.store).model_key
        before_theme = self.store.get_setting(THEME_SETTING)
        try:
            self.provider_tabs.save()
        except ValueError as e:
            self.show_problem(str(e), self.provider_tabs)
            return False
        for key, ed in self._editors.items():
            self.store.set_setting(key, ed.raw())
        theme_ed = self._editors.get(THEME_SETTING)
        if theme_ed is not None:
            new_theme = str(theme_ed.value())
            if new_theme != before_theme or theme_ed.value() != theme_ed.shown:
                theme.set_preference(new_theme)
        self.save_prompts()
        token = self.hf_token.text().strip()
        if token != self.store.settings.provider_key(HF_PROVIDER_ID):
            self.store.upsert_provider(HF_PROVIDER_ID, "huggingface", api_key=token or None)
        self.offer_reindex(before)
        if self._error_bar is not None:
            self._error_bar.hide()
        self.saved.emit()
        return True

    _save = save


class SettingsDialog(QDialog):
    """Fachada modal sobre `SettingsPane` preservando 100 % da API pública usada nos testes e no controlador."""
    db_moved = Signal(str)

    def __init__(self, store: Store, platform: Platform, hotkey_errors: dict[str, str] | None = None,
                 parent: QWidget | None = None, on_launch: Callable[[bool], Any] | None = None, *, recording: bool = False,
                 model_preparer: ModelPreparer | None = None, support: Support | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Configurações")
        self.resize(*SIZE)
        self.setMinimumSize(*MIN_SIZE)
        self.pane = SettingsPane(store, platform, hotkey_errors, self, on_launch, recording=recording,
                                 model_preparer=model_preparer, support=support, show_cancel=True)
        self.pane.saved.connect(self.accept)
        self.pane.cancelled.connect(self.reject)
        self.pane.db_moved.connect(self.db_moved.emit)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.pane)

    def __getattr__(self, name: str) -> Any:
        pane = self.__dict__.get("pane")
        if pane is not None:
            return getattr(pane, name)
        raise AttributeError(f"{type(self).__name__!r} object has no attribute {name!r}")

    @property
    def reindexed(self) -> int:
        return self.pane.reindexed

    @reindexed.setter
    def reindexed(self, value: int) -> None:
        self.pane.reindexed = value

    @override
    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        fit_to_screen(self)

    @override
    def done(self, result: int) -> None:
        self.pane.shutdown()
        super().done(result)


__all__ = ["REINDEX_TITLE", "SUBTITLES", "THEME_SETTING", "TOAST_SECONDS", "SettingsDialog", "SettingsPane",
           "ask_reindex", "audio_cost_text", "breakable_path", "change_signal", "offer_local_reindex"]
