"""F6 Lote 6C: tema manual (U-014), barra lateral Fluent (`NAV_PROP`), `bootstrap.write_db_dir` atômico,
manutenção do banco (`project_storage`, `backup_db` + cancelamento, `move_db`, U-010), `HotkeyEditor`,
`GlossaryEditor`, `PresetsPanel`, `SettingsPane` + `SettingsDialog`, restaurar padrões (CP8) e
app preferido no assistente (U-013)."""
from __future__ import annotations

import logging
import os
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QListWidget, QListWidgetItem

from listener.config import bootstrap
from listener.config.defaults import HF_PROVIDER_ID, SPECS, THEME_MODES
from listener.model import JobKind
from listener.store.maintenance import backup_db, move_db, project_storage
from listener.ui import theme
from listener.ui.style import NAV_PROP
from listener.ui.theme import DARK, LIGHT
from tests.fake_platform import FakePlatform
from tests.log_privacy import ROOT, leaks

pytest.importorskip("PySide6")


@pytest.fixture
def restore_theme(qapp: Any, tmp_path: Any) -> Iterator[None]:
    yield
    theme.apply(qapp, FakePlatform(tmp_path), Qt.ColorScheme.Light)


def _near(color: QColor, expected: str, tol: int = 10) -> bool:
    e = QColor(expected)
    return all(abs(a - b) <= tol for a, b in ((color.red(), e.red()), (color.green(), e.green()), (color.blue(), e.blue())))


# ---------------------------------------------------------------- 1. Tema manual, NAV_PROP e bootstrap atômico
def test_theme_setting_and_set_preference_switch_immediately_respecting_high_contrast(qapp, restore_theme, monkeypatch):
    spec = SPECS["ui.theme"]
    assert THEME_MODES == ("system", "light", "dark") and spec.default == "system" and spec.choices == frozenset(THEME_MODES)
    assert spec.value("dark") == "dark" and spec.error("roxo") is not None

    seen: list[theme.Tokens] = []
    theme.notifier().changed.connect(seen.append)
    try:
        assert theme.set_preference("dark", qapp) is DARK and theme.current_preference() == "dark"
        assert theme.tokens() is DARK and qapp.style().tokens is DARK
        assert theme.set_preference("light", qapp) is LIGHT and theme.current_preference() == "light"
        assert theme.set_preference("system", qapp) is LIGHT and theme.current_preference() == "system"
        assert seen == [DARK, LIGHT]

        monkeypatch.setattr(theme, "_high_contrast", lambda: True)
        hc = theme.set_preference("dark", qapp)
        assert hc.scheme == theme.CONTRAST_SCHEME and theme.current_preference() == "dark"
        with pytest.raises(ValueError, match="desconhecida"):
            theme.set_preference("neon", qapp)
    finally:
        monkeypatch.undo()
        theme.notifier().changed.disconnect(seen.append)


def test_theme_style_nav_prop_paints_rounded_selection_and_accent_bar(qtbot):
    nav = QListWidget()
    nav.setProperty(NAV_PROP, True)
    nav.resize(200, 120)
    for label in ("Gravar", "Histórico", "Configurações"):
        item = QListWidgetItem(label)
        nav.addItem(item)
    nav.setCurrentRow(1)
    qtbot.addWidget(nav)
    nav.show()
    qtbot.waitExposed(nav)
    img = nav.grab().toImage()
    vp = nav.viewport().mapTo(nav, QPoint(0, 0))
    rect = nav.visualItemRect(nav.item(1)).translated(vp)
    bar_colors = {img.pixelColor(x, rect.center().y()).name() for x in range(rect.left() + 4, rect.left() + 12)}
    assert any(_near(QColor(c), LIGHT.accent, 14) for c in bar_colors)
    assert _near(img.pixelColor(rect.right() - 10, rect.center().y()), LIGHT.selected, 12)


def test_bootstrap_write_db_dir_is_atomic_and_cleans_up_temp_files(tmp_path, monkeypatch):
    cfg = tmp_path / "cfg"
    target = tmp_path / "meu-banco"
    replaced: list[tuple[Path, Path]] = []
    real_replace = os.replace

    def spy_replace(src: Any, dst: Any) -> None:
        replaced.append((Path(src), Path(dst)))
        real_replace(src, dst)

    monkeypatch.setattr(os, "replace", spy_replace)
    pointer = bootstrap.write_db_dir(cfg, target)
    assert bootstrap.read_db_dir(cfg) == target and len(replaced) == 1
    assert replaced[0][0].parent == pointer.parent and replaced[0][1] == pointer
    assert not list(cfg.glob("*.tmp"))

    def boom(_src: Any, _dst: Any) -> None:
        raise OSError("disco cheio")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError, match="disco cheio"):
        bootstrap.write_db_dir(cfg, tmp_path / "outro")
    assert bootstrap.read_db_dir(cfg) == target and not list(cfg.glob("*.tmp"))


