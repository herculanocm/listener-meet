"""Peças do widget de gravação (F5.4 L2), separadas de `ui/widget.py` para os dois ficarem abaixo de 400 linhas: a hora
(mm:ss e, passando de 1 h, h:mm:ss; U-062), o atalho escrito como o Windows o escreve (U-061), a linha cortada com o texto
inteiro na dica (a legenda do F4 e o alerta da F5.3), o rótulo de ícone e o popup do marcador (U-068: no tema, com o ícone
do marcador e a hora em nota, sobre o cartão com borda e cantos de 8 px). `ui/widget.py` as reexporta.
F5.7 (L3): as preferências do widget no banco (posição, tamanho e os atalhos das dicas), que saíram do `ui/controller.py`
para ele não crescer."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast, override

from PySide6.QtCore import QPoint, QRect, QRectF, Qt, Signal, SignalInstance
from PySide6.QtGui import QCursor, QFontMetrics, QGuiApplication, QMouseEvent, QPainter, QPaintEvent, QPen, QResizeEvent, QShowEvent
from PySide6.QtWidgets import QAbstractButton, QDialog, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QSizePolicy, QWidget

from ..capture.clock import fmt_mmss
from ..log import get_logger
from ..model import MIC_YOU, OUTPUT_YOU, Health
from .common import clamp_to_screens
from .icons import set_icon
from .theme import Tone, note, qcolor, surface_tokens

if TYPE_CHECKING:
    from ..platform.base import Platform
    from ..store import Store

log = get_logger("ui.widget")
DEFAULT_SIZE = (320, 96)
CLICK_SLOP_PX = 6
ICON_PX = 16
CHANNEL_NAMES = {"L": MIC_YOU, "R": OUTPUT_YOU}       # U-106 (F5.11): no widget, só os ícones; o nome na dica
CHANNEL_ICONS = {"L": "mic", "R": "speaker"}
# U-062: o ícone do canal muda de forma com o estado (o silêncio curto, WARN, só muda a cor: o medidor vazio já diz)
HEALTH_ICONS: dict[str, dict[str, str]] = {
    "L": {Health.ALERT: "mic-off", Health.MUTED: "mic-off", Health.PAUSED: "pause", Health.LOST: "error"},
    "R": {Health.ALERT: "warning", Health.PAUSED: "pause", Health.LOST: "error"},
}


# F5.20 (A-12): as dicas dos botões do widget, aqui para o `ui/widget.py` ficar abaixo de 400 linhas (o atalho entra junto)
BUTTON_TIPS = {"pause": "Pausar / retomar a gravação", "mark": "Marcador com nota", "mute": "Mudo global: muta o microfone no sistema",
               "devices": "Dispositivos: trocar o microfone e a saída gravada sem parar", "stop": "Parar e salvar",
               "cancel": "Descartar a gravação: pergunta antes", "suggest": "Sugerir o que falar agora"}
CAPTIONS_TIP = {True: "Legendas: esconder a bandeja", False: "Legendas: mostrar a bandeja"}   # F5.17 (pergunta 6)


def apply_suggest_state(button: QAbstractButton, visible: bool, enabled: bool, tip: str, hint: bool) -> None:
    """F5.20 (U-153, U-160): o botão "Sugerir" do widget e da bandeja: escondido sem as sugestões nesta gravação, apagado com o
    motivo na dica e a lâmpada no destaque enquanto falaram o seu nome."""
    button.setVisible(visible)
    button.setEnabled(enabled)
    button.setToolTip(tip)
    set_icon(button, "lightbulb", Tone.ACCENT if hint else Tone.TEXT, 20)
    button.setAccessibleDescription("falaram com você" if hint else "")


# selo por estado do ao vivo (`Controller.live_status`): texto e tom; os estados fora daqui escondem o selo (no widget e,
# F5.17, na bandeja de legendas)
LIVE_BADGES: dict[str, tuple[str, Tone]] = {
    "starting": ("ao vivo", Tone.NEUTRAL), "restarting": ("ao vivo", Tone.NEUTRAL), "live": ("ao vivo", Tone.SUCCESS),
    "degraded": ("legenda atrasada", Tone.WARNING), "skipping": ("legenda atrasada", Tone.WARNING),
    "crashed": ("ao vivo parou", Tone.DANGER)}


def health_icon(channel: str, health: str) -> str:
    """O ícone do canal no estado dele (U-062)."""
    return HEALTH_ICONS[channel].get(health, CHANNEL_ICONS[channel])


def _screen_rects() -> list[tuple[int, int, int, int]]:
    """A área livre de cada monitor presente (x, y, largura, altura)."""
    out = []
    for s in QGuiApplication.screens():
        g = s.availableGeometry()
        out.append((g.x(), g.y(), g.width(), g.height()))
    return out


def initial_pos(pos: QPoint | None, width: int, height: int) -> QPoint:
    """A posição salva do widget, presa a um monitor existente (F1.1 A9); sem ela, ou fora dos monitores, o canto inferior
    direito da tela principal."""
    if pos is not None:
        clamped = clamp_to_screens(pos.x(), pos.y(), width, height, _screen_rects())
        if clamped is not None:
            return QPoint(*clamped)
        log.info("posição salva do widget fora dos monitores atuais; voltando ao canto padrão")
    screen = QGuiApplication.primaryScreen().availableGeometry()
    return QPoint(screen.right() - width - 16, screen.bottom() - height - 16)


def place_popup(popup: QWidget, pos: QPoint | None = None) -> QPoint:
    """F5.28: posiciona um popup junto ao cursor (ou `pos`) dentro da área livre dos monitores (`clamp_to_screens`), para
    nunca abrir cortado na borda direita ou inferior."""
    popup.adjustSize()
    hint = popup.sizeHint()
    w, h = max(popup.width(), hint.width()), max(popup.height(), hint.height())
    origin = pos if pos is not None else QCursor.pos()
    x, y = origin.x() - 20, origin.y() - 20
    screens = _screen_rects()
    clamped = clamp_to_screens(x, y, w, h, screens)
    if clamped is None and screens:
        sx, sy, sw, sh = screens[0]
        clamped = (int(min(max(x, sx), sx + sw - w)), int(min(max(y, sy), sy + sh - h)))
    target = QPoint(*clamped) if clamped is not None else QPoint(x, y)
    popup.move(target)
    return target


def wrap_elided(text: str, fm: QFontMetrics, width: int, lines: int, middle: bool = False) -> str:
    """U-116 (A-33): o texto em até `lines` linhas na largura; o que não cabe sai do fim, palavra a palavra, com reticências.
    F5.11: `middle` corta no meio (o nome de um aparelho: o começo e o fim à vista, como no `ElidedCombo`)."""
    box, flags, limit = QRect(0, 0, width, 10_000), int(Qt.TextFlag.TextWordWrap), lines * fm.lineSpacing()
    if fm.boundingRect(box, flags, text).height() <= limit:
        return text
    if middle:
        for room in range(width * lines, 0, -max(4, fm.averageCharWidth())):
            shown = fm.elidedText(text, Qt.TextElideMode.ElideMiddle, room)
            if fm.boundingRect(box, flags, shown).height() <= limit:
                return shown
    words = text.split()
    while len(words) > 1 and fm.boundingRect(box, flags, " ".join(words) + "…").height() > limit:
        words.pop()
    return fm.elidedText(" ".join(words) + "…", Qt.TextElideMode.ElideRight, width * lines)


def confirm_discard(parent: QWidget | None) -> bool:
    """U-107 (F5.11): a confirmação de descartar a gravação diz "Descartar" e "Continuar gravando", e o Enter fica com o
    "Continuar gravando" (D-076: sem padrão, a caixa do Qt atendia o Enter com o "Sim" e apagava). True = descartar."""
    box = QMessageBox(QMessageBox.Icon.Question, "Descartar gravação", "Descartar esta gravação? Isso apaga o áudio gravado até "
                      "agora.", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, parent)
    discard = box.button(QMessageBox.StandardButton.Yes)
    discard.setText("Descartar")
    box.button(QMessageBox.StandardButton.No).setText("Continuar gravando")
    box.setDefaultButton(QMessageBox.StandardButton.No)
    try:
        box.exec()
        return box.clickedButton() is discard
    finally:
        box.deleteLater()


def caption_text(label: str | None, text: str) -> str:
    """"Ana — CFO: texto"; sem rótulo (nomes desligados), só o texto."""
    text = " ".join(str(text or "").split())
    return f"{label}: {text}" if label else text


def clock_text(seconds: float) -> str:
    """U-062: mm:ss na primeira hora e h:mm:ss depois ("1:02:03")."""
    total = max(0, int(seconds))
    return fmt_mmss(total) if total < 3600 else f"{total // 3600}:{total // 60 % 60:02d}:{total % 60:02d}"


def shortcut_text(combo: str) -> str:
    """"ctrl+alt+shift+p" como o Windows escreve: "Ctrl+Alt+Shift+P"."""
    return "+".join(part.strip().capitalize() for part in combo.split("+") if part.strip())


class ElidedLabel(QLabel):
    """Uma linha cortada com reticências na largura disponível (não alarga o widget), o texto inteiro no tooltip (a legenda
    do F4 e, F5.3, a linha de alerta com o nome de um aparelho). Em texto puro (revisão da F5.4): um nome de aparelho ou uma
    legenda com "<b>" aparece como foi escrito, sem virar texto formatado. F5.11 (U-116, A-33): `lines` > 1 quebra a linha
    e corta só o que não cabe nelas (o alerta do widget, em até duas)."""

    def __init__(self, parent: QWidget | None = None, lines: int = 1):
        super().__init__(parent)
        self.full_text = ""
        self.lines = lines
        self.middle = False
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setWordWrap(lines > 1)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

    def set_full_text(self, text: str, tip: str = "", middle: bool = False) -> None:
        self.full_text, self.middle = text, middle
        self.setToolTip(tip or text)
        self._elide()

    def _elide(self) -> None:
        width = max(20, self.width())
        if self.lines == 1:
            self.setText(self.fontMetrics().elidedText(self.full_text, Qt.TextElideMode.ElideRight, width))
        else:
            self.setText(wrap_elided(self.full_text, self.fontMetrics(), width, self.lines, self.middle))

    @override
    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._elide()


class CaptionLine(ElidedLabel):
    """A última legenda numa linha, cortada como a `ElidedLabel`; um clique sem arrastar emite `clicked` (o arrasto do
    widget começa fora da linha)."""
    clicked = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._press: QPoint | None = None
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    @override
    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._press = event.position().toPoint()
        event.accept()

    @override
    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        press, self._press = self._press, None
        if press is not None and (event.position().toPoint() - press).manhattanLength() < CLICK_SLOP_PX:
            self.clicked.emit()
        event.accept()


def icon_label(name: str, value: Tone) -> QLabel:
    label = QLabel()
    label.setFixedSize(ICON_PX, ICON_PX)
    set_icon(label, name, value, ICON_PX)
    return label


def hbox(first: QWidget | None, spacing: int) -> QHBoxLayout:
    """Uma linha sem margens, com o primeiro widget já posto."""
    line = QHBoxLayout()
    line.setContentsMargins(0, 0, 0, 0)
    line.setSpacing(spacing)
    if first is not None:
        line.addWidget(first)
    return line


def channel_letter(text: str, height: int) -> QLabel:
    """A letra do canal (L ou R) ao lado do ícone dele, em nota."""
    label = QLabel(text)
    note(label)
    label.setFixedHeight(height)
    return label


class MarkerPopup(QDialog):
    """Popup junto ao cursor: Enter salva a nota, Esc cancela (U-003). Pede o foco à plataforma ao abrir (A10). F5.4 L2
    (U-068): no tema, com o ícone do marcador e a hora em nota, sobre o cartão com borda e cantos de 8 px."""

    def __init__(self, t_rel: float, platform: Platform | None = None, parent: QWidget | None = None):
        super().__init__(parent, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.platform = platform
        self.edit = QLineEdit()
        self.edit.setPlaceholderText("nota do marcador (Enter salva, Esc cancela)")
        self.edit.setMinimumWidth(320)
        self.edit.returnPressed.connect(self.accept)
        self.time = QLabel(f"[{clock_text(t_rel)}]")
        note(self.time)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 8, 8, 8)
        lay.setSpacing(8)
        lay.addWidget(icon_label("flag", Tone.ACCENT))
        lay.addWidget(self.time)
        lay.addWidget(self.edit)
        place_popup(self)

    @override
    def paintEvent(self, event: QPaintEvent) -> None:
        t = surface_tokens(self)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(qcolor(t.stroke_strong), 1))
        p.setBrush(qcolor(t.card))
        radius = t.metrics.radius_card
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)
        p.end()

    @override
    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if self.platform is not None:
            try:
                excluded = self.platform.exclude_from_capture(int(self.winId()))
                front = self.platform.bring_to_front(int(self.winId()))
                log.debug("popup do marcador: fora da captura %s, à frente %s", excluded, front)
            except Exception as e:
                log.debug("popup do marcador: %s", e)
        self.raise_()
        self.activateWindow()
        self.edit.setFocus()

    def note(self) -> str:
        return self.edit.text().strip()



class DragMixin:
    """O arrasto do widget de gravação (saiu do `ui/widget.py`, F5.27, para ele seguir abaixo de 400 linhas): o botão esquerdo
    arrasta, soltar emite `moved` com a posição nova e o duplo clique abre as Configurações (`settings_requested`)."""
    _drag_offset: QPoint | None
    moved: SignalInstance
    settings_requested: SignalInstance

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - cast("QWidget", self).frameGeometry().topLeft()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            cast("QWidget", self).move(event.globalPosition().toPoint() - self._drag_offset)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._drag_offset is not None:
            self._drag_offset = None
            self.moved.emit(cast("QWidget", self).pos())

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        self.settings_requested.emit()

# ---------------------------------------------------------------- preferências no banco (F5.7: saíram do controlador)
def save_widget_pos(store: Store, pos: QPoint) -> None:
    store.set_setting("ui.widget_pos", f"{pos.x()},{pos.y()}")


def saved_widget_pos(store: Store) -> QPoint | None:
    try:
        x, y = (int(v) for v in store.get_setting("ui.widget_pos").split(","))
    except ValueError:
        return None
    return QPoint(x, y)


def saved_widget_size(store: Store) -> tuple[int, int]:
    raw = store.get_setting("ui.widget_size") or "320x96"
    try:
        w, h = (int(v) for v in raw.lower().split("x"))
    except ValueError:
        return DEFAULT_SIZE
    return (w, h)


def widget_prefs(store: Store) -> dict[str, Any]:
    """O tamanho, a posição e (F5.4 L2, U-061) os atalhos globais das ações do widget, para a dica dos botões."""
    shortcuts = {name: store.get_setting(f"hotkeys.{name}") or "" for name in ("pause", "mark", "mute", "stop", "suggest")}   # F5.20
    return {"size": saved_widget_size(store), "pos": saved_widget_pos(store), "shortcuts": shortcuts}


__all__ = ["BUTTON_TIPS", "CAPTIONS_TIP", "CHANNEL_ICONS", "CHANNEL_NAMES", "CLICK_SLOP_PX", "HEALTH_ICONS", "ICON_PX", "LIVE_BADGES",
           "CaptionLine", "DragMixin", "ElidedLabel", "MarkerPopup", "apply_suggest_state", "caption_text", "channel_letter", "clock_text",
           "confirm_discard", "hbox", "health_icon", "icon_label", "initial_pos", "place_popup", "save_widget_pos", "saved_widget_pos",
           "saved_widget_size", "shortcut_text", "widget_prefs", "wrap_elided"]
