"""Janela "Ao vivo" (F4 U-021 a U-023): não modal, arrastável (janela comum), com "sempre visível" lembrado e posição e
tamanho guardados como os do widget (`ui.live_geometry`, presos a um monitor existente). Acima, o resumo parcial atual
(`summaries` kind `partial`) com a hora do último e "Atualizar resumo agora"; as possíveis decisões e ações dele têm
"marcar" (U-023: viram marcador "Decisão: ..." ou "Ação: ..." no `t_ms` do item, ou no fim do parcial). Abaixo, as
legendas rolando com tempo, rótulo e texto: ao abrir, carrega do banco; a cada `live_caption`, lê só as novas
(`after_id`), na ordem do tempo, e só rola sozinha quando já estava no fim. Clique numa legenda cria um marcador no
instante dela com o texto (U-022), uma vez por legenda. Abre pelo clique no widget e pela bandeja, nunca sozinha (Q5);
depois de Parar ou Cancelar fica só para leitura até o usuário fechar. Marcar e atualizar passam pelo controlador
(callbacks): a janela não conhece o gravador. F5.4 L4 (U-081): as legendas pelo `SpeechDelegate` da Transcrição (o [mm:ss] em
legenda, o falante em negrito com o ponto na cor dele, na ordem em que apareceu; a marcada com a bandeira); os textos em
`ui/live_text.py`. F5.17 (D-094): a lista comum à bandeja (`ui/caption_list.py`), com a altura no item e o layout no
C++, as cores e as bandeiras da gravação (marcar aqui ou na bandeja repinta as duas)."""
from __future__ import annotations

from collections.abc import Mapping
from contextlib import suppress
from typing import TYPE_CHECKING, Any, override

from PySide6.QtCore import QSize, QTimer, QUrl, Qt, Signal
from PySide6.QtGui import QCloseEvent, QGuiApplication, QMoveEvent, QResizeEvent
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QListWidgetItem, QPushButton, QSplitter, QVBoxLayout, QWidget

from ..config.defaults import SPECS
from ..llm.prompts.common import stamp
from ..log import get_logger
from ..model import SummaryKind
from .caption_chat import pipe_caption
from .caption_list import CaptionList
from .common import clamp_to_screens
from .components import HtmlView
from .live_text import (KIND_PREFIX, KIND_TITLE, NOTE_MAX, STATE_TEXT, MarkCaption, MarkItem, Refresh, caption_key, caption_line,
                        caption_note, caption_who, clip, hhmm, item_key, item_note, partial_data, partial_html, speaker_parts,
                        you_label)
from .speech_delegate import FLAG_ROLE, ROLE_ROLE, SPEAKER_ROLE, TEXT_ROLE, SpeechItemDelegate, speech_roles
from .theme import Tone, note, role, tone
from .widget_parts import LIVE_BADGES, _screen_rects

if TYPE_CHECKING:
    from ..store import Store