# ---------------------------------------------------------------- 2. Manutenção do banco (U-010)
def test_project_storage_handles_empty_and_populated_database(store):
    empty = project_storage(store)
    assert empty.meetings_count == 0 and empty.total_hours == 0.0 and empty.bytes_per_hour == 0.0
    assert empty.proj_30d_bytes == 0 and empty.proj_90d_bytes == 0 and empty.proj_365d_bytes == 0
    assert empty.main_bytes > 0 and empty.total_bytes == empty.main_bytes + empty.audio_bytes + empty.screen_bytes
    assert empty.free_bytes > 0

    mid = store.create_meeting("Sprint", "teams", None, None)
    store.insert_chunk(mid, "L", 0, 0, 16000, 16000, 0, b"fLaC" + b"\x00" * 4096)
    store.screen.ensure_file(mid)
    store.screen.insert_chunk(mid, idx=0, t_start_ms=0, t_end_ms=5000, frames=5, width=640, height=360, codec="mp4v",
                             data=b"\x01" * 2048)
    store.finish_meeting(mid, 1_800_000)

    proj = project_storage(store)
    assert proj.meetings_count == 1 and proj.total_hours == pytest.approx(0.5)
    assert proj.audio_bytes > 0 and proj.screen_bytes > 0 and proj.bytes_per_hour > 0
    assert 0 < proj.proj_30d_bytes < proj.proj_90d_bytes < proj.proj_365d_bytes


def test_backup_db_copies_all_files_validates_rejects_conflicts_and_supports_cancel(store, tmp_path, caplog):
    mid = store.create_meeting("Planejamento", "zoom", None, None)
    store.insert_chunk(mid, "R", 0, 0, 16000, 16000, 0, b"fLaC" + b"\x02" * 2048)
    store.screen.ensure_file(mid)
    store.screen.insert_chunk(mid, idx=0, t_start_ms=0, t_end_ms=1000, frames=1, width=320, height=240, codec="mp4v",
                             data=b"\x03" * 1024)
    store.finish_meeting(mid, 60_000)

    with pytest.raises(ValueError, match="diferente"):
        backup_db(store, store.base_dir)
    with pytest.raises(ValueError, match="dentro"):
        backup_db(store, store.base_dir / "subpasta")

    ticks: list[tuple[int, int, str]] = []
    dest = tmp_path / "backup-ok"
    with caplog.at_level(logging.INFO, logger="listener.store.maintenance"):
        res = backup_db(store, dest, on_progress=lambda d, t, n: ticks.append((d, t, n)))
    assert not res.cancelled and res.meetings_count == 1 and res.total_bytes > 0
    assert len(res.files_copied) == 3 and all((dest / name).exists() for name in res.files_copied)
    assert ticks and ticks[-1][0] == ticks[-1][1]
    assert str(dest) not in caplog.text and str(store.base_dir) not in caplog.text
    with sqlite3.connect(str(dest / "listener.db")) as conn:
        assert conn.execute("PRAGMA quick_check").fetchall() == [("ok",)]
        assert conn.execute("SELECT title FROM meetings WHERE id = ?", (mid,)).fetchone() == ("Planejamento",)

    cancel_dir = tmp_path / "backup-cancel"
    calls = 0

    def cancel_after_first() -> bool:
        nonlocal calls
        calls += 1
        return calls >= 2

    cancelled = backup_db(store, cancel_dir, cancelled=cancel_after_first)
    assert cancelled.cancelled is True and cancelled.files_copied == ()
    assert not list(cancel_dir.glob("*"))


def test_move_db_refuses_active_work_copies_atomically_and_keeps_old_dir(store, tmp_path):
    cfg = tmp_path / "cfg"
    dest = tmp_path / "nova-pasta"
    mid = store.create_meeting("Em curso", "teams", None, None)
    with pytest.raises(RuntimeError, match="gravação"):
        move_db(store, cfg, dest)

    store.finish_meeting(mid, 30_000)
    jid = store.jobs.enqueue(mid, JobKind.MEETING)
    with pytest.raises(RuntimeError, match="fila"):
        move_db(store, cfg, dest)
    store.jobs.request_cancel(jid)

    res = move_db(store, cfg, dest)
    assert not res.cancelled and res.meetings_count == 1
    assert bootstrap.read_db_dir(cfg) == dest.resolve()
    assert (store.base_dir / "listener.db").exists() and (dest / "listener.db").exists()
    assert leaks(ROOT / "listener/store/maintenance.py") == []


