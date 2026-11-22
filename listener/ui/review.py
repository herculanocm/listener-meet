"""Revisão de falantes (F2 item 13, U-006; F3 item 5): fachada `ReviewDialog` sobre `VoicesPane` (`ui/voices_pane.py`,
F6 Lote 6A U-188) e `LlmTabsGroup` (`ui/llm_tabs.py`), preservando todos os atributos, atalhos e métodos esperados pelos
testes e fluxos existentes."""
from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any, override

from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QDialog, QTabWidget, QVBoxLayout, QWidget

from ..model import JobStep, SummaryKind
from ..pipeline import review
from ..pipeline.review_suggest import LearnHint
from ..pipeline.voices import VoiceNames
from .common import click_focused_button, keep_until_destroyed
from .llm_tabs import ActionsTab, LlmTabsGroup, TextTab, TitleTab
from .person import PersonData
from .voices_pane import ENTER_KEYS, VoicesPane

if TYPE_CHECKING:
    from ..store import Store
    from .player import Player


class ReviewDialog(QDialog):
    """Diálogo completo de revisão (aba Vozes via `VoicesPane` + abas de LLM)."""

    def __init__(self, store: Store, meeting_id: int, parent: QWidget | None = None, on_transcript: Any = None,
                 on_launch: Callable[[bool], Any] | None = None, on_edited: Callable[..., Any] | None = None,
                 player: Player | None = None):
        super().__init__(parent)
        self.store = store
        self.meeting_id = meeting_id
        self.on_transcript = on_transcript
        self.on_launch = on_launch
        self.on_edited = on_edited
        self.player = player
        m = store.get_meeting(meeting_id) or {}
        self.setWindowTitle(f"Revisão — {m.get('title') or f'reunião {meeting_id}'}")
        self.setMinimumSize(760, 480)
        self.voices = VoicesPane(store, meeting_id, parent=self, on_transcript=on_transcript, on_launch=on_launch,
                                 on_edited=on_edited, player=player, on_identify=self.regenerate, on_reload=self.reload_llm,
                                 on_escape=self.reject, show_header=False, show_transcript=True, host=self, auto_reload=False)
        self._bind_voice_widgets()
        self.tabs = QTabWidget()
        self.tabs.addTab(self.voices, "Vozes")
        self.llm = LlmTabsGroup(store, meeting_id, on_launch=on_launch, on_edited=self._text_edited, on_message=self.header.setText,
                                after_regenerate=self.reload_llm, parent=self)
        self.title_tab: TitleTab = self.llm.title_tab
        self.text_tabs: dict[str, TextTab] = self.llm.text_tabs
        self.actions_tab: ActionsTab = self.llm.actions_tab
        self.cost = self.llm.cost
        self.tabs.addTab(self.title_tab, "Título")
        self.tabs.addTab(self.text_tabs[SummaryKind.PRE_SUMMARY], "Pré-resumo")
        self.tabs.addTab(self.text_tabs[SummaryKind.MINUTES], "Ata")
        self.tabs.addTab(self.text_tabs[SummaryKind.EXECUTIVE], "Executivo")
        self.tabs.addTab(self.actions_tab, "Ações")
        lay = QVBoxLayout(self)
        lay.addWidget(self.header)
        lay.addWidget(self.cost)
        lay.addWidget(self.tabs, 1)
        self.reload(focus=True)
        keep_until_destroyed(self)                         # R-06: a coleta de ciclos não a apaga antes do Qt

    def _bind_voice_widgets(self) -> None:
        """Expõe diretamente os widgets do `VoicesPane` para compatibilidade com chamadores e testes."""
        v = self.voices
        self.header = v.header
        self.list = v.list
        self.cards = v.cards
        self.btn_confirm = v.btn_confirm
        self.btn_llm = v.btn_llm
        self.btn_other = v.btn_other
        self.btn_new = v.btn_new
        self.btn_more = v.btn_more
        self.act_merge = v.act_merge
        self.act_ignore = v.act_ignore
        self.act_edit = v.act_edit
        self.act_identify = v.act_identify
        self.learn = v.learn
        self.btn_transcript = v.btn_transcript
        self.btn_finish = v.btn_finish

    # ---------------------------------------------------------------- propriedades delegadas ao VoicesPane
    @property
    def items(self) -> list[review.ReviewItem]:
        return self.voices.items

    @items.setter
    def items(self, value: list[review.ReviewItem]) -> None:
        self.voices.items = value

    @property
    def names(self) -> VoiceNames:
        return self.voices.names

    @names.setter
    def names(self, value: VoiceNames) -> None:
        self.voices.names = value

    @property
    def hints(self) -> dict[int, LearnHint]:
        return self.voices.hints

    @hints.setter
    def hints(self, value: dict[int, LearnHint]) -> None:
        self.voices.hints = value

    @property
    def played(self) -> list[tuple[str, int, int]]:
        return self.voices.played

    @property
    def reloads(self) -> int:
        return self.voices.reloads

    @reloads.setter
    def reloads(self, value: int) -> None:
        self.voices.reloads = value

    # ---------------------------------------------------------------- abas da LLM e recarga
    def _text_edited(self) -> None:
        if self.on_edited is not None:
            self.on_edited(self.meeting_id, "edit")

    def reload_llm(self) -> None:
        busy = self.llm.reload()
        self.voices.sync_identify(busy)

    def regenerate(self, step: JobStep) -> int | None:
        """"Gerar de novo": job `llm` de uma tarefa pela fila (P6); a versão anterior vira `superada` quando a nova chegar."""
        return self.llm.regenerate(step)

    @property
    def regenerated(self) -> list[int]:
        """Ids dos jobs `llm` criados por "gerar de novo" (instrumentação dos testes)."""
        return self.llm.regenerated

    def reload(self, keep: int | None = None, focus: bool = False, *, prefer_pending: bool = False) -> None:
        self.voices.reload(keep, focus, prefer_pending=prefer_pending)

    # ---------------------------------------------------------------- delegação de ações das vozes
    def release_summary(self, reason: str, force: bool = False) -> int | None:
        return self.voices.release_summary(reason, force=force)

    def current_cluster_id(self) -> int | None:
        return self.voices.current_cluster_id()

    def current_item(self) -> review.ReviewItem | None:
        return self.voices.current_item()

    def focus_voices(self) -> None:
        self.voices.focus_list()

    def apply_actions(self) -> None:
        self.voices.apply_actions()

    def press_primary(self) -> None:
        self.voices.press_primary()

    def confirm_current(self, person_id: int | None = None) -> bool:
        return self.voices.confirm_current(person_id)

    def accept_llm_current(self) -> bool:
        return self.voices.accept_llm_current()

    def ask_other_person(self) -> None:
        self.voices.ask_other_person()

    def ask_new_person(self) -> None:
        self.voices.ask_new_person()

    def create_person(self, name: str, role: str = "", company: str = "", email: str = "") -> bool:
        return self.voices.create_person(name, role, company, email)

    def ask_merge(self) -> None:
        self.voices.ask_merge()

    def merge_into(self, cluster_id: int) -> bool:
        return self.voices.merge_into(cluster_id)

    def ignore_current(self) -> None:
        self.voices.ignore_current()

    def editable_person(self) -> int | None:
        return self.voices.editable_person()

    def edit_current(self) -> None:
        self.voices.edit_current()

    def save_person(self, person_id: int, data: PersonData) -> bool:
        return self.voices.save_person(person_id, data)

    def delete_person(self, person_id: int, name: str) -> bool:
        return self.voices.delete_person(person_id, name)

    def play_current(self) -> None:
        self.voices.play_current()

    def card_play(self, row: int) -> None:
        self.voices.card_play(row)

    def _open_transcript(self) -> None:
        self.voices._open_transcript()

    def _identify_clicked(self) -> None:
        self.voices._identify_clicked()

    def finish(self) -> None:
        self.voices.finish()
        self.accept()

    # ---------------------------------------------------------------- teclado (U-006)
    def handle_key(self, key: int) -> bool:
        return self.voices.handle_key(key)

    @override
    def keyPressEvent(self, event: QKeyEvent) -> None:
        enter = event.key() in ENTER_KEYS
        if enter and click_focused_button(self):
            return
        if self.tabs.currentIndex() == 0 and self.handle_key(event.key()):
            return
        if enter:
            event.accept()
            return
        super().keyPressEvent(event)


__all__ = ["ENTER_KEYS", "ReviewDialog"]
