"""A barra do player da reunião aberta (F5 L4), saída do `ui/player.py`, que passava de 400 linhas. F5.4 L4 (U-083): Tocar e
Pausar, -10 s e +10 s com o ícone junto do texto (o texto fica: o leitor de tela e os testes leem); o tempo em algarismos
de largura fixa (`tnum` da fonte do tema) numa coluna de largura fixa, sem empurrar o resto enquanto toca. F5.11 (U-118): a
duração da reunião antes de tocar ("00:00 / 32:10"); com `keys` (a reunião aberta, U-105), a tecla de cada botão na dica.
F6 Lote 6A (U-189): scrubber horizontal clicável com salto absoluto (`seek_to`) e botão de velocidade (1x, 1,25x, 1,5x, 2x)."""
from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, override

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QFont, QFontMetrics, QMouseEvent, QPainter, QPaintEvent
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QSizePolicy, QSlider, QStyle, QStyleOptionSlider, QWidget

from ..capture.clock import fmt_mmss
from .icons import set_icon
from .player import ERROR, PAUSED, PLAYING, SEEK_MS, STATE_TEXT, PlayerState
from .player_speed import format_speed, next_speed
from .theme import Tone, font_for, qcolor, surface_tokens, tone

if TYPE_CHECKING:
    from .player import Player

TIME_SAMPLE = "000:00 / 000:00"      # a coluna do tempo cabe reuniões de até 999 min
SPEED_SAMPLE = "1,25x"               # o rótulo mais largo das velocidades, sem empurrar a barra ao alternar
EMPTY_TIME = "--:-- / --:--"


def tabular(font: QFont) -> QFont:
    """A fonte com os algarismos de largura igual (o "1" da Segoe UI Variable é mais estreito sem o `tnum`)."""
    out = QFont(font)
    out.setFeature(QFont.Tag.fromString("tnum"), 1)
    return out