log = get_logger("ui.live")
DEFAULT_SIZE = (460, 600)
MIN_SIZE = (320, 320)
SAVE_DELAY_MS = 600
class LiveWindow(QWidget):
    closed = Signal()

    def __init__(self, store: Store, meeting_id: int, *, on_mark_caption: MarkCaption | None = None,
                 on_mark_item: MarkItem | None = None, on_refresh: Refresh | None = None,
                 marked_captions: set[tuple[Any, ...]] | None = None, marked_items: set[tuple[str, str]] | None = None,
                 parent: QWidget | None = None, partial_auto: bool = True, speakers: dict[str, int] | None = None):
        super().__init__(parent, Qt.WindowType.Window)
        self.store = store
        self.meeting_id = meeting_id
        self.partial_auto = partial_auto                 # F5.6 (A-22): o resumo parcial automático desta gravação
        me, meeting = store.get_me(), store.get_meeting(meeting_id) or {}
        self.me_id = int(me["id"]) if me else None       # U-108 (A-26): "Você" pela pessoa marcada como você
        self.in_room = bool(meeting.get("is_in_room"))
        self.on_mark_caption = on_mark_caption
        self.on_mark_item = on_mark_item
        self.on_refresh = on_refresh
        self.marked_captions = marked_captions if marked_captions is not None else set()   # do controlador: sobrevive a fechar
        self.marked_items = marked_items if marked_items is not None else set()
        self.finished = False
        self.last_id = 0
        self._seen_ids: set[int] = set()
        self._seen_spans: dict[tuple[str, int, str], QListWidgetItem] = {}
        self.partial: dict[str, Any] = {}
        self.partial_row: dict[str, Any] | None = None
        m = store.get_meeting(meeting_id) or {}
        self.setWindowTitle(f"Ao vivo — {m.get('title') or f'reunião {meeting_id}'}")
        self.setMinimumSize(*MIN_SIZE)

        # --- resumo parcial ---
        self.partial_title = QLabel("Resumo parcial")
        role(self.partial_title, "body_strong")
        self.partial_when = QLabel("")
        note(self.partial_when)
        self.refresh_btn = QPushButton("Atualizar resumo agora")
        self.refresh_btn.clicked.connect(self._refresh)
        self.refresh_btn.setVisible(on_refresh is not None)
        self.partial_view = HtmlView()                    # F5.4 (A-10): HTML por classes nos tokens
        self.partial_view.setOpenLinks(False)
        self.partial_view.setOpenExternalLinks(False)
        self.partial_view.anchorClicked.connect(self._anchor)
        self.partial_when.setWordWrap(True)
        head = QHBoxLayout()
        head.addWidget(self.partial_title, 1)
        head.addWidget(self.refresh_btn)
        top = QWidget()
        tl = QVBoxLayout(top)
        tl.setContentsMargins(0, 0, 0, 0)
        tl.addLayout(head)
        tl.addWidget(self.partial_when)                   # numa linha própria: não corta na largura padrão
        tl.addWidget(self.partial_view, 1)

        # --- legendas ---
        self.live_label = QLabel("")
        self.live_label.setTextFormat(Qt.TextFormat.PlainText)
        role(self.live_label, "caption")
        self.speakers = speakers if speakers is not None else {}    # U-081: a cor de cada falante; F5.17: a da gravação
        self.list = CaptionList(self._item_size)          # F5.17 (D-094): a altura no item, o layout no C++
        self.delegate = SpeechItemDelegate(self.list, flags=True)
        self.list.setItemDelegate(self.delegate)
        self.list.itemClicked.connect(self._caption_clicked)
        chead = QHBoxLayout()
        captions_title = QLabel("Legendas")             # F5.4 (A-10): o título e a dica em dois rótulos, sem HTML com cor
        role(captions_title, "body_strong")
        captions_hint = QLabel("(clique numa legenda para marcar o instante)")
        tone(captions_hint, Tone.SECONDARY)
        chead.addWidget(captions_title)
        chead.addWidget(captions_hint, 1)
        chead.addWidget(self.live_label)
        bottom = QWidget()
        bl = QVBoxLayout(bottom)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.addLayout(chead)
        bl.addWidget(self.list, 1)

        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.addWidget(top)
        splitter.addWidget(bottom)
        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 3)
        self.on_top = QCheckBox("Sempre visível")
        self.on_top.setChecked(bool(store.get(SPECS["ui.live_on_top"])))
        self.on_top.toggled.connect(self._set_on_top)
        self.status = QLabel("")
        note(self.status)
        foot = QHBoxLayout()
        foot.addWidget(self.status, 1)
        foot.addWidget(self.on_top)
        lay = QVBoxLayout(self)
        lay.addWidget(splitter, 1)
        lay.addLayout(foot)

        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(SAVE_DELAY_MS)
        self._save_timer.timeout.connect(self.save_geometry)
        self._restoring = True
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, self.on_top.isChecked())
        self._restore_geometry()
        self._restoring = False
        self.reload_partial()
        self.load_new()

    # ---------------------------------------------------------------- legendas
    def on_caption(self, msg: object = None) -> None:
        """Sinal `live_caption`: usa o payload completo do pipe JSONL sem SELECT; cai no `load_new()` se vier incompleto."""
        row = pipe_caption(msg, self.meeting_id)
        if row is not None:
            self.add_caption(row)
            return
        try:
            self.load_new()
        except Exception as e:                           # a reunião sumiu (Cancelar) ou o banco fechou: a janela fica como está
            log.debug("janela ao vivo: legendas não lidas: %s", e)

    def _accept_row(self, row: dict[str, Any]) -> bool:
        cid = int(row.get("id") or 0)
        if cid > 0 and cid in self._seen_ids:
            return False
        span = (str(row.get("channel") or ""), int(row.get("t_start_ms") or 0), " ".join(str(row.get("text") or "").split()))
        existing = self._seen_spans.get(span)
        if existing is not None:
            if cid > 0:
                existing.setData(Qt.ItemDataRole.UserRole, row)
                self._seen_ids.add(cid)
                self.last_id = max(self.last_id, cid)
            return False
        return True

    def add_caption(self, row: dict[str, Any]) -> bool:
        """F5.28: insere a legenda direto do payload JSONL do pipe, sem SELECT no SQLite."""
        if not self._accept_row(row):
            return False
        follow = self.list.pinned
        self._add(row)
        cid = int(row.get("id") or 0)
        if cid > 0:
            self.last_id = max(self.last_id, cid)
        if follow:
            self.list.scroll_to_end()
        return True

    def load_new(self) -> int:
        raw_rows: list[dict[str, Any]] = [dict(r) for r in self.store.captions.list_for_meeting(self.meeting_id, after_id=self.last_id)]
        if not raw_rows:
            return 0
        rows = [r for r in raw_rows if self._accept_row(r)]
        self.last_id = max(self.last_id, *(int(r.get("id") or 0) for r in raw_rows))
        if not rows:
            return 0
        follow = self.list.pinned                         # F5.17 (U-143): presa ao fim, só a rolagem de quem lê a solta
        with self.list.bulk():                            # F5.17: abrir com a reunião andando é uma pintura só
            for r in rows:
                self._add(r)
        if follow:
            self.list.scroll_to_end()
        return len(rows)

    def _add(self, row: dict[str, Any]) -> None:
        item = QListWidgetItem()
        item.setData(Qt.ItemDataRole.UserRole, row)
        cid = int(row.get("id") or 0)
        if cid > 0:
            self._seen_ids.add(cid)
        span = (str(row.get("channel") or ""), int(row.get("t_start_ms") or 0), " ".join(str(row.get("text") or "").split()))
        self._seen_spans[span] = item
        latency = row.get("latency_ms")
        delay = f" · atraso {int(latency) / 1000:.1f} s".replace(".", ",") if latency is not None else ""   # vírgula (U-032)
        tip = f"canal {row.get('channel') or '?'}{delay}"
        item.setToolTip(f"{tip}\nclique: marcador neste instante com o texto da legenda")
        name, job = speaker_parts(you_label(row, self.me_id, self.in_room))
        color = self.speakers.setdefault(name, len(self.speakers)) if name else None
        speech_roles(item, int(row.get("t_start_ms") or 0), name, job, " ".join(str(row.get("text") or "").split()), color)
        self._paint(item, row)
        self.list.place((int(row.get("t_start_ms") or 0), cid), item)   # L e R chegam fora de ordem

    def _item_size(self, item: QListWidgetItem, width: int) -> QSize:
        name, job, text = (str(item.data(r) or "") for r in (SPEAKER_ROLE, ROLE_ROLE, TEXT_ROLE))
        return self.delegate.item_size(self.list.font(), name, job, text, width)

    def _paint(self, item: QListWidgetItem, row: Mapping[str, Any]) -> None:
        marked = caption_key(row) in self.marked_captions
        shown = {**row, "label": you_label(row, self.me_id, self.in_room)}   # U-108: "Você" na tela; a nota leva o nome
        item.setText(("⚑ " if marked else "") + caption_line(shown))   # o texto para o leitor de tela (e os testes)
        item.setData(FLAG_ROLE, marked)                       # F5.4 L4: a bandeira no destaque do tema, desenhada

    def refresh_mark(self, key: tuple[Any, ...]) -> None:
        """F5.17: a bandeira da legenda `key`, marcada aqui ou na bandeja (o conjunto da gravação)."""
        for i in range(self.list.count()):
            item = self.list.item(i)
            row = item.data(Qt.ItemDataRole.UserRole)
            if isinstance(row, dict) and caption_key(row) == key:
                self._paint(item, row)

    @property
    def captions(self) -> list[dict[str, Any]]:
        """As linhas na ordem da tela (instrumentação dos testes)."""
        return [self.list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.list.count())]

    def _caption_clicked(self, item: QListWidgetItem) -> None:
        row = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(row, dict):
            return
        if self.finished or self.on_mark_caption is None:
            self.status.setText("gravação encerrada: a janela é só para leitura")
            return
        if caption_key(row) in self.marked_captions:
            self.status.setText("esta legenda já virou marcador")
            return
        ok, message = self.on_mark_caption(row)
        self.status.setText(message)
        if ok:
            self._paint(item, row)

    # ---------------------------------------------------------------- resumo parcial
    def reload_partial(self) -> None:
        try:
            row = self.store.summaries.current(self.meeting_id, SummaryKind.PARTIAL)
        except Exception as e:
            log.debug("janela ao vivo: parcial não lido: %s", e)
            return
        self.partial_row = dict(row) if row else None
        self.partial = partial_data(row)
        self._render_partial()

    def _render_partial(self) -> None:
        row = self.partial_row
        if row is None:
            interval = int(self.store.get(SPECS["live.summary_interval_min"]))
            self.partial_when.setText("")
            self.partial_view.setHtml("<p class='note'>Ainda sem resumo parcial: " + (
                "o automático está desligado nesta gravação (use \"Atualizar resumo agora\")." if not self.partial_auto else
                f"o primeiro sai em até {interval} min de legendas." if interval > 0 else
                "o automático está desligado (intervalo 0 nas Configurações, Ao vivo).") + "</p>")
            return
        until = row.get("t_until_ms")
        self.partial_when.setText(f"atualizado às {hhmm(row.get('created_at'))}"
                                  + (f" · até [{stamp(int(until))}] da reunião" if until is not None else ""))
        self.partial_view.setHtml(partial_html(self.partial, self.marked_items, not self.finished and self.on_mark_item is not None))

    def _anchor(self, url: QUrl) -> None:
        parts = url.toString().split(":")
        if len(parts) != 3 or parts[0] != "mark" or parts[1] not in KIND_TITLE:
            return
        kind = parts[1]
        try:
            item = (self.partial.get(kind) or [])[int(parts[2])]
        except (ValueError, IndexError):
            return
        if self.finished or self.on_mark_item is None or not isinstance(item, Mapping):
            return
        until = (self.partial_row or {}).get("t_until_ms")
        ok, message = self.on_mark_item(kind, item, int(until) if until is not None else None)
        self.status.setText(message)
        if ok:
            self._render_partial()

    def _refresh(self) -> None:
        if self.on_refresh is not None and not self.finished:
            self.status.setText(self.on_refresh())

    def on_partial_state(self, state: object) -> None:
        """Estado do resumo parcial vindo do controlador: atualizando, pronto (recarrega), falhou, parado, nada novo."""
        st = dict(state) if isinstance(state, Mapping) else {}
        if st.get("meeting_id") not in (None, self.meeting_id):
            return
        match st.get("state"):
            case "running":
                self.status.setText("atualizando o resumo parcial…")
                self.refresh_btn.setEnabled(False)
            case "done":
                self.reload_partial()
                self.status.setText("resumo parcial atualizado")
                self.refresh_btn.setEnabled(not self.finished)
            case "stopped":
                self.status.setText(str(st.get("message") or "resumo parcial parado nesta reunião"))
                self.refresh_btn.setEnabled(False)
            case _:
                if st.get("message"):
                    self.status.setText(str(st["message"]))
                self.refresh_btn.setEnabled(not self.finished)

    # ---------------------------------------------------------------- estado
    def set_live_state(self, state: str) -> None:
        badge = LIVE_BADGES.get(state)
        text, value = badge if badge else (STATE_TEXT.get(state, ""), Tone.SECONDARY)
        self.live_label.setText(text)                    # F5.4 (A-10): texto puro no tom, sem HTML com cor
        tone(self.live_label, value)

    def set_finished(self, text: str = "gravação encerrada: só leitura") -> None:
        """Parar ou Cancelar: fica aberta para leitura, sem marcar nem atualizar."""
        self.finished = True
        self.refresh_btn.setEnabled(False)
        self.status.setText(text)
        self._render_partial()

    # ---------------------------------------------------------------- janela
    def _set_on_top(self, on: bool) -> None:
        visible = self.isVisible()
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, on)     # trocar a flag esconde a janela: mostra de novo
        if visible:
            self.show()
        with suppress(Exception):
            self.store.set_setting("ui.live_on_top", "1" if on else "0")

    def _restore_geometry(self) -> None:
        raw = self.store.get_setting("ui.live_geometry")
        pos: tuple[int, int] | None = None
        try:
            x, y, w, h = (int(v) for v in raw.split(","))
            pos = (x, y)
        except ValueError:
            w, h = DEFAULT_SIZE
        w, h = max(MIN_SIZE[0], w), max(MIN_SIZE[1], h)
        self.resize(w, h)
        if pos is not None:
            clamped = clamp_to_screens(pos[0], pos[1], w, h, _screen_rects())
            if clamped is not None:
                self.move(*clamped)
                return
        screen = QGuiApplication.primaryScreen().availableGeometry()
        self.move(screen.right() - w - 24, screen.top() + 60)

    def save_geometry(self) -> None:
        g = self.geometry()
        with suppress(Exception):                        # banco já fechado na saída do app: a posição anterior fica
            self.store.set_setting("ui.live_geometry", f"{g.x()},{g.y()},{g.width()},{g.height()}")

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
        super().closeEvent(event)
        self.closed.emit()


__all__ = ["KIND_PREFIX", "NOTE_MAX", "LiveWindow", "MarkCaption", "MarkItem", "Refresh", "caption_key", "caption_line", "caption_note",
           "caption_who", "clip", "hhmm", "item_key", "item_note", "partial_data", "partial_html"]
