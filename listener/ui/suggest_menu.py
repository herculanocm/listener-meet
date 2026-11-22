"""F5.28 (U-186): menu rápido do botão "Sugerir" (bandeja de legendas e widget de gravação), permitindo pedir
"Sugerir o que falar" ou "Me situar agora" desde o primeiro pedido, fora da captura de tela."""
from __future__ import annotations

import functools
from collections.abc import Callable
from contextlib import suppress
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QMenu, QWidget

from ..log import get_logger
from ..model import SuggestMode
from .caption_chat import AltProofMenu

if TYPE_CHECKING:
    from PySide6.QtCore import SignalInstance

    from ..platform.base import Platform
    from .components import IconButton

log = get_logger("ui.suggest")

SUGGEST_SPEAK_LABEL = "Sugerir o que falar"
SUGGEST_ORIENT_LABEL = "Me situar agora"


def enable_suggest_menu(button: QWidget, slot: Callable[[QPoint], Any]) -> None:
    """Ativa o menu de clique direito no botão "Sugerir"."""
    button.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
    button.customContextMenuRequested.connect(slot)


def open_suggest_menu(anchor: QWidget, on_mode: Callable[[SuggestMode], Any], platform: Platform | None = None, *,
                      pos: QPoint | None = None, bring_front: bool = False) -> AltProofMenu:
    """Abre o menu rápido com "Sugerir o que falar" e "Me situar agora", excluído da captura de tela."""
    menu = AltProofMenu(anchor)
    menu.addAction(SUGGEST_SPEAK_LABEL).triggered.connect(functools.partial(on_mode, SuggestMode.SPEAK))
    menu.addAction(SUGGEST_ORIENT_LABEL).triggered.connect(functools.partial(on_mode, SuggestMode.ORIENT))
    menu.aboutToHide.connect(menu.deleteLater)
    if platform is not None:
        try:
            platform.exclude_from_capture(int(menu.winId()))
        except Exception as e:
            log.debug("menu rápido de sugestão segue na captura (%s)", type(e).__name__)
    where = anchor.mapToGlobal(pos if pos is not None else anchor.rect().bottomLeft())
    menu.popup(where)
    if bring_front and platform is not None:
        with suppress(Exception):
            platform.bring_to_front(int(menu.winId()))
    return menu


class SuggestMenuMixin:
    """F5.28 (U-186): menu rápido do botão "Sugerir" partilhado por `CaptionTray` e `RecordingWidget`."""
    if TYPE_CHECKING:
        btn_suggest: IconButton
        platform: Platform | None
        suggest_mode_requested: SignalInstance

    suggest_menu: QMenu | None = None
    _suggest_menu_front: bool = False

    def _wire_suggest_menu(self) -> None:
        enable_suggest_menu(self.btn_suggest, self._open_suggest_menu)

    def _open_suggest_menu(self, pos: QPoint | None = None) -> QMenu | None:
        if not self.btn_suggest.isEnabled():
            return None
        self.suggest_menu = open_suggest_menu(
            self.btn_suggest, self._emit_suggest_mode, self.platform, pos=pos, bring_front=self._suggest_menu_front,
        )
        return self.suggest_menu

    def _emit_suggest_mode(self, mode: SuggestMode) -> None:
        self.suggest_mode_requested.emit(mode)


__all__ = ["SUGGEST_ORIENT_LABEL", "SUGGEST_SPEAK_LABEL", "SuggestMenuMixin", "enable_suggest_menu", "open_suggest_menu"]
