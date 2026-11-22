"""F5.28 Lote 1C: popups fora da captura e dentro do monitor, U-185 (título e guarda de edição não salva), cache de
miniaturas na aba Sugestões, HtmlView e streaming incremental O(1) nos chats, U-186 ("Me situar" direto), U-187
("Direcionar" recolhido e vista "Parcial" na bandeja), payload direto do pipe JSONL e pré-import do SDK em background."""
from __future__ import annotations

import logging
from typing import Any

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QCursor, QGuiApplication, QImage

from listener.llm.registry import NetworkConfig
from listener.model import ScreenSource, ScreenStatus, SuggestMode, SummaryKind
from listener.store.captions import CaptionInsert
from listener.store.suggestions import ScreenInsert
from listener.store.summaries import SummaryInsert
from tests.test_live_partial import _ready
from tests.test_suggest_store import suggestion

pytest.importorskip("PySide6")
pytest.importorskip("pytestqt")


def _png_bytes(tmp_path: Any) -> bytes:
    path = tmp_path / "thumb.png"
    img = QImage(32, 18, QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    assert img.save(str(path))
    return path.read_bytes()


# ---------------------------------------------------------------- 1. Popups protegidos e dentro do monitor
def test_marker_and_suggest_popups_exclude_capture_and_clamp_to_screen(qtbot, platform, monkeypatch):
    from listener.ui.suggest_popup import SuggestTextPopup
    from listener.ui.widget_parts import MarkerPopup

    area = QGuiApplication.primaryScreen().availableGeometry()
    monkeypatch.setattr(QCursor, "pos", staticmethod(lambda: QPoint(area.right() + 80, area.bottom() + 80)))
    marker = MarkerPopup(42.0, platform)
    suggest = SuggestTextPopup("Objetivo", "", "meu objetivo", platform)
    for popup in (marker, suggest):
        qtbot.addWidget(popup)
        popup.show()
        qtbot.waitExposed(popup)
        assert int(popup.winId()) in platform.excluded
        assert popup.x() >= area.left() and popup.y() >= area.top()
        assert popup.x() + popup.width() <= area.right() + 1
        assert popup.y() + popup.height() <= area.bottom() + 1


# ---------------------------------------------------------------- 2. Título e guarda U-185
def test_title_tab_reload_moves_cursor_to_beginning(qtbot, store):
    from listener.ui.llm_tabs import TitleTab

    long_title = "Reunião de alinhamento trimestral de infraestrutura, custos de nuvem e segurança corporativa"
    mid = store.create_meeting(long_title, None, None, None)
    tab = TitleTab(store, mid, lambda _s: None, compact=True)
    qtbot.addWidget(tab)
    tab.reload(False)
    assert tab.title.text() == long_title and tab.title.cursorPosition() == 0


def test_text_tab_unsaved_guard_on_reload_save_discard_cancel(qtbot, store, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from listener.ui import minutes_render
    from listener.ui.minutes_view import TextTab

    mid = store.create_meeting("Comitê", None, None, None)
    store.summaries.insert(SummaryInsert(mid, SummaryKind.MINUTES, "{}", "# v1", "gemini", "m", "minutes/1.0", None, None, "pt-BR"))
    tab = TextTab(store, mid, SummaryKind.MINUTES, lambda _s: None)
    qtbot.addWidget(tab)
    tab.reload(set(), {}, "")
    assert not tab.has_unsaved_edits()
    tab.start_edit()
    assert not tab.has_unsaved_edits()                                        # aberto sem modificar ainda não dispara guarda
    tab.editor.insertPlainText(" editado")
    assert tab.editor.document().isModified() and tab.has_unsaved_edits()
    edited_text = tab.editor.toPlainText()
    store.summaries.insert(SummaryInsert(mid, SummaryKind.MINUTES, "{}", "# v2", "gemini", "m", "minutes/1.0", None, None, "pt-BR"))
    tab.reload(set(), {}, "")
    assert tab.newer

    monkeypatch.setattr(tab, "confirm_unsaved", lambda _p=None: "cancel")
    tab.load_newer()
    assert tab.edit_mode and tab.editor.toPlainText() == edited_text and tab.newer

    monkeypatch.setattr(tab, "confirm_unsaved", lambda _p=None: "save")
    tab.load_newer()
    assert not tab.edit_mode and not tab.has_unsaved_edits()
    assert store.summaries.display_text(store.summaries.current(mid, SummaryKind.MINUTES)) == edited_text

    tab.start_edit()
    tab.editor.setPlainText("# descarte")
    store.summaries.insert(SummaryInsert(mid, SummaryKind.MINUTES, "{}", "# v3", "gemini", "m", "minutes/1.0", None, None, "pt-BR"))
    tab.reload(set(), {}, "")
    monkeypatch.setattr(tab, "confirm_unsaved", lambda _p=None: "discard")
    tab.load_newer()
    assert not tab.edit_mode and tab.editor.toPlainText() == "# v3"

    # Confere os textos e padrões do QMessageBox real de `ask_unsaved_edits`
    seen: list[dict[str, Any]] = []

    def fake_exec(box: QMessageBox) -> int:
        seen.append({
            "text": box.text(),
            "buttons": [box.button(b).text() for b in (QMessageBox.StandardButton.Save, QMessageBox.StandardButton.Discard,
                                                       QMessageBox.StandardButton.Cancel)],
            "default": box.defaultButton().text(),
            "escape": box.escapeButton().text(),
        })
        return 0

    monkeypatch.setattr(QMessageBox, "exec", fake_exec)
    assert minutes_render.ask_unsaved_edits(tab) == "cancel"
    assert seen == [{"text": "Há alterações não salvas.", "buttons": ["Salvar", "Descartar", "Cancelar"],
                     "default": "Salvar", "escape": "Cancelar"}]


def test_meeting_window_close_guards_unsaved_edits_and_shutdown_never_prompts(qtbot, store, monkeypatch):
    from listener.ui.meeting import MeetingWindow

    mid = store.create_meeting("Comitê", None, None, None)
    store.summaries.insert(SummaryInsert(mid, SummaryKind.MINUTES, "{}", "# v1", "gemini", "m", "minutes/1.0", None, None, "pt-BR"))
    win = MeetingWindow(store, mid)
    qtbot.addWidget(win)
    win.show()
    tab = win.llm.text_tabs[str(SummaryKind.MINUTES)]
    tab.start_edit()
    tab.editor.setPlainText("# edição pendente")

    calls: list[str] = []

    def pick(answer: str) -> Any:
        def _fn(_p: Any = None) -> str:
            calls.append(answer)
            return answer
        return _fn

    monkeypatch.setattr(tab, "confirm_unsaved", pick("cancel"))
    win.close()
    assert calls == ["cancel"] and win.isVisible() and tab.editor.toPlainText() == "# edição pendente"

    calls.clear()
    monkeypatch.setattr(tab, "confirm_unsaved", pick("save"))
    win.close()
    assert calls == ["save"] and not win.isVisible()
    assert store.summaries.display_text(store.summaries.current(mid, SummaryKind.MINUTES)) == "# edição pendente"

    win2 = MeetingWindow(store, mid)
    qtbot.addWidget(win2)
    win2.show()
    tab2 = win2.llm.text_tabs[str(SummaryKind.MINUTES)]
    tab2.start_edit()
    tab2.editor.setPlainText("# edição na saída")
    calls.clear()
    monkeypatch.setattr(tab2, "confirm_unsaved", pick("cancel"))
    win2.shutdown()                                                           # saída do app: NUNCA abre modal nem no close()
    assert win2.close() is True and calls == []


# ---------------------------------------------------------------- 3. Cache de miniaturas na aba Sugestões
def test_suggestions_tab_reload_caches_thumbs_and_fetches_only_missing(qtbot, store, tmp_path, monkeypatch):
    from listener.ui.meeting_suggestions import SuggestionsTab

    mid = store.create_meeting("Orçamento", None, None, None)
    sid1, _ = suggestion(store, mid, 60_000)
    png = _png_bytes(tmp_path)
    store.suggestions.insert_screen(
        ScreenInsert(sid1, ScreenStatus.SENT, ScreenSource.WINDOW, "janela", 960, 540, 12_000, 0, png, None)
    )
    fetched: list[list[int]] = []
    real_thumbs = store.suggestions.screen_thumbs

    def spy_thumbs(ids: Any) -> dict[int, bytes]:
        fetched.append([int(i) for i in ids])
        return real_thumbs(ids)

    monkeypatch.setattr(store.suggestions, "screen_thumbs", spy_thumbs)
    tab = SuggestionsTab(store, mid)
    qtbot.addWidget(tab)
    assert fetched == [[sid1]] and sid1 in tab.icons and not tab.tree.topLevelItem(0).icon(0).isNull()

    tab.reload()                                                              # já em cache: não relê BLOB nenhum
    assert fetched == [[sid1]]

    sid2, _ = suggestion(store, mid, 120_000)
    store.suggestions.insert_screen(
        ScreenInsert(sid2, ScreenStatus.SENT, ScreenSource.MONITOR, "monitor 1", 960, 540, 12_000, 0, png, None)
    )
    tab.reload()                                                              # lê só o novo `sid2`
    assert fetched == [[sid1], [sid2]] and {sid1, sid2} <= set(tab.icons)


# ---------------------------------------------------------------- 4. HtmlView e streaming O(1) nos chats
def test_chat_panel_uses_html_view_and_streams_incrementally_preserving_scroll(qtbot, store, monkeypatch):
    from listener.ui import chat as chat_ui
    from listener.ui.components import HtmlView

    mid = store.create_meeting("Sprint", None, None, None)
    for i in range(25):
        store.chat.add(mid, "user", f"Pergunta antiga {i} " + "texto " * 10)
        store.chat.add(mid, "assistant", f"Resposta antiga {i} " + "detalhe " * 10, "gemini", "m", [])
    panel = chat_ui.ChatPanel(store, mid)
    qtbot.addWidget(panel)
    panel.resize(420, 220)
    panel.show()
    assert isinstance(panel.view, HtmlView)

    monkeypatch.setattr(chat_ui, "run_stream", lambda *a, **k: object())      # segura em voo para testar os pedaços
    html_calls = 0
    real_set_html = panel.view.setHtml

    def spy_set_html(text: str) -> None:
        nonlocal html_calls
        html_calls += 1
        real_set_html(text)

    monkeypatch.setattr(panel.view, "setHtml", spy_set_html)
    panel.question.setText("Qual foi a decisão?")
    panel.ask()
    assert html_calls == 1 and panel.view.toPlainText().rstrip().endswith("Resposta: …")

    bar = panel.view.verticalScrollBar()
    qtbot.waitUntil(lambda: bar.maximum() > 20, timeout=2000)
    bar.setValue(0)                                                           # usuário subiu para ler
    for piece in ("Decidiram ", "aprovar ", "o orçamento\ncom meta."):
        panel._on_chunk(piece)
    assert html_calls == 1                                                    # O(1): zero setHtml durante o streaming
    plain = panel.view.toPlainText()
    assert "Resposta: Decidiram aprovar o orçamento\ncom meta." in plain and "Resposta: …" not in plain
    assert bar.value() == 0                                                   # não roubou a rolagem de quem subiu

    bar.setValue(bar.maximum())                                               # voltou ao fim: acompanha novos pedaços
    panel._on_chunk("\nLinha final " * 6)
    assert bar.value() == bar.maximum() and html_calls == 1
    panel.task = None


def test_history_ask_streams_incrementally_without_stealing_scroll(qtbot, store, monkeypatch):
    from listener.ui import history_ask
    from listener.ui.history import HistoryPage

    _ready(store)
    tid = store.chat.create_thread("Histórico")
    for i in range(25):
        store.chat.add(None, "user", f"Pergunta {i} " + "texto " * 10, thread_id=tid)
        store.chat.add(None, "assistant", f"Resposta {i} " + "detalhe " * 10, "gemini", "m", [], thread_id=tid)
    page = HistoryPage(store)
    qtbot.addWidget(page)
    page.resize(520, 260)
    page.show()
    page.tabs.setCurrentIndex(2)
    page.thread_id = tid
    page._render_thread()
    try:
        dummy_task = type("T", (), {"finished": type("S", (), {"connect": lambda *_a: None})(), "cancel": lambda self: None})()
        monkeypatch.setattr(history_ask, "run_stream", lambda *a, **k: dummy_task)
        html_calls = 0
        real_set_html = page.chat_view.setHtml

        def spy_set_html(text: str) -> None:
            nonlocal html_calls
            html_calls += 1
            real_set_html(text)

        monkeypatch.setattr(page.chat_view, "setHtml", spy_set_html)
        page.question.setText("Resumo?")
        page.ask()
        assert html_calls == 1 and page.chat_view.toPlainText().rstrip().endswith("Resposta: …")
        bar = page.chat_view.verticalScrollBar()
        qtbot.waitUntil(lambda: bar.maximum() > 20, timeout=2000)
        bar.setValue(0)
        page._on_chunk("Parte 1. ")
        page._on_chunk("Parte 2.")
        assert html_calls == 1 and bar.value() == 0
        assert "Resposta: Parte 1. Parte 2." in page.chat_view.toPlainText()
        page.chat_task = None
        page._tasks.discard(dummy_task)
    finally:
        page.shutdown()


# ---------------------------------------------------------------- 5A. U-186 ("Me situar" direto)
def test_u186_quick_menu_on_tray_and_widget_triggers_orient_directly(qtbot, store, platform, monkeypatch):
    from listener.ui.caption_tray import CaptionTray
    from listener.ui.suggest_host import SuggestHost
    from listener.ui.suggest_menu import SUGGEST_ORIENT_LABEL, SUGGEST_SPEAK_LABEL
    from listener.ui.widget import RecordingWidget

    monkeypatch.setenv("LISTENER_LLM", "fake")
    _ready(store)
    mid = store.create_meeting("Alinhamento", None, None, None)
    widget = RecordingWidget(captions_button=True, platform=platform)
    qtbot.addWidget(widget)
    tray = CaptionTray(store, mid, platform=platform)
    qtbot.addWidget(tray)
    tray.show()
    host = SuggestHost(store, platform, widget, tray, mid, active=True, live_state="live", elapsed=lambda: 30.0,
                       on_notice=lambda _m: None)
    asked: list[SuggestMode] = []

    def fake_request(mode: Any = None, screen: Any = None) -> str:
        asked.append(mode)
        return "pedindo…"

    monkeypatch.setattr(host, "request", fake_request)

    menu_t = tray._open_suggest_menu()
    assert menu_t is not None and [a.text() for a in menu_t.actions()] == [SUGGEST_SPEAK_LABEL, SUGGEST_ORIENT_LABEL]
    assert int(menu_t.winId()) in platform.excluded
    menu_t.actions()[1].trigger()
    menu_t.close()
    assert asked == [SuggestMode.ORIENT]

    menu_w = widget._open_suggest_menu()
    assert menu_w is not None and [a.text() for a in menu_w.actions()] == [SUGGEST_SPEAK_LABEL, SUGGEST_ORIENT_LABEL]
    assert int(menu_w.winId()) in platform.excluded
    menu_w.actions()[0].trigger()
    menu_w.close()
    assert asked == [SuggestMode.ORIENT, SuggestMode.SPEAK]

    host.request_orient()                                                     # método pronto para o menu da bandeja na Onda 2
    assert asked == [SuggestMode.ORIENT, SuggestMode.SPEAK, SuggestMode.ORIENT]
    host.teardown()


# ---------------------------------------------------------------- 5B. U-187 ("Direcionar" e "Legendas | Parcial")
def test_u187_steer_collapsible_summary_and_caption_tray_partial_view(qtbot, store, platform):
    import json

    from listener.ui.caption_tray import CaptionTray
    from listener.ui.suggest_card import SuggestCard

    card = SuggestCard()
    qtbot.addWidget(card)
    card.show()
    assert not card.steer.is_open() and card.steer.header.text() == "Direcionar"
    assert not card.steer_summary.isVisibleTo(card)
    card.set_nudge("mais curta")
    card.set_goal("fechar orçamento")
    assert card.steer_summary.isVisibleTo(card)
    assert card.steer_summary.full_text == "mais curta · Objetivo: fechar orçamento"
    assert "fechar orçamento" not in card.steer_summary.toolTip()             # D-095: dica fora da captura nunca vaza o texto
    card.steer.header.click()
    assert card.steer.is_open() and not card.steer_summary.isVisibleTo(card) and card.btn_goal.isVisibleTo(card)

    mid = store.create_meeting("Diretoria", None, None, None)
    tray_off = CaptionTray(store, mid, platform=platform)
    qtbot.addWidget(tray_off)
    tray_off.show()
    assert not tray_off.view_bar.isVisibleTo(tray_off)

    store.summaries.insert(SummaryInsert(
        mid, SummaryKind.PARTIAL, json.dumps({"summary": "Resumo parcial seguro.", "decisions": [], "actions": []}),
        "Resumo parcial seguro.", "gemini", "m", "partial/2.0", None, None, "pt-BR", t_until_ms=60_000,
    ))
    tray_on = CaptionTray(store, mid, platform=platform)
    qtbot.addWidget(tray_on)
    tray_on.show()
    assert tray_on.excluded is True and tray_on.view_bar.isVisibleTo(tray_on)
    assert tray_on.chat.isVisibleTo(tray_on) and not tray_on.partial.isVisibleTo(tray_on)
    tray_on.btn_view_partial.click()
    assert tray_on.view_mode == "partial" and tray_on.partial.isVisibleTo(tray_on) and not tray_on.chat.isVisibleTo(tray_on)
    assert "Resumo parcial seguro." in tray_on.partial.view.toPlainText()
    tray_on.btn_view_captions.click()
    assert tray_on.view_mode == "captions" and tray_on.chat.isVisibleTo(tray_on)


# ---------------------------------------------------------------- 5C. Payload direto do pipe JSONL
def test_pipe_payload_feeds_tray_and_live_window_without_sqlite_select_and_dedups(qtbot, store, platform, monkeypatch):
    from listener.ui.caption_tray import CaptionTray
    from listener.ui.live import LiveWindow

    mid = store.create_meeting("Pipe", None, None, None)
    tray = CaptionTray(store, mid, platform=platform)
    qtbot.addWidget(tray)
    tray.show()
    tray.load_new()
    win = LiveWindow(store, mid)
    qtbot.addWidget(win)
    win.show()

    selects = 0
    real_list = store.captions.list_for_meeting

    def spy_list(*a: Any, **k: Any) -> Any:
        nonlocal selects
        selects += 1
        return real_list(*a, **k)

    monkeypatch.setattr(store.captions, "list_for_meeting", spy_list)
    cid = store.captions.insert(CaptionInsert(mid, "R", 2000, 5000, "fala pelo pipe", None, "Ana — CFO", 0.9, "fake:small", 300))
    msg = {"type": "caption", "id": cid, "channel": "R", "t_start_ms": 2000, "t_end_ms": 5000, "text": "fala pelo pipe",
           "person_id": None, "label": "Ana — CFO", "confidence": 0.9, "latency_ms": 300}
    tray.on_caption(msg)
    win.on_caption(msg)
    assert selects == 0 and tray.chat.list.count() == 1 and win.list.count() == 1
    assert "fala pelo pipe" in tray.chat.list.item(0).text() and "fala pelo pipe" in win.list.item(0).text()

    # Recolhe a bandeja, grava outra legenda e restaura: `load_new()` busca o que faltou sem duplicar a 1ª
    tray.set_collapsed(True)
    cid2 = store.captions.insert(CaptionInsert(mid, "L", 8000, 10000, "fala recolhida", None, None, None, "fake:small", 200))
    tray.on_caption({"type": "caption", "id": cid2, "channel": "L", "t_start_ms": 8000, "text": "fala recolhida"})
    assert tray.stale and selects == 0
    tray.restore()
    assert selects == 1 and tray.chat.list.count() == 2 and not tray.stale


# ---------------------------------------------------------------- 5D. Pré-import do SDK em background
def test_suggest_host_prewarm_imports_only_active_sdk_and_logs_errors_only_in_debug(qtbot, store, platform, monkeypatch, caplog):
    import importlib

    from listener.llm import adapters_common, registry
    from listener.ui import suggest_host, suggest_steer
    from listener.ui.caption_tray import CaptionTray
    from listener.ui.widget import RecordingWidget

    imported: list[str] = []
    ssl_calls: list[str] = []

    def fake_prepare(_net: Any) -> bool:
        ssl_calls.append("prepare")
        return True

    def fake_ssl_ctx(_net: Any) -> object:
        ssl_calls.append("ctx")
        return object()

    def fake_import(name: str, *_a: Any, **_k: Any) -> object:
        imported.append(name)
        return object()

    monkeypatch.setattr(registry, "fake_requested", lambda: False)
    monkeypatch.setattr(registry, "prepare_ssl", fake_prepare)
    monkeypatch.setattr(adapters_common, "shared_ssl_context", fake_ssl_ctx)
    monkeypatch.setattr(importlib, "import_module", fake_import)

    assert suggest_steer.prewarm_sdk("anthropic", NetworkConfig()) is True
    assert ssl_calls == ["prepare", "ctx"]
    assert imported == ["listener.llm.anthropic", "anthropic"]
    assert "openai" not in imported and "google.genai" not in imported

    # Falha no pré-import vai só para DEBUG
    def boom(_name: str, *_a: Any, **_k: Any) -> Any:
        raise ImportError("sdk ausente")

    monkeypatch.setattr(importlib, "import_module", boom)
    with caplog.at_level(logging.DEBUG, logger="listener.ui.suggest"):
        assert suggest_steer.prewarm_sdk("anthropic", NetworkConfig()) is False
    assert any(r.levelno == logging.DEBUG and "pré-import" in r.message for r in caplog.records)
    assert not any(r.levelno >= logging.WARNING for r in caplog.records)

    # SuggestHost dispara em background só com sugestões ou parcial ligados e provedor com chave
    ran: list[str] = []

    def fake_prewarm(kind: str, _net: Any) -> bool:
        ran.append(kind)
        return True

    monkeypatch.setattr(suggest_host, "prewarm_sdk", fake_prewarm)
    mid = store.create_meeting("Prewarm", None, None, None)
    widget = RecordingWidget(captions_button=True, platform=platform)
    tray = CaptionTray(store, mid, platform=platform, partial_enabled=False)
    qtbot.addWidget(widget)
    qtbot.addWidget(tray)

    # Sem chave: não dispara
    h0 = suggest_host.SuggestHost(store, platform, widget, tray, mid, active=True, live_state="live", elapsed=lambda: 1.0,
                                  on_notice=lambda _m: None)
    assert h0.prewarm_task is None and ran == []
    h0.teardown()

    # Com chave, mas sugestões e parcial desligados: não dispara
    _ready(store)
    h1 = suggest_host.SuggestHost(store, platform, widget, tray, mid, active=False, live_state="live", elapsed=lambda: 1.0,
                                  on_notice=lambda _m: None, partial_active=False)
    assert h1.prewarm_task is None and ran == []
    h1.teardown()

    # Com chave e parcial ativo (mesmo com sugestões desligadas): dispara
    h2 = suggest_host.SuggestHost(store, platform, widget, tray, mid, active=False, live_state="live", elapsed=lambda: 1.0,
                                  on_notice=lambda _m: None, partial_active=True)
    assert h2.prewarm_task is not None
    qtbot.waitUntil(lambda: h2.prewarm_task is None, timeout=3000)
    assert ran == ["gemini"]
    h2.teardown()
