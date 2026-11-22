"""F6 Onda 2 (D-120): integração da `MainWindow`, `ProfilesPage`, `SettingsPane`, `WarmupPane`, `Target.PROFILES` e tema."""
from __future__ import annotations

import pytest

from listener.model import JobKind, JobStatus, MeetingStatus, OpenTarget
from listener.store import Store


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "db")
    s.upsert_me("Eu")
    yield s
    s.close()


def test_main_window_hosts_all_four_sections_and_tray_profiles(qtbot, qapp, platform, store, monkeypatch):
    from listener.ui import controller as ctl
    from listener.ui.instance import open_target
    from listener.ui.main_window import MainWindow
    from listener.ui.profiles_page import ProfilesPage
    from listener.ui.settings_min import SettingsPane
    from listener.ui.tray import TrayIcon
    from listener.ui.warmup_pane import WarmupPane

    monkeypatch.setattr(ctl, "prewarm_audio", lambda: None)
    c = ctl.Controller(qapp, platform, store)
    c.tray = None
    try:
        win = c.open_history()
        assert isinstance(win, MainWindow)
        assert win.current_section == "history"
        assert win.page is win.section_page("history")

        c.open_profiles()
        assert win.current_section == "profiles"
        assert isinstance(win.section_page("profiles"), ProfilesPage)

        c.open_settings()
        assert win.current_section == "settings"
        assert isinstance(win.section_page("settings"), SettingsPane)

        c.open_warmup()
        assert win.current_section == "record"
        assert isinstance(win.section_page("record"), WarmupPane)

        # OpenTarget.PROFILES via instância única
        open_target(c, OpenTarget.PROFILES)
        assert win.current_section == "profiles"

        # Bandeja expõe "Perfis de voz…"
        tray = TrayIcon(c)
        try:
            assert tray.act_profiles.text() == "Perfis de voz…"
            win.show_section("history")
            tray.act_profiles.trigger()
            assert win.current_section == "profiles"
        finally:
            tray.deleteLater()
    finally:
        c.emergency_stop()


def test_controller_updates_queue_indicator_and_applies_theme_on_save(qtbot, qapp, platform, store, monkeypatch):
    from listener.ui import controller as ctl
    from listener.ui import theme

    monkeypatch.setattr(ctl, "prewarm_audio", lambda: None)
    c = ctl.Controller(qapp, platform, store)
    c.tray = None
    try:
        c.open_settings()
        win = c._history
        assert win is not None
        mid = store.create_meeting("Sprint", "sistema", None, None)
        store.finish_meeting(mid, 60_000)
        store.meetings.set_status(mid, MeetingStatus.RECORDED)
        jid = store.jobs.enqueue(mid, JobKind.MEETING)
        c._poll_queue()
        assert "pendente" in win.queue_indicator.text().lower() or "processando" in win.queue_indicator.text().lower()
        store.jobs.finish(jid, JobStatus.DONE)

        # Salvar tema escuro no SettingsPane aplica imediatamente via apply_saved_settings
        store.set_setting("ui.theme", "dark")
        from listener.ui.main_host import apply_saved_settings

        apply_saved_settings(c)
        assert theme.current_preference() == "dark"
        store.set_setting("ui.theme", "system")
        apply_saved_settings(c)
        assert theme.current_preference() == "system"
    finally:
        theme.set_preference("system", qapp)
        c.emergency_stop()


def test_open_meeting_uses_integrated_voices_tab_without_modal_review(qtbot, qapp, platform, store, monkeypatch):
    from listener.ui import controller as ctl

    monkeypatch.setattr(ctl, "prewarm_audio", lambda: None)
    c = ctl.Controller(qapp, platform, store)
    c.tray = None
    try:
        mid = store.create_meeting("Alinhamento", "sistema", None, None)
        store.finish_meeting(mid, 60_000)
        win = c.open_meeting(mid)
        assert win is not None
        assert win.on_review is None
        win.show_tab("vozes")
        assert win.tabs.currentWidget() is win.voices
    finally:
        c.emergency_stop()


def test_review_fixes_profiles_index_embed_range_and_preset_conflict(qtbot, qapp, platform, store, tmp_path, monkeypatch):
    from listener.store.maintenance import backup_db
    from listener.ui import controller as ctl
    from listener.ui.settings_presets import save_preset

    monkeypatch.setattr(ctl, "prewarm_audio", lambda: None)
    c = ctl.Controller(qapp, platform, store)
    c.tray = None
    try:
        mid = store.create_meeting("Sync", "sistema", None, None)
        store.finish_meeting(mid, 60_000)
        # 1) _profiles_edited deve enfileirar index válido ("review")
        c._profiles_edited([mid])
        jobs = store.jobs.list_jobs(limit=20)
        assert any(j["kind"] == JobKind.INDEX and int(j["meeting_id"]) == mid for j in jobs)

        # 2) EMBED_RANGE concluído não trata reunião como processada nem abre revisão
        jid = store.jobs.enqueue(mid, JobKind.EMBED_RANGE, {"person_id": 1, "channel": "R", "t0_ms": 0, "t1_ms": 1000})
        store.jobs.finish(jid, JobStatus.DONE)
        job = store.jobs.get(jid)
        assert job is not None
        c._on_job_done(job)
        assert mid not in c._reviews
        assert any("amostra de voz" in n.text.lower() for n in c.notices)

        # 3) save_preset recusa nome duplicado ao criar novo preset
        save_preset(store, {"name": "MeuPreset", "source_kind": "system"}, None)
        with pytest.raises(ValueError, match="Já existe"):
            save_preset(store, {"name": "MeuPreset", "source_kind": "system"}, None)

        # 4) backup_db remove sidecar -wal/-shm obsoleto no destino
        dest = tmp_path / "bkp"
        dest.mkdir()
        stale_wal = dest / "listener.db-wal"
        stale_wal.write_bytes(b"stale")
        res = backup_db(store, dest)
        assert not res.cancelled and not stale_wal.exists()
    finally:
        c.emergency_stop()