# ---------------------------------------------------------------- 3. HotkeyEditor, GlossaryEditor e PresetsPanel
def test_hotkey_editor_captures_combos_clears_and_passes_enter_through(qtbot):
    from listener.ui.settings_editors import TextEditor
    from listener.ui.settings_hotkeys import HotkeyEditor

    ed = HotkeyEditor("hotkeys.mark", "ctrl+alt+shift+m")
    qtbot.addWidget(ed.widget)
    assert isinstance(ed, TextEditor) and ed.raw() == "ctrl+alt+shift+m"
    qtbot.keyClick(ed.edit, Qt.Key.Key_K, Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
    assert ed.raw() == "ctrl+shift+k"
    qtbot.keyClick(ed.edit, Qt.Key.Key_F9)
    assert ed.raw() == "f9"
    qtbot.keyClick(ed.edit, Qt.Key.Key_Backspace)
    assert ed.raw() == ""
    ed.set_raw("ctrl+alt+shift+r")
    qtbot.keyClick(ed.edit, Qt.Key.Key_Escape)
    assert ed.raw() == ""
    ed.set_raw("ctrl+alt+shift+m")
    qtbot.keyClick(ed.edit, Qt.Key.Key_Return)
    assert ed.raw() == "ctrl+alt+shift+m"


def test_glossary_editor_formats_multiline_and_preserves_untouched_text(qtbot):
    from listener.ui.settings_editors import GlossaryEditor

    ed = GlossaryEditor("pipeline.glossary", "FIDC,  Bacen")
    qtbot.addWidget(ed.widget)
    assert ed.raw() == "FIDC,  Bacen"
    assert ed.edit.toPlainText() == "FIDC\nBacen"
    ed.edit.setPlainText("FIDC\nEBITDA, CVM\n  Bacen ; Selic ")
    assert ed.raw() == "FIDC, EBITDA, CVM, Bacen, Selic"


def test_presets_panel_creates_edits_renames_and_rejects_duplicate_name(qtbot, store):
    from listener.ui.settings_presets import PresetEditorDialog, PresetsPanel, save_preset

    store.seed_default_presets()
    panel = PresetsPanel(store)
    qtbot.addWidget(panel)
    count_before = panel.list.count()

    new_id = save_preset(store, {
        "name": "Sala Diretoria", "source_kind": "system", "source_exe": None,
        "is_in_room": True, "live_enabled": True, "live_names": False,
    })
    panel.reload(select_id=new_id)
    assert panel.list.count() == count_before + 1 and panel.selected_id() == new_id
    row = store.get_preset(new_id)
    assert row is not None and row["is_in_room"] == 1 and row["live_enabled"] == 1 and row["live_names"] == 0

    store.set_setting("warmup.last_preset_id", str(new_id))
    renamed_id = save_preset(store, {
        "name": "Sala Conselho", "source_kind": "app", "source_exe": "webex.exe",
        "is_in_room": False, "live_enabled": None, "live_names": None,
    }, existing=row)
    updated = store.get_preset(renamed_id)
    assert updated is not None and updated["name"] == "Sala Conselho" and updated["source_exe"] == "webex.exe"
    assert updated["live_enabled"] is None and store.get_setting("warmup.last_preset_id") == str(renamed_id)
    assert store.get_preset(new_id) is None if renamed_id != new_id else True

    with pytest.raises(ValueError, match="Já existe"):
        save_preset(store, {"name": "Teams", "source_kind": "app", "source_exe": "x.exe"}, existing=updated)

    dlg = PresetEditorDialog(updated)
    qtbot.addWidget(dlg)
    assert dlg.validation_error() is None and dlg.preset_data()["name"] == "Sala Conselho"
    dlg.name_edit.setText("")
    assert dlg.validation_error() is not None


# ---------------------------------------------------------------- 4. SettingsPane, SettingsDialog, tema, restaurar, DB panel
def test_settings_pane_saves_applies_theme_restores_defaults_and_reloads(qtbot, store, platform, restore_theme):
    from listener.ui.settings_min import SettingsDialog, SettingsPane

    store.providers.update_provider("gemini", api_key="AIza-keep-me")
    store.upsert_provider(HF_PROVIDER_ID, "huggingface", api_key="hf_keep_me")
    store.set_setting("pipeline.threshold", "0.72")
    store.set_setting("ui.theme", "light")

    pane = SettingsPane(store, platform)
    qtbot.addWidget(pane)
    saved_events: list[int] = []
    pane.saved.connect(lambda: saved_events.append(1))
    assert pane.nav.property(NAV_PROP) is True and "ui.theme" in pane.editors and pane.save_btn.isDefault()

    pane.select_page("Idioma e avisos")
    assert pane.stack.currentWidget() is pane.page("Idioma e avisos")
    pane.theme_combo.setCurrentIndex(pane.theme_combo.findData("dark"))
    assert pane.save() is True and len(saved_events) == 1
    assert store.get_setting("ui.theme") == "dark" and theme.tokens() is DARK and theme.current_preference() == "dark"

    pane.restore_defaults()
    assert pane.editor("pipeline.threshold").raw() == "0.6" and pane.editor("ui.theme").raw() == "system"
    assert pane.hf_token.text() == "hf_keep_me" and pane.provider_tabs.tab_by_id["gemini"].key.text() == "AIza-keep-me"
    assert pane.save() is True
    assert store.get_setting("pipeline.threshold") == "0.6" and store.get_setting("ui.theme") == "system"
    assert store.settings.provider_key(HF_PROVIDER_ID) == "hf_keep_me"
    assert store.providers.get("gemini")["api_key"] == "AIza-keep-me"

    store.set_setting("rag.top_k", "20")
    pane.reload()
    assert pane.editor("rag.top_k").raw() == "20"
    pane.shutdown()

    dlg = SettingsDialog(store, platform)
    qtbot.addWidget(dlg)
    dlg.show_page("Atalhos")
    assert dlg.stack.currentWidget() is dlg.page("Atalhos") and dlg.save_btn is dlg.pane.save_btn
    dlg.reject()


def test_settings_db_panel_runs_backup_and_move_in_background_task(qtbot, store, platform, tmp_path):
    from listener.ui.settings_min import SettingsPane

    mid = store.create_meeting("Revisão", "teams", None, None)
    store.finish_meeting(mid, 120_000)
    pane = SettingsPane(store, platform)
    qtbot.addWidget(pane)
    panel = pane.db_panel
    assert "Tamanho atual:" in panel.size_label.text() and "30 dias" in panel.projection_label.text()

    bdir = tmp_path / "ui-backup"
    assert panel.start_backup(bdir) is True
    qtbot.waitUntil(lambda: panel._task is None, timeout=5000)
    assert "Backup concluído" in panel.status_label.text() and (bdir / "listener.db").exists()

    moved: list[str] = []
    pane.db_moved.connect(moved.append)
    mdir = tmp_path / "ui-move"
    assert panel.start_move(mdir) is True
    qtbot.waitUntil(lambda: panel._task is None, timeout=5000)
    assert moved == [str(mdir.resolve())] and bootstrap.read_db_dir(platform.config_dir()) == mdir.resolve()
    assert "Reinicie o app" in panel.status_label.text() and (store.base_dir / "listener.db").exists()
    pane.shutdown()


# ---------------------------------------------------------------- 5. Assistente: app de reunião preferido (U-013)
def test_wizard_preferred_app_persists_chosen_preset_and_keeps_later_safe(qtbot, tmp_path):
    from listener.ui.wizard import FirstRunWizard
    from listener.ui.wizard_app import PreferredAppPage

    page = PreferredAppPage()
    qtbot.addWidget(page)
    assert page.selected_key() == "later"
    page.select("zoom")
    assert page.selected().source_exe == "Zoom.exe"

    wiz_skip = FirstRunWizard(FakePlatform(tmp_path / "p1"), tmp_path / "db1")
    qtbot.addWidget(wiz_skip)
    wiz_skip.setField("name", "Carlos")
    assert wiz_skip.preferred_app.selected_key() == "later"
    wiz_skip.accept()
    assert wiz_skip.store is not None
    try:
        assert wiz_skip.store.get_setting("warmup.last_preset_id") == ""
    finally:
        wiz_skip.store.close()

    wiz_teams = FirstRunWizard(FakePlatform(tmp_path / "p2"), tmp_path / "db2")
    qtbot.addWidget(wiz_teams)
    wiz_teams.setField("name", "Ana")
    wiz_teams.preferred_app.select("teams")
    wiz_teams.accept()
    assert wiz_teams.store is not None
    try:
        pid = int(wiz_teams.store.get_setting("warmup.last_preset_id"))
        preset = wiz_teams.store.get_preset(pid)
        assert preset is not None and preset["name"] == "Teams"
        assert wiz_teams.store.get_setting("warmup.last_source_kind") == "app"
        assert wiz_teams.store.get_setting("warmup.last_source_exe") == "ms-teams.exe"
    finally:
        wiz_teams.store.close()

    wiz_chrome = FirstRunWizard(FakePlatform(tmp_path / "p3"), tmp_path / "db3")
    qtbot.addWidget(wiz_chrome)
    wiz_chrome.setField("name", "Bia")
    wiz_chrome.preferred_app.select("meet_chrome")
    wiz_chrome.accept()
    assert wiz_chrome.store is not None
    try:
        assert wiz_chrome.store.get_setting("warmup.last_source_kind") == "app"
        assert wiz_chrome.store.get_setting("warmup.last_source_exe") == "chrome.exe"
    finally:
        wiz_chrome.store.close()
