"""Janela principal unificada do listener-meet (`MainWindow`, F6, D-120, U-191).

Layout horizontal sem QSS global (D-061):
- Barra lateral fixa (`SIDEBAR_W = 196 px`) com `QListWidget` (`theme_nav=True`) listando `Gravar`, `Histórico`, `Perfis` e
  `Configurações`, mais rodapé com `QueueIndicator` clicável e link discreto "Apoiar" opcional.
- `QStackedWidget` à direita com instanciação preguiçosa via fábricas (`make_record`, `make_history`, `make_profiles`,
  `make_settings`), com placeholders seguros em testes isolados.
- Ciclo de vida limpo: ao entrar em `"record"`, chama `activate()` no `WarmupPane`; ao sair de `"record"`, esconder ou
  minimizar a janela, chama `deactivate()`; ao entrar em `"history"` ou `"profiles"`, chama `refresh()`; em gravação ativa
  (`set_recording_active(True)`), solta o microfone e exibe aviso na aba Gravar."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import suppress
from typing import TYPE_CHECKING, Any, override

from PySide6.QtCore import QEvent, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QCloseEvent, QGuiApplication, QHideEvent, QMoveEvent, QResizeEvent, QShowEvent
from PySide6.QtWidgets import QFrame, QHBoxLayout, QListWidget, QListWidgetItem, QStackedWidget, QVBoxLayout, QWidget

from ..log import get_logger
from .common import clamp_to_screens, fit_to_screen, keep_until_destroyed
from .components import EmptyState, LinkLabel, OnClick
from .icons import tone_icon
from .queue_indicator import QueueIndicator
from .theme import METRICS, Tone, surface_tokens
from .widget_parts import _screen_rects

if TYPE_CHECKING:
    from ..store import Store

log = get_logger("ui.main_window")

type PageFactory = Callable[[], QWidget]

SECTIONS: tuple[tuple[str, str, str], ...] = (
    ("record", "Gravar", "record"),
    ("history", "Histórico", "history"),
    ("profiles", "Perfis", "person"),
    ("settings", "Configurações", "settings"),
)
SECTION_KEYS: tuple[str, ...] = tuple(k for k, _label, _icon in SECTIONS)
SECTION_INDEX: dict[str, int] = {k: i for i, k in enumerate(SECTION_KEYS)}
GEOMETRY_KEY = "ui.main_geometry"
SIDEBAR_W = 196
NAV_ITEM_H = 36
DEFAULT_SIZE = (1140, 720)
MIN_SIZE = (800, 560)
SAVE_DELAY_MS = 600


class MainWindow(QWidget):
    """Shell principal com navegação lateral, páginas preguiçosas e indicador vivo da fila."""
    section_changed = Signal(str)
    queue_requested = Signal()

    def __init__(self, store: Store, *, make_record: PageFactory | None = None, make_history: PageFactory | None = None,
                 make_profiles: PageFactory | None = None, make_settings: PageFactory | None = None,
                 on_open_queue: Callable[[], Any] | None = None, on_support: OnClick | None = None,
                 initial_section: str = "history", parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.WindowType.Window)
        self.store = store
        self.on_open_queue = on_open_queue
        self._factories: dict[str, PageFactory | None] = {
            "record": make_record,
            "history": make_history,
            "profiles": make_profiles,
            "settings": make_settings,
        }
        self._pages: dict[str, QWidget] = {}
        self._current_section: str = ""
        self._recording_active = False
        self.setWindowTitle("listener-meet")
        self.setMinimumSize(*MIN_SIZE)
        self._build_ui(on_support)
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(SAVE_DELAY_MS)
        self._save_timer.timeout.connect(self.save_geometry)
        self._restoring = True
        self._restore_geometry()
        self._restoring = False
        self.refresh_queue()
        self.show_section(initial_section)
        keep_until_destroyed(self)

    def _build_ui(self, on_support: OnClick | None) -> None:
        self.sidebar = QWidget(self)
        self.sidebar.setFixedWidth(SIDEBAR_W)
        self.nav = QListWidget(self.sidebar)
        self.nav.setProperty("theme_nav", True)
        self.nav.setFrameShape(QFrame.Shape.NoFrame)
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.nav.setIconSize(QSize(16, 16))
        self.nav.setAccessibleName("Navegação principal")
        for key, title, icon_name in SECTIONS:
            item = QListWidgetItem(tone_icon(icon_name, Tone.TEXT, surface_tokens(self), 16), title)
            item.setData(Qt.ItemDataRole.UserRole, key)
            item.setSizeHint(QSize(SIDEBAR_W - 16, NAV_ITEM_H))
            self.nav.addItem(item)
        self.nav.currentRowChanged.connect(self._on_nav_changed)

        self.queue_indicator = QueueIndicator(self.sidebar)
        self.queue_indicator.clicked.connect(self._on_queue_clicked)
        self.support_link: LinkLabel | None = (LinkLabel("Apoiar", on_support, font_role="caption", parent=self.sidebar)
                                               if on_support is not None else None)
        if self.support_link is not None:
            self.support_link.setAccessibleName("Apoiar o listener-meet")
        side_lay = QVBoxLayout(self.sidebar)
        side_lay.setContentsMargins(8, 12, 8, 12)
        side_lay.setSpacing(METRICS.form_row)
        side_lay.addWidget(self.nav, 1)
        side_lay.addWidget(self.queue_indicator)
        if self.support_link is not None:
            side_lay.addWidget(self.support_link, 0, Qt.AlignmentFlag.AlignCenter)

        divider = QFrame(self)
        divider.setFrameShape(QFrame.Shape.VLine)
        divider.setFrameShadow(QFrame.Shadow.Sunken)
        self.stack = QStackedWidget(self)
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self.sidebar)
        root.addWidget(divider)
        root.addWidget(self.stack, 1)

    # ---------------------------------------------------------------- navegação e ciclo de vida
    @property
    def current_section(self) -> str:
        return self._current_section

    @property
    def page(self) -> Any:
        """A página do Histórico (compatibilidade com `HistoryWindow.page`)."""
        return self._ensure_page("history")

    def section_page(self, key: str) -> QWidget | None:
        """Retorna a página já instanciada da seção `key`, ou None se ainda não foi aberta."""
        return self._pages.get(key)

    def _ensure_page(self, key: str) -> QWidget:
        existing = self._pages.get(key)
        if existing is not None:
            return existing
        factory = self._factories.get(key)
        widget = factory() if factory is not None else self._placeholder(key)
        self._pages[key] = widget
        self.stack.addWidget(widget)
        if key == "record" and self._recording_active:
            self._apply_recording_to_page(widget, True)
        return widget

    def _placeholder(self, key: str) -> QWidget:
        title, icon_name = next((label, icon) for k, label, icon in SECTIONS if k == key)
        return EmptyState(icon_name, f"Seção {title} disponível ao conectar a página.")

    def show_section(self, key: str) -> QWidget:
        """Navega para uma das quatro seções (`record`, `history`, `profiles`, `settings`) cuidando do ciclo de vida."""
        if key not in SECTION_INDEX:
            raise ValueError(f"seção desconhecida: {key!r}")
        previous = self._current_section
        if previous == "record" and key != "record":
            self._deactivate_record()
        widget = self._ensure_page(key)
        self.stack.setCurrentWidget(widget)
        row = SECTION_INDEX[key]
        if self.nav.currentRow() != row:
            self.nav.blockSignals(True)
            self.nav.setCurrentRow(row)
            self.nav.blockSignals(False)
        self._current_section = key
        if key == "record":
            if self._recording_active:
                self._apply_recording_to_page(widget, True)
            else:
                self._activate_record()
        elif key in ("history", "profiles"):
            refresh = getattr(widget, "refresh", None)
            if callable(refresh):
                refresh()
        self.section_changed.emit(key)
        return widget

    def _on_nav_changed(self, row: int) -> None:
        if 0 <= row < len(SECTION_KEYS):
            key = SECTION_KEYS[row]
            if key != self._current_section:
                self.show_section(key)

    def _on_queue_clicked(self) -> None:
        self.queue_requested.emit()
        if self.on_open_queue is not None:
            self.on_open_queue()

    def _activate_record(self) -> None:
        rec_page = self._pages.get("record")
        activate = getattr(rec_page, "activate", None) if rec_page is not None else None
        if callable(activate):
            activate()

    def _deactivate_record(self) -> None:
        rec_page = self._pages.get("record")
        deactivate = getattr(rec_page, "deactivate", None) if rec_page is not None else None
        if callable(deactivate):
            deactivate()

    def _apply_recording_to_page(self, widget: QWidget, active: bool) -> None:
        setter = getattr(widget, "set_recording_active", None)
        if callable(setter):
            setter(active)
        elif active:
            deactivate = getattr(widget, "deactivate", None)
            if callable(deactivate):
                deactivate()

    # ---------------------------------------------------------------- fila e gravação ativa
    def update_queue_summary(self, summary: Mapping[str, Any], *, paused: bool = False) -> None:
        self.queue_indicator.update_from_summary(summary, paused=paused)

    def refresh_queue(self) -> None:
        self.queue_indicator.refresh(self.store)

    def set_recording_active(self, active: bool) -> None:
        """Durante gravação real: solta o microfone da aba Gravar e avisa páginas sensíveis (Gravar, Configurações)."""
        self._recording_active = active
        rec_page = self._pages.get("record")
        if rec_page is not None:
            self._apply_recording_to_page(rec_page, active)
            if not active and self._current_section == "record" and self.isVisible() and not self.isMinimized():
                self._activate_record()
        settings_page = self._pages.get("settings")
        if settings_page is not None:
            setter = getattr(settings_page, "set_recording_active", None)
            if callable(setter):
                setter(active)

    # ---------------------------------------------------------------- tema e eventos da janela
    def retheme(self) -> None:
        t = surface_tokens(self)
        for i, (_key, _title, icon_name) in enumerate(SECTIONS):
            item = self.nav.item(i)
            if item is not None:
                item.setIcon(tone_icon(icon_name, Tone.TEXT, t, 16))

    @override
    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        fit_to_screen(self)
        if self._current_section == "record" and not self._recording_active and not self.isMinimized():
            self._activate_record()

    @override
    def hideEvent(self, event: QHideEvent) -> None:
        super().hideEvent(event)
        self._deactivate_record()

    @override
    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            if self.isMinimized():
                self._deactivate_record()
            elif self.isVisible() and self._current_section == "record" and not self._recording_active:
                self._activate_record()

    # ---------------------------------------------------------------- geometria e encerramento
    def _restore_geometry(self) -> None:
        raw = self.store.get_setting(GEOMETRY_KEY)
        try:
            x, y, w, h = (int(v) for v in raw.split(","))
        except ValueError:
            screen = QGuiApplication.primaryScreen().availableGeometry()
            w, h = min(DEFAULT_SIZE[0], screen.width() - 48), min(DEFAULT_SIZE[1], screen.height() - 48)
            self.resize(max(MIN_SIZE[0], w), max(MIN_SIZE[1], h))
            self.move(screen.left() + max(0, (screen.width() - self.width()) // 2),
                      screen.top() + max(0, (screen.height() - self.height()) // 3))
            return
        self.resize(max(MIN_SIZE[0], w), max(MIN_SIZE[1], h))
        clamped = clamp_to_screens(x, y, self.width(), self.height(), _screen_rects())
        if clamped is not None:
            self.move(*clamped)

    def save_geometry(self) -> None:
        g = self.geometry()
        with suppress(Exception):
            self.store.set_setting(GEOMETRY_KEY, f"{g.x()},{g.y()},{g.width()},{g.height()}")

    @override
    def moveEvent(self, event: QMoveEvent) -> None:
        super().moveEvent(event)
        if not self._restoring and self.isVisible():
            self._save_timer.start()

    @override
    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if not self._restoring and self.isVisible():
            self._save_timer.start()

    @override
    def closeEvent(self, event: QCloseEvent) -> None:
        self._save_timer.stop()
        self.save_geometry()
        self._deactivate_record()
        super().closeEvent(event)

    def shutdown(self) -> None:
        """Encerra todas as páginas instanciadas e persiste a geometria antes de fechar o banco."""
        self._save_timer.stop()
        self.save_geometry()
        for page in self._pages.values():
            shutdown_fn = getattr(page, "shutdown", None)
            if callable(shutdown_fn):
                shutdown_fn()
                continue
            deactivate_fn = getattr(page, "deactivate", None)
            if callable(deactivate_fn):
                deactivate_fn()


__all__ = ["DEFAULT_SIZE", "GEOMETRY_KEY", "MIN_SIZE", "SECTIONS", "SECTION_KEYS", "SIDEBAR_W", "MainWindow", "PageFactory"]
