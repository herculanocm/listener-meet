"""F6 Lote 6D (D-120, U-191): `OpenTarget.PROFILES`, `WarmupPane` (150 % DPI com rolagem e rodapé fixo, grade 2x2 do ao vivo,
opções recolhíveis, ciclo `activate`/`deactivate`, gravação ativa), `WarmupDialog` modal e não-modal (`D-065`),
`QueueIndicator` nos 4 estados e `MainWindow` (barra lateral Fluent `theme_nav`, instanciação preguiçosa, ciclo de vida,
fila e geometria)."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QGridLayout, QScrollArea, QWidget

from listener.model import JobKind, JobStatus, OpenTarget
from listener.ui.theme import Tone

pytest.importorskip("PySide6")
pytest.importorskip("pytestqt")

ROOT = Path(__file__).resolve().parent.parent


def test_open_target_includes_profiles():
    assert OpenTarget.PROFILES == "profiles"
    assert {t.value for t in OpenTarget} == {"history", "queue", "settings", "record", "profiles"}


def test_live_boxes_row_is_a_2x2_grid_preserving_public_attributes(qtbot, store):
    from listener.ui.warmup_live import LiveBoxes

    live = LiveBoxes(store)
    host = QWidget()
    qtbot.addWidget(host)
    grid = live.row()
    host.setLayout(grid)
    assert isinstance(grid, QGridLayout)
    assert grid.itemAtPosition(0, 0).widget() is live.live_check
    assert grid.itemAtPosition(0, 1).widget() is live.names_check
    assert grid.itemAtPosition(1, 0).widget() is live.partial_check
    assert grid.itemAtPosition(1, 1).widget() is live.suggest_check
    assert live.goal_edit is not None and live.live_check.text() == "Legenda ao vivo"


def test_warmup_pane_keeps_record_button_visible_at_720px_and_620px_with_collapsible_options(qtbot, store, platform):
    from listener.ui.warmup_pane import WarmupPane

    pane = WarmupPane(platform, store, show_cancel=False)
    qtbot.addWidget(pane)
    assert isinstance(pane.scroll_area, QScrollArea) and pane.scroll_area.widgetResizable()
    assert pane.cancel_btn is None
    assert not pane.more_options.is_open()
    assert pane.lang_combo is pane.language_combo and pane.people_edit is pane.participants_edit
    assert pane.suggest_check is pane.live.suggest_check and pane.goal_edit is pane.live.goal_edit
    assert pane.scroll_area.isAncestorOf(pane.mic_box) and pane.scroll_area.isAncestorOf(pane.src_box)
    assert pane.scroll_area.isAncestorOf(pane.meet_box) and pane.scroll_area.isAncestorOf(pane.screen_box)
    assert not pane.scroll_area.isAncestorOf(pane.record_btn) and not pane.scroll_area.isAncestorOf(pane.screen_box.check)

    for height in (720, 620):
        pane.resize(960, height)
        pane.show()
        qtbot.waitExposed(pane)
        pane.more_options.expand()
        pane.screen_box.check.setChecked(True)
        qtbot.wait(20)
        pos = pane.record_btn.mapTo(pane, QPoint(0, 0))
        assert pane.record_btn.isVisibleTo(pane)
        assert pos.y() >= 0 and pos.y() + pane.record_btn.height() <= pane.height()
    pane.shutdown()


def test_warmup_pane_lifecycle_signals_and_recording_active_state(qtbot, store, platform):
    from listener.ui.warmup_pane import WarmupPane

    pane = WarmupPane(platform, store, show_cancel=True)
    qtbot.addWidget(pane)
    assert platform.streams == []                                       # construtor não abre microfone
    pane.activate()
    assert len(platform.live_streams()) == 1 and pane.sources._poller is not None
    pane.screen_box.check.setChecked(True)
    assert pane.screen_box.running
    pane.deactivate()
    assert platform.live_streams() == [] and pane.sources._poller is None and not pane.screen_box.running

    pane.activate()
    assert len(platform.live_streams()) == 1 and pane.screen_box.running
    pane.set_recording_active(True)
    assert platform.live_streams() == [] and not pane.record_btn.isEnabled() and not pane.test_btn.isEnabled()
    assert not pane.recording_bar.isHidden()
    pane.activate()                                                     # durante gravação ativa não reabre microfone
    assert platform.live_streams() == []
    pane.set_recording_active(False)
    assert pane.record_btn.isEnabled() and pane.test_btn.isEnabled() and pane.recording_bar.isHidden()

    pane.screen_box.check.setChecked(False)
    recorded: list[Any] = []
    cancelled: list[bool] = []
    pane.record_requested.connect(recorded.append)
    pane.cancelled.connect(lambda: cancelled.append(True))
    pane.title_edit.setText("Comitê semanal")
    pane.record_btn.click()
    assert len(recorded) == 1 and recorded[0][1]["title"] == "Comitê semanal" and platform.live_streams() == []
    assert pane.cancel_btn is not None
    pane.cancel_btn.click()
    assert cancelled == [True]
    pane.shutdown()


def test_warmup_dialog_supports_modal_and_non_modal_excluded_from_capture(qtbot, store, platform):
    from listener.ui.warmup import WarmupDialog

    dlg = WarmupDialog(platform, store, source_hint="meeting.exe", non_modal=True)
    qtbot.addWidget(dlg)
    assert dlg.non_modal is True and not dlg.isModal()
    assert dlg.lang_combo is dlg.language_combo and dlg.people_edit is dlg.participants_edit
    assert dlg.suggest_check is dlg.live.suggest_check and dlg.goal_edit is dlg.live.goal_edit
    ready: list[Any] = []
    dlg.record_ready.connect(ready.append)
    dlg.show()
    qtbot.waitExposed(dlg)
    assert int(dlg.winId()) in platform.excluded                        # D-065: fora da captura
    assert len(platform.live_streams()) == 1
    dlg.title_edit.setText("Alinhamento")
    dlg.accept()
    assert len(ready) == 1 and ready[0][1]["title"] == "Alinhamento" and platform.live_streams() == []

    modal = WarmupDialog(platform, store)
    qtbot.addWidget(modal)
    assert modal.non_modal is False
    modal.reject()


def test_queue_indicator_shows_all_four_states_and_refreshes_from_store(qtbot, store):
    from listener.ui.queue_indicator import QueueIndicator

    ind = QueueIndicator()
    qtbot.addWidget(ind)
    assert ind.state == "idle" and ind.text() == "Fila: ociosa" and ind.current_tone == Tone.NEUTRAL

    ind.update_from_summary({"active": 3, "pending": 2, "running": 1, "errors": 0})
    assert ind.state == "processing" and ind.text() == "Processando 1 de 3…" and ind.current_tone == Tone.ACCENT

    ind.update_from_summary({"active": 2, "pending": 2, "running": 0, "errors": 0})
    assert ind.state == "processing" and ind.text() == "Fila: 2 pendentes" and ind.current_tone == Tone.ACCENT

    ind.update_from_summary({"active": 2, "pending": 2, "running": 0, "errors": 0}, paused=True)
    assert ind.state == "paused" and ind.text() == "Fila: pausada (2)" and ind.current_tone == Tone.WARNING

    ind.update_from_summary({"active": 0, "pending": 0, "running": 0, "errors": 2})
    assert ind.state == "error" and ind.text() == "Fila: 2 com erro" and ind.current_tone == Tone.DANGER

    # Integração com Store: ignora jobs `index`
    mid = store.create_meeting("Teste fila", None, None, None)
    store.finish_meeting(mid, 1000)
    store.jobs.enqueue_index(mid, "sweep")
    ind.refresh(store)
    assert ind.state == "idle" and ind.text() == "Fila: ociosa"

    j1 = store.jobs.enqueue(mid, JobKind.MEETING)
    store.jobs.enqueue(mid, JobKind.LLM, {"tasks": ["minutes"]})
    ind.refresh(store)
    assert ind.state == "processing" and ind.text() == "Fila: 2 pendentes"

    store.jobs.claim(pid=123, kinds=(JobKind.MEETING,))
    ind.refresh(store)
    assert ind.state == "processing" and ind.text() == "Processando 1 de 2…"

    store.set_setting("pipeline.paused_manual", True)
    ind.refresh(store)
    assert ind.state == "paused" and ind.text() == "Fila: pausada (2)"

    store.set_setting("pipeline.paused_manual", False)
    store.jobs.finish(j1, JobStatus.ERROR, error="falha")
    for j in store.jobs.active():
        store.jobs.request_cancel(int(j["id"]))
    ind.refresh(store)
    assert ind.state == "error" and ind.text() == "Fila: 1 com erro"


class _SpyPage(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.events: list[str] = []

    def refresh(self) -> None:
        self.events.append("refresh")

    def shutdown(self) -> None:
        self.events.append("shutdown")


def test_main_window_lazy_navigation_lifecycle_queue_and_geometry(qtbot, store, platform):
    from listener.ui.main_window import GEOMETRY_KEY, SIDEBAR_W, MainWindow
    from listener.ui.warmup_pane import WarmupPane

    created: list[str] = []
    history_page = _SpyPage()
    profiles_page = _SpyPage()
    settings_page = _SpyPage()
    warmup_holder: list[WarmupPane] = []

    def make_record() -> QWidget:
        created.append("record")
        p = WarmupPane(platform, store)
        warmup_holder.append(p)
        return p

    def make_history() -> QWidget:
        created.append("history")
        return history_page

    def make_profiles() -> QWidget:
        created.append("profiles")
        return profiles_page

    def make_settings() -> QWidget:
        created.append("settings")
        return settings_page

    queue_clicks: list[int] = []
    support_clicks: list[int] = []
    win = MainWindow(store, make_record=make_record, make_history=make_history, make_profiles=make_profiles,
                     make_settings=make_settings, on_open_queue=lambda: queue_clicks.append(1),
                     on_support=lambda: support_clicks.append(1))
    qtbot.addWidget(win)
    try:
        assert win.sidebar.width() == SIDEBAR_W and win.nav.property("theme_nav") is True
        assert [win.nav.item(i).text() for i in range(win.nav.count())] == ["Gravar", "Histórico", "Perfis", "Configurações"]
        assert created == ["history"] and win.current_section == "history"
        assert win.section_page("record") is None and win.section_page("profiles") is None and win.section_page("settings") is None
        assert history_page.events == ["refresh"]

        # Entrar em "record" instancia e ativa o WarmupPane (abre mic e fontes)
        win.show()
        qtbot.waitExposed(win)
        win.show_section("record")
        assert created == ["history", "record"] and len(platform.live_streams()) == 1
        assert warmup_holder[0].sources._poller is not None

        # Sair de "record" para "profiles" desativa mic/fontes e chama refresh em Perfis
        win.show_section("profiles")
        assert platform.live_streams() == [] and warmup_holder[0].sources._poller is None
        assert profiles_page.events == ["refresh"]

        # Voltar para "record" reativa; esconder a janela desativa
        win.show_section("record")
        assert len(platform.live_streams()) == 1
        win.hide()
        assert platform.live_streams() == []

        # Gravação ativa impede abrir mic na aba "record" e exibe aviso
        win.show()
        qtbot.waitExposed(win)
        assert len(platform.live_streams()) == 1
        win.set_recording_active(True)
        assert platform.live_streams() == [] and not warmup_holder[0].recording_bar.isHidden()
        win.set_recording_active(False)
        assert len(platform.live_streams()) == 1 and warmup_holder[0].recording_bar.isHidden()

        # Fila e link Apoiar
        win.update_queue_summary({"active": 1, "running": 1, "pending": 0, "errors": 0})
        assert win.queue_indicator.text() == "Processando 1 de 1…"
        win.queue_indicator.click()
        assert queue_clicks == [1]
        assert win.support_link is not None
        win.support_link.clicked.emit()
        assert support_clicks == [1]

        # Configurações via clique no item da barra lateral
        win.nav.setCurrentRow(3)
        assert win.current_section == "settings" and win.section_page("settings") is settings_page

        # Geometria e shutdown
        win.resize(1020, 680)
        win.shutdown()
        assert store.get_setting(GEOMETRY_KEY).endswith(",1020,680")
        assert "shutdown" in history_page.events and "shutdown" in profiles_page.events and "shutdown" in settings_page.events
        assert platform.live_streams() == []
    finally:
        win.shutdown()

    # Placeholders seguros quando fábricas são omitidas + restauração de geometria
    bare = MainWindow(store)
    qtbot.addWidget(bare)
    try:
        assert (bare.width(), bare.height()) == (1020, 680)
        assert bare.support_link is None
        for key in ("record", "history", "profiles", "settings"):
            assert bare.show_section(key) is not None
        with pytest.raises(ValueError, match="seção desconhecida"):
            bare.show_section("inexistente")
    finally:
        bare.shutdown()


def test_lote6d_files_respect_line_limits():
    for rel in ("listener/ui/warmup_pane.py", "listener/ui/warmup.py", "listener/ui/warmup_live.py",
                "listener/ui/warmup_source.py", "listener/ui/warmup_screen.py", "listener/ui/queue_indicator.py",
                "listener/ui/main_window.py"):
        lines = len((ROOT / rel).read_text(encoding="utf-8").splitlines())
        assert lines <= 400, f"{rel} tem {lines} linhas (limite 400)"