class ScrubberSlider(QSlider):
    """Slider horizontal onde clicar na trilha salta direto para a fração clicada sem brigar com o timer (U-189)."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.setMinimum(0)
        self.setMaximum(0)
        self.setSingleStep(1000)
        self.setPageStep(SEEK_MS)
        self.setTracking(True)

    def value_at_x(self, x: float) -> int:
        span = self.maximum() - self.minimum()
        if span <= 0 or self.width() <= 1:
            return self.minimum()
        opt = QStyleOptionSlider()
        self.initStyleOption(opt)
        groove = self.style().subControlRect(QStyle.ComplexControl.CC_Slider, opt, QStyle.SubControl.SC_SliderGroove, self)
        handle = self.style().subControlRect(QStyle.ComplexControl.CC_Slider, opt, QStyle.SubControl.SC_SliderHandle, self)
        left = groove.x() + handle.width() / 2.0
        avail = max(1.0, groove.width() - handle.width())
        ratio = max(0.0, min(1.0, (x - left) / avail))
        return round(self.minimum() + ratio * span)

    @override
    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.maximum() > self.minimum():
            val = self.value_at_x(event.position().x())
            self.setValue(val)
            self.setSliderDown(True)                     # QAbstractSlider já emite sliderPressed aqui
            self.sliderMoved.emit(val)
            event.accept()
            return
        super().mousePressEvent(event)

    @override
    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self.isSliderDown() and self.maximum() > self.minimum():
            val = self.value_at_x(event.position().x())
            self.setValue(val)
            self.sliderMoved.emit(val)
            event.accept()
            return
        super().mouseMoveEvent(event)

    @override
    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.isSliderDown():
            if self.maximum() > self.minimum():
                self.setValue(self.value_at_x(event.position().x()))
            self.setSliderDown(False)                    # QAbstractSlider já emite sliderReleased aqui
            event.accept()
            return
        super().mouseReleaseEvent(event)


class PlayerBar(QWidget):
    """Barra do player na reunião aberta: Tocar/Pausar, -10 s, +10 s, scrubber clicável, "mm:ss / mm:ss", velocidade e o título
    do que toca; o aviso do player numa linha discreta. Título e aviso em texto puro: um título com "<b>" não vira HTML (R7-07)."""

    def __init__(self, player: Player, meeting_id: int | None = None, *, title: Callable[[], str] | None = None,
                 start: Callable[[], int] | None = None, duration_ms: int | None = None, keys: bool = False,
                 parent: QWidget | None = None):
        super().__init__(parent)
        self.player = player
        self.meeting_id = meeting_id
        self.duration_ms = duration_ms                   # U-118: mostrada antes de tocar
        self.title_fn = title
        self.start_fn = start
        self._scrubbing = False
        self.setObjectName("playerBar")
        self._build_widgets(keys)
        self._connect_signals()
        self.show_state(player.state())

    def _build_widgets(self, keys: bool) -> None:
        self.btn_play = QPushButton("Tocar")
        self.btn_play.setToolTip("Toca a reunião a partir da fala selecionada, ou pausa e retoma" + (" (tecla Espaço)" if keys else ""))
        self.btn_back = QPushButton("-10 s")
        self.btn_back.setToolTip("Volta 10 segundos" + (" (tecla ←)" if keys else ""))
        self.btn_fwd = QPushButton("+10 s")
        self.btn_fwd.setToolTip("Avança 10 segundos" + (" (tecla →)" if keys else ""))
        set_icon(self.btn_play, "play")
        set_icon(self.btn_back, "back-10")
        set_icon(self.btn_fwd, "forward-10")
        self.scrubber = ScrubberSlider()
        self.scrubber.setObjectName("playerScrubber")
        self.scrubber.setMinimumWidth(100)
        self.scrubber.setToolTip("Clique ou arraste para saltar na reunião")
        self.time = QLabel(EMPTY_TIME)
        self.time.setObjectName("playerTime")
        self.time.setFont(tabular(font_for("body")))
        self.time.setFixedWidth(QFontMetrics(self.time.font()).horizontalAdvance(TIME_SAMPLE) + 8)
        self.time.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.btn_speed = QPushButton(format_speed(self.player.state().speed))
        self.btn_speed.setObjectName("playerSpeed")
        self.btn_speed.setToolTip("Velocidade de reprodução (1x, 1,25x, 1,5x, 2x)")
        self.btn_speed.setFixedWidth(max(56, QFontMetrics(self.btn_speed.font()).horizontalAdvance(SPEED_SAMPLE) + 24))
        self.what = QLabel("")
        self.what.setTextFormat(Qt.TextFormat.PlainText)
        tone(self.what, Tone.SECONDARY)
        self.what.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.note = QLabel("")
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        tone(self.note, Tone.WARNING)
        self.note.setWordWrap(True)
        row = QHBoxLayout(self)
        row.setContentsMargins(6, 4, 6, 4)
        for w in (self.btn_play, self.btn_back, self.btn_fwd):
            row.addWidget(w)
        row.addWidget(self.scrubber, 2)
        row.addWidget(self.time)
        row.addWidget(self.btn_speed)
        row.addWidget(self.what, 1)
        row.addWidget(self.note, 1)

    def _connect_signals(self) -> None:
        self.btn_play.clicked.connect(self.toggle)
        self.btn_back.clicked.connect(self.back)
        self.btn_fwd.clicked.connect(self.forward)
        self.btn_speed.clicked.connect(self.cycle_speed)
        self.scrubber.sliderPressed.connect(self._on_scrub_pressed)
        self.scrubber.sliderMoved.connect(self._on_scrub_moved)
        self.scrubber.sliderReleased.connect(self._on_scrub_released)
        self.player.state_changed.connect(self._on_state)
        self.player.position_changed.connect(self._on_position)

    @override
    def paintEvent(self, event: QPaintEvent) -> None:
        """A linha de cima da barra no traço do tema (F5.4: no lugar da borda da folha de estilo)."""
        p = QPainter(self)
        p.setPen(qcolor(surface_tokens(self).stroke))
        p.drawLine(0, 0, self.width(), 0)
        p.end()

    def set_duration(self, duration_ms: int | None) -> None:
        """U-118: a duração da reunião mudou (a gravação terminou com a janela aberta)."""
        self.duration_ms = duration_ms
        self.show_state(self.player.state())

    def mine(self, st: PlayerState) -> bool:
        return self.meeting_id is None or st.meeting_id == self.meeting_id

    def toggle(self) -> None:
        st = self.player.state()
        if st.active and self.mine(st):
            self.player.toggle()
        elif self.meeting_id is not None:
            self.player.play_from(self.meeting_id, self.start_fn() if self.start_fn is not None else 0,
                                  title=self.title_fn() if self.title_fn is not None else "")
        elif st.state == PAUSED:
            self.player.toggle()

    def seek(self, delta_ms: int) -> None:
        if self.mine(self.player.state()):
            self.player.seek(delta_ms)

    def seek_to(self, t_ms: int) -> None:
        """U-189: salto absoluto pelo scrubber; com outra reunião (ou nada) carregada, toca esta a partir do ponto."""
        target = max(0, int(t_ms))
        st = self.player.state()
        if self.mine(st) and (st.active or st.meeting_id is not None):
            self.player.seek_to(target)
        elif self.meeting_id is not None:
            self.player.play_from(self.meeting_id, target, title=self.title_fn() if self.title_fn is not None else "")

    def cycle_speed(self) -> float:
        """U-189: alterna a velocidade entre 1x, 1,25x, 1,5x e 2x."""
        return self.player.set_speed(next_speed(self.player.state().speed))

    def back(self) -> None:
        self.seek(-SEEK_MS)

    def forward(self) -> None:
        self.seek(SEEK_MS)

    def _on_scrub_pressed(self) -> None:
        self._scrubbing = True
        self._on_scrub_moved(self.scrubber.value())

    def _on_scrub_moved(self, value: int) -> None:
        dur = self.scrubber.maximum()
        if dur > 0:
            self.time.setText(f"{fmt_mmss(value / 1000)} / {fmt_mmss(dur / 1000)}")

    def _on_scrub_released(self) -> None:
        self._scrubbing = False
        self.seek_to(self.scrubber.value())

    def _sync_scrubber(self, t_ms: int, duration_ms: int, enabled: bool) -> None:
        if self._scrubbing:
            return
        dur = max(0, int(duration_ms))
        pos = max(0, min(dur, int(t_ms)))
        with QSignalBlocker(self.scrubber):
            self.scrubber.setEnabled(enabled and dur > 0)
            self.scrubber.setMaximum(dur)
            self.scrubber.setValue(pos)

    def _on_state(self, st: object) -> None:
        if isinstance(st, PlayerState):
            self.show_state(st)

    def _on_position(self, st: object) -> None:
        if isinstance(st, PlayerState) and self.mine(st) and st.state != ERROR and st.meeting_id is not None:
            dur = int(st.duration_ms or 0)
            if not self._scrubbing:
                self.time.setText(f"{fmt_mmss(st.t_ms / 1000)} / {fmt_mmss(dur / 1000)}")
            self._sync_scrubber(st.t_ms, dur, dur > 0)

    def show_state(self, st: PlayerState) -> None:
        mine = self.mine(st)
        playing = st.state == PLAYING and mine
        text = "Pausar" if playing else "Tocar"
        if self.btn_play.text() != text:                 # o ícone só troca com o estado (a posição chega a cada 100 ms)
            self.btn_play.setText(text)
            set_icon(self.btn_play, "pause" if playing else "play")
        speed_text = format_speed(st.speed)
        if self.btn_speed.text() != speed_text:
            self.btn_speed.setText(speed_text)
        self.btn_back.setEnabled(st.active and mine)
        self.btn_fwd.setEnabled(st.active and mine)
        if mine and st.meeting_id is not None and st.state != ERROR:
            dur = int(st.duration_ms or 0)
            if not self._scrubbing:
                self.time.setText(f"{fmt_mmss(st.t_ms / 1000)} / {fmt_mmss(dur / 1000)}")
            self._sync_scrubber(st.t_ms, dur, dur > 0)
        elif (mine and st.state == ERROR) or not self.duration_ms:
            if not self._scrubbing:
                self.time.setText(EMPTY_TIME)
            self._sync_scrubber(0, 0, False)
        else:                                            # U-118: parada (ou com outra reunião), a duração desta
            dur = int(self.duration_ms)
            if not self._scrubbing:
                self.time.setText(f"{fmt_mmss(0)} / {fmt_mmss(dur / 1000)}")
            self._sync_scrubber(0, dur, self.meeting_id is not None)
        if st.active:
            prefix = "" if mine else "outra reunião: "
            self.what.setText(f"{prefix}{STATE_TEXT[st.state]} · {st.title}" if st.title else f"{prefix}{STATE_TEXT[st.state]}")
        else:
            self.what.setText("")
        # o motivo do erro e o aviso da pausa pela gravação (R7-01) na barra da reunião que tocava; D-067: a saída que não
        # acompanhou o padrão do Windows, tocando ou pausado
        msg = st.message if st.state in (ERROR, PAUSED) and (mine or st.meeting_id is None) else ""
        self.note.setText(msg or (st.note if mine and st.active else ""))
        name = self.player.names.name(st.endpoint) if mine and st.active else ""   # F5.9 (item 10): só a dica, pelo id
        self.what.setToolTip(f"saída: {name}" if name else "")


__all__ = ["EMPTY_TIME", "SPEED_SAMPLE", "PlayerBar", "ScrubberSlider", "tabular"]
