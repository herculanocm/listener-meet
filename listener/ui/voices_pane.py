"""Painel reutilizável de revisão de falantes (`VoicesPane`, F6 Lote 6A, U-188), extraído de `ui/review.py`:
usado tanto na aba "Vozes" da `MeetingWindow` quanto na aba 0 do `ReviewDialog`. Mantém todos os atalhos de teclado
(Enter, L, O, N, M, I, E, Espaço, setas), cartões (`VoiceCardDelegate`), coluna de ações (`ReviewActionsMixin`), linha de
aprendizado (`learn`), "Concluir" e recarga."""
from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any, override

from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QHBoxLayout, QLabel, QListView, QListWidget, QListWidgetItem, QPushButton, QVBoxLayout, QWidget

from ..fmt import plural
from ..log import get_logger
from ..model import JobStep
from ..pipeline import llm_requests, review
from ..pipeline.review_suggest import LearnHint, learn_hints
from ..pipeline.voices import VoiceNames, voice_names
from .common import click_focused_button
from .player import ERROR, PlayerState
from .review_actions import ReviewActionsMixin
from .review_cards import VoiceCardDelegate, card_item, stage_primary, taken_voices

if TYPE_CHECKING:
    from ..store import Store
    from .player import Player

log = get_logger("ui.review")
ENTER_KEYS = (Qt.Key.Key_Return, Qt.Key.Key_Enter)


