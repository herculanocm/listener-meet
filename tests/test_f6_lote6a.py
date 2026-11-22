"""F6 Lote 6A (D-120, U-188, U-189, U-190): player com scrubber clicável e velocidade WSOLA (1x a 2x), revisão de vozes
integrada na `MeetingWindow` via `VoicesPane` (com `ReviewDialog` compatível), busca local `Ctrl+F` (`FindBar`) em todas as
abas de texto/lista e acabamento de leitura (margem da ata e transcrição sem zebra)."""
from __future__ import annotations

import threading
import time
from typing import Any

import numpy as np
import pytest

from listener.capture.audio import encode_flac
from listener.model import ClusterStatus, MeetingStatus, SummaryKind
from listener.store.actions import ActionInsert
from listener.store.segments import ClusterInsert
from listener.store.summaries import SummaryInsert
from listener.ui import player_speed as ps
from listener.ui.player import PAUSED, STOPPED, PlaybackEngine, Player, PlayRequest
from tests.fake_player import FakeOutputs
from tests.test_rag_index import _meeting, _people
from tests.test_review import _processed

pytest.importorskip("PySide6")
SR = 16000


def _audio_meeting(store: Any, seconds: int = 8, value: float = 0.4) -> int:
    mid = store.create_meeting("Velocidade", None, None, None)
    for ch in ("L", "R"):
        for idx in range(seconds // 2):
            x = np.full(SR * 2, value, np.float32)
            store.insert_chunk(mid, ch, idx, idx * 2000, len(x), SR, 0, encode_flac(x, SR))
    store.finish_meeting(mid, seconds * 1000)
    return mid


def _wait(cond: Any, timeout: float = 10.0) -> None:
    t0 = time.monotonic()
    while not cond():
        if time.monotonic() - t0 > timeout:
            raise AssertionError("tempo esgotado esperando o player")
        time.sleep(0.005)


@pytest.fixture
def platform(tmp_path, clock):
    from tests.fake_platform import FakePlatform

    return FakePlatform(tmp_path, clock=clock, r_format=(16000, 1), system_format=(16000, 1))


@pytest.fixture
def players():
    made: list[Player] = []
    yield made.append
    for p in reversed(made):
        p.shutdown()


# ---------------------------------------------------------------- U-189: player_speed (puro, CPU-only)
def test_speed_helpers_format_cycle_and_validate():
    assert ps.SPEEDS == (1.0, 1.25, 1.5, 2.0)
    assert [ps.format_speed(s) for s in ps.SPEEDS] == ["1x", "1,25x", "1,5x", "2x"]
    assert [ps.next_speed(s) for s in ps.SPEEDS] == [1.25, 1.5, 2.0, 1.0]
    assert ps.next_speed(9.9) == 1.0
    assert ps.valid_speed(1.5) == 1.5
    with pytest.raises(ValueError):
        ps.valid_speed(3.0)


def test_time_stretch_preserves_duration_pitch_dc_and_stereo():
    t = np.arange(SR, dtype=np.float32) / SR
    sine = np.sin(2.0 * np.pi * 440.0 * t).astype(np.float32)
    same = ps.time_stretch_pcm(sine, 1.0, SR)
    assert same is not sine and np.array_equal(same, sine)
    assert ps.time_stretch_pcm(np.zeros(0, np.float32), 1.5, SR).size == 0
    for speed in (1.25, 1.5, 2.0):
        out = ps.time_stretch_pcm(sine, speed, SR)
        assert out.dtype == np.float32 and out.ndim == 1
        assert abs(len(out) - round(len(sine) / speed)) <= 1
        freqs = np.fft.rfftfreq(len(out), 1.0 / SR)
        peak_hz = float(freqs[int(np.argmax(np.abs(np.fft.rfft(out))))])
        assert abs(peak_hz - 440.0) <= 12.0, (speed, peak_hz)       # tom preservado sem shift de frequência
    dc = np.full(SR, 0.4, np.float32)
    assert np.allclose(ps.time_stretch_pcm(dc, 2.0, SR), 0.4, atol=1e-3)
    stereo = np.stack([sine, dc], axis=1)
    st_out = ps.time_stretch_pcm(stereo, 1.5, SR)
    assert st_out.shape == (round(SR / 1.5), 2) and np.allclose(st_out[:, 1], 0.4, atol=1e-3)
    with pytest.raises(ValueError):
        ps.time_stretch_pcm(sine, 0.0, SR)


# ---------------------------------------------------------------- U-189: motor e barra (seek_to, set_speed, scrubber)
def test_engine_seek_to_and_speed_advance_position_at_recording_rate(store):
    mid = _audio_meeting(store, seconds=8)
    outs = FakeOutputs(rate=SR)
    eng = PlaybackEngine(store, outs)
    try:
        assert eng.set_speed(2.0) == 2.0
        assert eng.snapshot().speed == 2.0
        eng.play(PlayRequest(mid, 0, title="Velocidade"))
        _wait(lambda: not eng.alive)
        frames_2x = len(outs.opened[0].frames)
        assert abs(frames_2x - 4 * SR) <= SR // 20                  # 8 s a 2x -> ~4 s reais de saída
        # parado, mas conhece a reunião: seek_to reposiciona limpo dentro de [0, duration_ms]
        eng.seek_to(3500)
        assert eng.snapshot().state == STOPPED and eng.snapshot().t_ms == 3500
        eng.seek_to(99_999)
        assert eng.snapshot().t_ms == 8000
        # tocando a 2x: 4 blocos de 0,25 s (= 1 s real) avançam ~2 s na gravação
        permits = threading.Semaphore(0)
        outs2 = FakeOutputs(rate=SR, permits=permits)
        eng2 = PlaybackEngine(store, outs2)
        try:
            eng2.set_speed(2.0)
            eng2.play(PlayRequest(mid, 1000))
            permits.release(4)
            _wait(lambda: bool(outs2.opened) and len(outs2.opened[0].chunks) == 4)
            _wait(lambda: eng2.snapshot().t_ms >= 2900)
            assert 2900 <= eng2.snapshot().t_ms <= 3100
            _wait(lambda: outs2.opened[0].entered == 5)
            eng2.seek_to(5000)                                      # salto absoluto enquanto toca
            permits.release(1)
            _wait(lambda: "abort" in outs2.opened[0].calls and eng2.snapshot().t_ms >= 5000)
            eng2.pause()
            permits.release(1)
            _wait(lambda: eng2.snapshot().state == PAUSED)
            eng2.seek_to(2200)                                      # salto absoluto pausado
            _wait(lambda: eng2.snapshot().t_ms == 2200)
        finally:
            permits.release(1000)
            eng2.shutdown()
    finally:
        eng.shutdown()


def test_player_bar_scrubber_and_speed_button(qtbot, store, players):
    from PySide6.QtCore import QPoint, Qt

    from listener.ui.player_bar import PlayerBar

    mid = _audio_meeting(store, seconds=10)
    permits = threading.Semaphore(0)
    outs = FakeOutputs(rate=SR, permits=permits)
    player = Player(store, outs)
    players(player)
    bar = PlayerBar(player, mid, duration_ms=10_000)
    qtbot.addWidget(bar)
    bar.resize(800, 48)
    bar.show()
    try:
        assert bar.btn_speed.text() == "1x" and bar.scrubber.maximum() == 10_000 and bar.scrubber.isEnabled()
        # ciclo do botão de velocidade
        for expected_text, expected_val in (("1,25x", 1.25), ("1,5x", 1.5), ("2x", 2.0), ("1x", 1.0)):
            bar.btn_speed.click()
            assert bar.btn_speed.text() == expected_text and player.state().speed == expected_val
        # inicia reprodução e pausa para testar scrubber sem briga com o timer
        player.play_from(mid, 0, title="Velocidade")
        permits.release(2)
        _wait(lambda: bool(outs.opened) and len(outs.opened[0].chunks) == 2)
        _wait(lambda: outs.opened[0].entered == 3)
        player.pause()
        permits.release(1)
        _wait(lambda: player.state().state == PAUSED)
        player.poll()
        # durante arraste (sliderPressed), _on_position não sobrescreve o scrubber
        bar.scrubber.setValue(4000)
        bar.scrubber.sliderPressed.emit()
        bar._on_position(player.state())
        assert bar.scrubber.value() == 4000 and bar.time.text().startswith("00:04 /")
        bar.scrubber.sliderReleased.emit()
        _wait(lambda: player.state().t_ms == 4000)
        # clique direto na metade do scrubber salta perto de 5000 ms
        mid_pt = QPoint(bar.scrubber.width() // 2, bar.scrubber.height() // 2)
        qtbot.mouseClick(bar.scrubber, Qt.MouseButton.LeftButton, pos=mid_pt)
        _wait(lambda: abs(player.state().t_ms - 5000) <= 600)
    finally:
        permits.release(1000)


# ---------------------------------------------------------------- U-188: VoicesPane na MeetingWindow e ReviewDialog compatível
def test_voices_pane_inside_meeting_window_updates_transcript_header_and_review_button(qtbot, platform, store, players):
    from listener.ui.meeting import TAB_KEYS, MeetingWindow
    from listener.ui.voices_pane import VoicesPane

    mid, _items = _processed(platform, store)
    player = Player(store, FakeOutputs())
    players(player)
    win = MeetingWindow(store, mid, player=player)                  # on_review=None -> abre aba Vozes
    qtbot.addWidget(win)
    win.show()
    assert "vozes" in TAB_KEYS and isinstance(win.voices, VoicesPane)
    assert win.btn_review.isVisible() and win.btn_review.isEnabled()
    win.btn_review.click()
    assert win.tabs.currentWidget() is win.voices
    assert win.voices.list.count() == 2
    assert win.voices.create_person("Ana", "CFO")                   # confirma 1ª voz dentro da MeetingWindow
    assert any(r.name == "Ana" for r in win.transcript.model.rows)
    assert "Ana" in win.info.text()
    assert any(lane.label == "Ana" for lane in win.timeline.view.lanes)
    assert win.voices.create_person("Bia", "CTO")                   # confirma 2ª voz -> botão Revisar vai pro "⋯"
    assert not win.btn_review.isVisible() and win.act_review.isVisible() and win.act_review.isEnabled()
    win.show_tab("transcricao")
    win.act_review.trigger()
    assert win.tabs.currentWidget() is win.voices                   # "⋯" -> "Revisar falantes…" abre a aba Vozes
    win.voices.finish()
    assert store.get_meeting(mid)["status"] == MeetingStatus.REVIEWED
    assert "concluída" in win.message.text().lower()
    # com on_review externo, o callback continua sendo chamado
    called: list[int] = []
    win2 = MeetingWindow(store, mid, on_review=called.append)
    qtbot.addWidget(win2)
    win2.act_review.trigger()
    assert called == [mid]


def test_review_dialog_composes_voices_pane_and_preserves_compatibility(qtbot, platform, store):
    from listener.ui.review import ReviewDialog
    from listener.ui.voices_pane import VoicesPane

    mid, items = _processed(platform, store)
    dlg = ReviewDialog(store, mid)
    qtbot.addWidget(dlg)
    assert isinstance(dlg.voices, VoicesPane) and dlg.tabs.widget(0) is dlg.voices
    assert dlg.list is dlg.voices.list and dlg.header is dlg.voices.header and dlg.learn is dlg.voices.learn
    assert dlg.items == dlg.voices.items and dlg.current_cluster_id() == items[0].cluster_id
    assert dlg.create_person("Carla", "VP")
    assert store.segments.get_cluster(items[0].cluster_id)["status"] == ClusterStatus.CONFIRMED
    dlg.finish()
    assert store.get_meeting(mid)["status"] == MeetingStatus.REVIEWED and dlg.result() == dlg.DialogCode.Accepted


# ---------------------------------------------------------------- U-190: FindBar Ctrl+F e acabamento de leitura
def test_find_bar_searches_all_meeting_tabs_and_reading_polish(qtbot, store, players):
    from PySide6.QtCore import Qt

    from listener.ui.find_bar import find_spans, fold_text
    from listener.ui.meeting import MeetingWindow

    assert fold_text("Orçamento AÇÃO") == "orcamento acao"
    assert find_spans("Aprovar o orçamento e Orçamento final", "orcamento") == [(10, 19), (22, 31)]

    who = _people(store)
    mid, job = _meeting(store, who)
    sid = store.summaries.insert(SummaryInsert(
        mid, SummaryKind.MINUTES, "{}",
        "## Decisões\n\n- Aprovar o orçamento de 2027\n- Revisar o orçamento em março\n",
        "gemini", "m", "minutes/1.0", job, None, "pt-BR",
    ))
    store.summaries.insert(SummaryInsert(
        mid, SummaryKind.EXECUTIVE, "{}", "Resumo executivo sobre o orçamento anual.", "gemini", "m", "exec/1.0", job, None, "pt-BR",
    ))
    store.actions.insert_many([
        ActionInsert(mid, sid, "Enviar planilha do orçamento", None, who["bia"], "2026-12-01", 60_000, None, job),
        ActionInsert(mid, sid, "Agendar reunião", None, who["ana"], "2026-12-10", None, None, job),
    ])
    store.add_marker(mid, 10_000, "ponto inicial")
    store.add_marker(mid, 70_000, "revisão do orçamento")
    store.segments.insert_clusters([ClusterInsert(mid, job, "R", "SPK_X", 1000, None, None, ClusterStatus.UNNAMED)])

    win = MeetingWindow(store, mid)
    qtbot.addWidget(win)
    win.show()

    # acabamento de leitura: margem 20 px na ata e transcrição sem zebra
    ata = win.llm.text_tabs[str(SummaryKind.MINUTES)]
    assert ata.reader.document().documentMargin() == 20.0
    assert win.transcript.view.alternatingRowColors() is False

    # 1) Transcrição: busca case/accent-insensitive em shown_text e name
    win.show_tab("transcricao")
    win.open_find()
    assert win.find_bar.isVisible()
    win.find_bar.edit.setText("orcamento")
    assert win.find_bar.count_label.text().startswith("1 de ")
    first_row = win.transcript.view.currentIndex().row()
    assert "orçamento" in win.transcript.model.rows[first_row].shown_text.lower()
    win.find_bar.edit.setText("bia")                                # busca pelo nome do falante
    bia_rows = [i for i, r in enumerate(win.transcript.model.rows) if r.name == "Bia"]
    assert win.find_bar.count_label.text() == f"1 de {len(bia_rows)}"
    assert win.transcript.view.currentIndex().row() == bia_rows[0]
    win.find_bar.edit.setText("inexistente-xyz")
    assert win.find_bar.count_label.text() == "Sem resultado" and not win.find_bar.btn_next.isEnabled()

    # 2) Ata (leitura): destaca ocorrências e navega Enter / Shift+Enter
    win.show_tab("ata")
    win.find_bar.edit.setText("orcamento")
    assert win.find_bar.count_label.text() == "1 de 2" and len(ata.reader.extraSelections()) == 2
    qtbot.keyClick(win.find_bar.edit, Qt.Key.Key_Return)
    assert win.find_bar.count_label.text() == "2 de 2"
    qtbot.keyClick(win.find_bar.edit, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
    assert win.find_bar.count_label.text() == "1 de 2"

    # 3) Resumo (QTextBrowser do executivo)
    win.show_tab("resumo")
    assert win.find_bar.count_label.text() == "1 de 1"

    # 4) Ações
    win.show_tab("acoes")
    cur_action = win.llm.actions_tab.table.currentRow()
    assert win.find_bar.count_label.text() == "1 de 1" and cur_action >= 0
    assert "orçamento" in win.llm.actions_tab.table.item(cur_action, 0).text().lower()

    # 5) Marcadores
    win.show_tab("marcadores")
    assert win.find_bar.count_label.text() == "1 de 1" and win.markers.list.currentRow() == 1

    # Esc fecha a barra e limpa destaques
    qtbot.keyClick(win.find_bar.edit, Qt.Key.Key_Escape)
    assert not win.find_bar.isVisible() and ata.reader.extraSelections() == []
