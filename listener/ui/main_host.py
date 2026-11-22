"""Montagem da `MainWindow` unificada e aplicação de configurações salvas para o `Controller` (F6, D-120, U-191)."""
from __future__ import annotations

import functools
from typing import TYPE_CHECKING, Any

from PySide6.QtWidgets import QWidget

from ..config.defaults import SPECS
from ..log import get_logger
from . import theme
from .history import HistoryPage
from .main_window import MainWindow
from .notices import NoticeKind
from .profiles_page import ProfilesPage
from .settings_min import SettingsPane
from .warmup_pane import WarmupPane

if TYPE_CHECKING:
    from .controller import Controller

log = get_logger("ui.main_host")


def apply_saved_settings(controller: Controller) -> None:
    """Reaplica configurações salvas em tempo real (CP8, U-014): tema, atalhos, legendas/sugestões, tela, log e gravador."""
    pref = str(controller.store.get(SPECS["ui.theme"]))
    theme.set_preference(pref, controller.app)
    controller._run_task(controller.register_hotkeys, controller._on_hotkeys_registered)
    if controller.captions is not None:
        controller.captions.settings_changed()
    controller.screen.settings_changed()
    from .app import attach_log

    err = attach_log(controller.store)
    if err:
        controller._notify_as(NoticeKind.ERROR, f"Log em arquivo indisponível: {err}")
    if controller.recorder:
        controller.recorder.cfg.apply_live(controller.store)


def _make_record_page(controller: Controller) -> QWidget:
    pane = WarmupPane(controller.platform, controller.store,
                      on_settings=functools.partial(controller.open_settings, focus=True),
                      show_cancel=False)
    pane.record_requested.connect(controller._start_from_warmup_pane)
    return pane


def _make_history_page(controller: Controller) -> QWidget:
    return HistoryPage(controller.store, on_open=controller.deleter.open_from_history,
                       on_edited=controller.on_edited, on_answer=controller._history_answered,
                       on_delete=controller.deleter.request, memory_rss=controller.platform.memory_rss)


def _launch_heavy(controller: Controller) -> None:
    controller.launch_worker()


def _make_profiles_page(controller: Controller) -> QWidget:
    return ProfilesPage(controller.store, player=controller.player,
                        on_launch=functools.partial(_launch_heavy, controller),
                        on_edited=controller._profiles_edited, on_open_meeting=controller._open_from_profiles)


def _make_settings_page(controller: Controller) -> QWidget:
    pane = SettingsPane(controller.store, controller.platform, controller.hotkey_errors,
                        on_launch=controller.launch_worker, recording=controller.recorder is not None,
                        support=controller.support)
    pane.saved.connect(functools.partial(apply_saved_settings, controller))
    return pane


def build_main_window(controller: Controller, *, initial_section: str = "history") -> MainWindow:
    """Cria a janela principal única com as quatro seções preguiçosas e o indicador vivo da fila."""
    win = MainWindow(
        controller.store,
        make_record=functools.partial(_make_record_page, controller),
        make_history=functools.partial(_make_history_page, controller),
        make_profiles=functools.partial(_make_profiles_page, controller),
        make_settings=functools.partial(_make_settings_page, controller),
        on_open_queue=controller.open_queue,
        on_support=controller.support.open_from_history,
        initial_section=initial_section,
    )
    if controller.recorder is not None:
        win.set_recording_active(True)
    return win


def queue_summary_from_jobs(shown: list[Any], jobs: list[Any]) -> tuple[dict[str, int], bool]:
    """Resumo compacto para o `QueueIndicator` da barra lateral a partir dos jobs já lidos no polling."""
    from ..model import JobStatus

    pending = sum(1 for j in shown if str(j.get("status") or "") == JobStatus.PENDING)
    running = sum(1 for j in shown if str(j.get("status") or "") == JobStatus.RUNNING)
    paused_n = sum(1 for j in shown if str(j.get("status") or "") == JobStatus.PAUSED)
    errors = sum(1 for j in jobs if str(j.get("status") or "") == JobStatus.ERROR)
    summary = {"active": len(shown), "pending": pending, "running": running, "paused": paused_n, "errors": errors}
    return summary, bool(paused_n and not running)


__all__ = ["apply_saved_settings", "build_main_window", "queue_summary_from_jobs"]