class VoicesPane(ReviewActionsMixin, QWidget):
    """Aba de revisão de vozes: cartões, coluna de ações, linha de aprendizado e "Concluir"."""

    changed = Signal()
    finished = Signal()

    def __init__(self, store: Store, meeting_id: int, parent: QWidget | None = None, *, on_transcript: Any = None,
                 on_launch: Callable[[bool], Any] | None = None, on_edited: Callable[..., Any] | None = None,
                 player: Player | None = None, on_identify: Callable[[JobStep], int | None] | None = None,
                 on_reload: Callable[[], Any] | None = None, on_escape: Callable[[], Any] | None = None,
                 show_header: bool = True, show_transcript: bool = True, host: Any = None, auto_reload: bool = True):
        super().__init__(parent)
        self.store = store
        self.meeting_id = meeting_id
        self.on_transcript = on_transcript
        self.on_launch = on_launch
        self.on_edited = on_edited
        self.player = player
        self._on_identify = on_identify
        self._on_reload = on_reload
        self._on_escape = on_escape
        self._host = host
        self.items: list[review.ReviewItem] = []
        self.names = VoiceNames()
        self.hints: dict[int, LearnHint] = {}
        self.played: list[tuple[str, int, int]] = []
        self.reloads = 0
        self._build_ui(show_header=show_header, show_transcript=show_transcript)
        self.list.itemDoubleClicked.connect(self._double_clicked)
        self.list.currentRowChanged.connect(self._row_changed)
        self.cards.play_requested.connect(self.card_play)
        if player is not None:
            player.state_changed.connect(self._on_player)
        if auto_reload:
            self.reload(focus=False)

    def _build_ui(self, *, show_header: bool, show_transcript: bool) -> None:
        self.header = QLabel("")
        self.header.setWordWrap(True)
        self.list = QListWidget()
        self.list.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.list.installEventFilter(self)
        self.cards = VoiceCardDelegate(self.list)
        self.list.setItemDelegate(self.cards)
        self.list.setResizeMode(QListView.ResizeMode.Adjust)
        self.list.setSpacing(2)
        column = self.build_actions()
        target = self._action_target()
        self.btn_transcript = QPushButton("Ver transcrição")
        self.btn_finish = QPushButton("Concluir")
        for b in (self.btn_transcript, self.btn_finish):
            b.setAutoDefault(False)
        self.btn_transcript.setVisible(show_transcript)
        self.btn_transcript.clicked.connect(target._open_transcript)
        self.btn_finish.clicked.connect(target.finish)
        body = QHBoxLayout()
        body.addWidget(self.list, 1)
        body.addWidget(column)
        foot = QHBoxLayout()
        if show_transcript:
            foot.addWidget(self.btn_transcript)
        foot.addStretch(1)
        foot.addWidget(self.btn_finish)
        vlay = QVBoxLayout(self)
        if show_header:
            vlay.addWidget(self.header)
        vlay.addLayout(body, 1)
        vlay.addWidget(self.learn)
        vlay.addLayout(foot)

    @override
    def _action_target(self) -> Any:
        return self._host if self._host is not None else self

    # ---------------------------------------------------------------- índice da busca e LLM
    @override
    def _edited(self, now: bool = False) -> None:
        """Uma decisão sobre as vozes mudou quem fala na transcrição: reindexa e libera ata adiada quando zerar pendentes."""
        if self.on_edited is not None:
            self.on_edited(self.meeting_id, "review", now=now)
        self.release_summary("revisão sem voz pendente")
        self.changed.emit()

    def release_summary(self, reason: str, force: bool = False) -> int | None:
        """U-042, F5.6 (P-01): os pedidos "quando todos tiverem nome" saem (uma vez); o worker leve é lançado."""
        try:
            job_id = llm_requests.release(self.store, self.meeting_id, reason, force=force)
        except Exception as e:
            log.warning("reunião %s: a ata adiada não foi liberada (%s): %s", self.meeting_id, reason, e)
            return None
        if job_id is not None:
            self.header.setText("Vozes resolvidas: a ata está sendo gerada pela fila.")
            if self.on_launch is not None:
                self.on_launch(True)
        return job_id

    @override
    def regenerate(self, step: JobStep) -> int | None:
        if self._on_identify is not None:
            return self._on_identify(step)
        return None

    def sync_identify(self, busy: bool) -> None:
        self.act_identify.setEnabled(not busy)
        self.act_identify.setToolTip("há um job de LLM em andamento para esta reunião" if busy
                                     else "a LLM sugere de novo quem é cada voz pendente, pelo contexto da conversa")

    def _double_clicked(self, _item: QListWidgetItem) -> None:
        self._action_target().play_current()

    def card_play(self, row: int) -> None:
        """U-099: o "Ouvir 5 s" pintado no cartão (só o selecionado o mostra)."""
        if row == self.list.currentRow():
            self._action_target().play_current()

    def _row_changed(self, _row: int) -> None:
        self.apply_actions()

    # ---------------------------------------------------------------- estado
    @override
    def reload(self, keep: int | None = None, focus: bool = False, *, prefer_pending: bool = False) -> None:
        """Relê os cards; `focus` só nas ações do próprio painel (o polling do app não rouba o foco, R2-26)."""
        self.reloads += 1
        current = keep if keep is not None else self.current_cluster_id()
        self.items = review.review_items(self.store, self.meeting_id)
        self.names = voice_names(self.store, self.meeting_id)
        self.hints = self._learn_hints()
        taken = taken_voices(self.items)
        self.list.clear()
        for it in self.items:
            self.list.addItem(card_item(it, self.names, taken.get(it.cluster_id)))
        waiting = review.pending(self.items)
        stage_primary(self.btn_confirm if waiting else self.btn_finish, (self.btn_confirm, self.btn_finish))
        self.header.setText("Tudo confirmado: nenhuma voz pendente." if not waiting else
                            f"{plural(len(waiting), 'voz', 'vozes')} para confirmar. Setas trocam de voz; Espaço ouve 5 s.")
        self.btn_transcript.setEnabled(self.store.segments.count_segments(self.meeting_id) > 0)
        if self._on_reload is not None:
            self._on_reload()
        if prefer_pending:
            target = waiting[0].cluster_id if waiting else current
        else:
            target = current if current is not None else (waiting[0].cluster_id if waiting else None)
        for i in range(self.list.count()):
            if self.list.item(i).data(Qt.ItemDataRole.UserRole) == target:
                self.list.setCurrentRow(i)
                break
        if self.list.currentRow() < 0 and self.list.count():
            self.list.setCurrentRow(0)
        self.apply_actions()
        if focus:
            self.list.setFocus()

    def _learn_hints(self) -> dict[int, LearnHint]:
        """U-138, só para as pessoas dos cards; uma falha não trava a revisão."""
        try:
            return learn_hints(self.store, self.meeting_id, self.items)
        except Exception as e:
            log.warning("reunião %s: a previsão das referências de voz falhou: %s", self.meeting_id, e)
            return {}

    @override
    def current_cluster_id(self) -> int | None:
        item = self.list.currentItem()
        return int(item.data(Qt.ItemDataRole.UserRole)) if item is not None else None

    @override
    def current_item(self) -> review.ReviewItem | None:
        cid = self.current_cluster_id()
        return next((i for i in self.items if i.cluster_id == cid), None)

    @override
    def _next_pending(self) -> None:
        self.reload(focus=True, prefer_pending=True)

    def focus_list(self) -> None:
        self.list.setFocus()

    @override
    def focus_voices(self) -> None:
        """O foco de volta à lista de vozes (F5.25: a escolha da pessoa fechada sem escolher)."""
        if self._host is not None:
            self._host.focus_voices()
        else:
            self.focus_list()

    def _on_player(self, st: object) -> None:
        """Sem dispositivo de saída ou sem o arquivo de áudio: o motivo no cabeçalho."""
        if isinstance(st, PlayerState) and st.state == ERROR and st.meeting_id in (None, self.meeting_id) and st.message:
            self.header.setText(f"Reprodução indisponível: {st.message}")

    def _open_transcript(self) -> None:
        if self.on_transcript is not None:
            self.on_transcript(self.meeting_id)

    def finish(self) -> None:
        review.finish(self.store, self.meeting_id)
        self._edited(now=True)
        self.release_summary("concluir", force=True)
        self.finished.emit()

    # ---------------------------------------------------------------- teclado (U-006)
    def handle_key(self, key: int) -> bool:
        """True quando a tecla é um atalho da revisão (setas ficam com a lista)."""
        target = self._action_target()
        actions: dict[int, Callable[[], object]] = {
            Qt.Key.Key_Return: target.press_primary, Qt.Key.Key_Enter: target.press_primary,
            Qt.Key.Key_L: target.accept_llm_current, Qt.Key.Key_O: target.ask_other_person,
            Qt.Key.Key_N: target.ask_new_person, Qt.Key.Key_E: target.edit_current,
            Qt.Key.Key_M: target.ask_merge, Qt.Key.Key_I: target.ignore_current,
            Qt.Key.Key_Space: target.play_current,
        }
        if self._on_escape is not None:
            actions[Qt.Key.Key_Escape] = self._on_escape
        action = actions.get(key)
        if action is None:
            return False
        action()
        return True

    @override
    def keyPressEvent(self, event: QKeyEvent) -> None:
        enter = event.key() in ENTER_KEYS
        if enter and click_focused_button(self):
            return
        if self.handle_key(event.key()):
            event.accept()
            return
        super().keyPressEvent(event)

    @override
    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """Enter, Espaço e as letras com o foco na lista. Lê a lista pelo `__dict__` por segurança no ciclo de destruição."""
        if (watched is self.__dict__.get("list") and event.type() == QEvent.Type.KeyPress and isinstance(event, QKeyEvent)
                and self.handle_key(event.key())):
            return True
        return super().eventFilter(watched, event)


__all__ = ["ENTER_KEYS", "VoicesPane"]
