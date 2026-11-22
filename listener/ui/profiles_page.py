"""Página de Perfis de voz (`ProfilesPage`, F6, D-120, U-007): cartão fixo "Você" no topo e abas internas "Pessoas" e
"Vozes desconhecidas (N)". Permite buscar, criar, editar, ouvir amostras, cadastrar trecho livre (`EMBED_RANGE`), mesclar,
separar perfis e apagar escolhendo entre manter nomes antigos ou esquecimento total (LGPD)."""
from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QSplitter, QTabWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

from ..fmt import plural
from ..log import get_logger
from ..model import EmbeddingSource, JobKind
from ..pipeline import profile_ops
from ..store.people import PersonSummaryRow
from ..store.profiles import SampleRow
from .components import Badge
from .person import PersonData, PersonDialog, person_data
from .person_picker import fold
from .profiles_actions import (DeletePersonDialog, EnrollRangeDialog, MeCard, MergePersonDialog, SplitProfileDialog,
                               make_tree, sample_play_range, voice_badge_text)
from .theme import DANGER, PRIMARY, Tone, note, role, set_kind
from .unknown_voices_view import UnknownVoicesView

if TYPE_CHECKING:
    from ..store import Store
    from .player import Player

log = get_logger("ui.profiles_page")
PERSON_ID_ROLE = Qt.ItemDataRole.UserRole
SAMPLE_IDX_ROLE = Qt.ItemDataRole.UserRole
SOURCE_LABELS = {str(EmbeddingSource.ENROLL): "Cadastro", str(EmbeddingSource.CONFIRM): "Confirmação"}


class ProfilesPage(QWidget):
    """Tela completa de gerenciamento de perfis de voz e vozes desconhecidas, plugável na `MainWindow`."""

    def __init__(self, store: Store, player: Player | None = None, on_launch: Callable[[], None] | None = None,
                 on_edited: Callable[[list[int]], None] | None = None,
                 on_open_meeting: Callable[[int, int | None], None] | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.store, self.player = store, player
        self.on_launch, self.on_edited, self.on_open_meeting = on_launch, on_edited, on_open_meeting
        self._summaries: list[PersonSummaryRow] = []
        self._by_id: dict[int, PersonSummaryRow] = {}
        self._samples: list[SampleRow] = []
        self._meeting_titles: dict[int, str] = {}
        self._build_ui()
        self.refresh()

    # ---------------------------------------------------------------- construção
    def _build_ui(self) -> None:
        self.me_card = MeCard(self)
        self.me_name, self.me_meta, self.me_badge = self.me_card.name_label, self.me_card.meta_label, self.me_card.badge
        self.btn_edit_me = self.me_card.btn_edit
        self.btn_edit_me.clicked.connect(self.edit_me)
        self.tabs = QTabWidget(self)
        self.people_tab = self._build_people_tab()
        self.unknown_view = UnknownVoicesView(self.store, self.player, on_assigned=self._on_unknown_assigned,
                                              on_open_meeting=self.on_open_meeting, parent=self.tabs)
        self.tabs.addTab(self.people_tab, "Pessoas")
        self.tabs.addTab(self.unknown_view, "Vozes desconhecidas (0)")
        lay = QVBoxLayout(self)
        lay.addWidget(self.me_card)
        lay.addWidget(self.tabs, 1)

    def _build_people_tab(self) -> QWidget:
        tab = QWidget(self.tabs)
        splitter = QSplitter(Qt.Orientation.Horizontal, tab)
        splitter.addWidget(self._build_list_pane(splitter))
        splitter.addWidget(self._build_detail_pane(splitter))
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 2)
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(0, 8, 0, 0)
        lay.addWidget(splitter, 1)
        return tab

    def _build_list_pane(self, parent: QWidget) -> QWidget:
        pane = QWidget(parent)
        self.search_edit = QLineEdit(pane)
        self.search_edit.setPlaceholderText("Buscar por nome, cargo ou empresa")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._populate_people_tree)
        self.btn_new = QPushButton("Nova pessoa…", pane)
        set_kind(self.btn_new, PRIMARY)
        self.btn_new.clicked.connect(self.ask_new_person)
        top = QHBoxLayout()
        top.addWidget(self.search_edit, 1)
        top.addWidget(self.btn_new)
        self.people_tree = make_tree(pane, ["Pessoa", "Reuniões", "Perfil de voz"], stretch_first=True)
        self.people_tree.itemSelectionChanged.connect(self._on_person_selected)
        lay = QVBoxLayout(pane)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(top)
        lay.addWidget(self.people_tree, 1)
        return pane

    def _build_detail_pane(self, parent: QWidget) -> QWidget:
        pane = QWidget(parent)
        self.detail_name, self.detail_badge = QLabel("Selecione uma pessoa", pane), Badge("Sem perfil de voz", Tone.NEUTRAL, pane)
        role(self.detail_name, "subtitle")
        self.detail_name.setTextFormat(Qt.TextFormat.PlainText)
        self.detail_meta = QLabel("", pane)
        self.detail_meta.setWordWrap(True)
        self.detail_meta.setTextFormat(Qt.TextFormat.PlainText)
        note(self.detail_meta)
        title_row = QHBoxLayout()
        title_row.addWidget(self.detail_name, 1)
        title_row.addWidget(self.detail_badge)
        samples_title = QLabel("Amostras de voz ativas", pane)
        role(samples_title, "body_strong")
        self.samples_tree = make_tree(pane, ["Origem", "Reunião", "Plataforma", "Data"], stretch_first=False)
        self.samples_tree.itemSelectionChanged.connect(self._sync_sample_buttons)
        self.btn_play_sample, self.btn_open_sample = QPushButton("Ouvir amostra", pane), QPushButton("Abrir reunião", pane)
        self.btn_play_sample.clicked.connect(self.play_selected_sample)
        self.btn_open_sample.clicked.connect(self.open_selected_sample_meeting)
        sample_bar = QHBoxLayout()
        sample_bar.addWidget(self.btn_play_sample)
        sample_bar.addWidget(self.btn_open_sample)
        sample_bar.addStretch(1)
        self.status_note = QLabel("", pane)
        note(self.status_note)
        lay = QVBoxLayout(pane)
        lay.setContentsMargins(8, 0, 0, 0)
        lay.addLayout(title_row)
        lay.addWidget(self.detail_meta)
        lay.addLayout(self._build_detail_actions(pane))
        lay.addWidget(samples_title)
        lay.addWidget(self.samples_tree, 1)
        lay.addLayout(sample_bar)
        lay.addWidget(self.status_note)
        return pane

    def _build_detail_actions(self, parent: QWidget) -> QHBoxLayout:
        self.btn_edit, self.btn_enroll = QPushButton("Editar ficha…", parent), QPushButton("Cadastrar trecho de áudio…", parent)
        self.btn_merge, self.btn_split = QPushButton("Mesclar com…", parent), QPushButton("Separar perfil…", parent)
        self.btn_delete = QPushButton("Apagar…", parent)
        set_kind(self.btn_delete, DANGER)
        bar = QHBoxLayout()
        for btn, slot in ((self.btn_edit, self.ask_edit_selected), (self.btn_enroll, self.ask_enroll_range),
                          (self.btn_merge, self.ask_merge_selected), (self.btn_split, self.ask_split_selected),
                          (self.btn_delete, self.ask_delete_selected)):
            btn.clicked.connect(slot)
            bar.addWidget(btn)
        bar.addStretch(1)
        return bar

    # ---------------------------------------------------------------- atualização
    def refresh(self, keep_person_id: int | None = None) -> None:
        """Recarrega o cartão 'Você', a lista de pessoas, o detalhe e a aba 'Vozes desconhecidas'."""
        wanted = keep_person_id if keep_person_id is not None else self.selected_person_id()
        self._summaries = self.store.people.list_people_summary()
        self._by_id = {int(p["id"]): p for p in self._summaries}
        self._meeting_titles = {int(m["id"]): str(m.get("title") or m.get("title_llm") or f"Reunião #{m['id']}")
                                for m in self.store.list_meetings()}
        self.me_card.update_from(next((p for p in self._summaries if p.get("is_me")), None))
        self._populate_people_tree(keep_id=wanted)
        self.tabs.setTabText(1, f"Vozes desconhecidas ({self.unknown_view.refresh()})")

    def shutdown(self) -> None:
        self.status_note.setText("")

    def _populate_people_tree(self, _text: str = "", *, keep_id: int | None = None) -> None:
        wanted = keep_id if keep_id is not None else self.selected_person_id()
        words = fold(self.search_edit.text()).split()
        self.people_tree.blockSignals(True)
        try:
            self.people_tree.clear()
            selected: QTreeWidgetItem | None = None
            for p in self._summaries:
                if words and not self._matches_filter(p, words):
                    continue
                pid, samples = int(p["id"]), int(p.get("sample_count") or 0)
                name = f"{p['name']} (Você)" if p.get("is_me") else str(p["name"])
                item = QTreeWidgetItem(self.people_tree, [name, str(int(p.get("meeting_count") or 0)), voice_badge_text(samples)])
                item.setData(0, PERSON_ID_ROLE, pid)
                if pid == wanted:
                    selected = item
            selected = selected or (self.people_tree.topLevelItem(0) if self.people_tree.topLevelItemCount() else None)
            if selected is not None:
                self.people_tree.setCurrentItem(selected)
        finally:
            self.people_tree.blockSignals(False)
        self._on_person_selected()

    @staticmethod
    def _matches_filter(p: PersonSummaryRow, words: list[str]) -> bool:
        fields = (fold(str(p.get("name") or "")), fold(str(p.get("role") or "")), fold(str(p.get("company") or "")))
        return all(any(w in f for f in fields) for w in words)

    def selected_person_id(self) -> int | None:
        item = self.people_tree.currentItem()
        val = item.data(0, PERSON_ID_ROLE) if item is not None else None
        return None if val is None else int(val)

    def _on_person_selected(self) -> None:
        pid = self.selected_person_id()
        person = self._by_id.get(pid) if pid is not None else None
        self.samples_tree.clear()
        self._samples = []
        self.status_note.setText("")
        if person is None:
            self.detail_name.setText("Selecione uma pessoa")
            self.detail_meta.setText("")
            self.detail_badge.setText("Sem perfil de voz")
            self.detail_badge.set_tone(Tone.NEUTRAL)
        else:
            samples, meetings = int(person.get("sample_count") or 0), int(person.get("meeting_count") or 0)
            self.detail_name.setText(str(person["name"]))
            self.detail_badge.setText(voice_badge_text(samples))
            self.detail_badge.set_tone(Tone.SUCCESS if samples else Tone.NEUTRAL)
            parts = [x for x in (person.get("role") or "", person.get("company") or "", person.get("email") or "") if x]
            self.detail_meta.setText(" · ".join([*parts, plural(meetings, "reunião", "reuniões")]))
            self._load_samples(int(person["id"]))
        self._sync_action_buttons(person)
        self._sync_sample_buttons()

    def _load_samples(self, person_id: int) -> None:
        self._samples = self.store.profiles.list_samples(person_id)
        for idx, s in enumerate(self._samples):
            mid = s.get("meeting_id")
            where = self._meeting_titles.get(int(mid), f"Reunião #{mid}") if mid is not None else "Sem reunião"
            src = SOURCE_LABELS.get(str(s.get("source") or ""), str(s.get("source") or ""))
            item = QTreeWidgetItem(self.samples_tree, [src, where, str(s.get("platform") or "—"),
                                                       str(s.get("created_at") or "")[:16].replace("T", " ")])
            item.setData(0, SAMPLE_IDX_ROLE, idx)
        first = self.samples_tree.topLevelItem(0)
        if first is not None:
            self.samples_tree.setCurrentItem(first)

    def _sync_action_buttons(self, person: PersonSummaryRow | None) -> None:
        has, is_me = person is not None, bool(person.get("is_me")) if person is not None else False
        sample_count = int(person.get("sample_count") or 0) if person is not None else 0
        self.btn_edit.setEnabled(has)
        self.btn_enroll.setEnabled(has)
        self.btn_merge.setEnabled(has and len(self._summaries) > 1)
        self.btn_split.setEnabled(has and sample_count >= 1)
        self.btn_delete.setEnabled(has and not is_me)

    def _sync_sample_buttons(self) -> None:
        sample = self.selected_sample()
        self.btn_play_sample.setEnabled(sample is not None and self.player is not None)
        self.btn_open_sample.setEnabled(sample is not None and sample.get("meeting_id") is not None and self.on_open_meeting is not None)

    def selected_sample(self) -> SampleRow | None:
        item = self.samples_tree.currentItem()
        idx = item.data(0, SAMPLE_IDX_ROLE) if item is not None else None
        return self._samples[int(idx)] if idx is not None and 0 <= int(idx) < len(self._samples) else None

    # ---------------------------------------------------------------- ações
    def _notify_edited(self, meetings: list[int]) -> None:
        if self.on_edited is not None and meetings:
            self.on_edited(meetings)

    def _on_unknown_assigned(self, meetings: list[int]) -> None:
        self.refresh()
        self._notify_edited(meetings)

    def edit_me(self) -> bool:
        me = self.store.people.get_me()
        dlg = PersonDialog(self, data=person_data(me) if me is not None else None)
        dlg.setWindowTitle("Editar meus dados")
        return self.save_me(dlg.data()) if dlg.exec() == QDialog.DialogCode.Accepted else False

    def save_me(self, data: PersonData) -> bool:
        pid = self.store.people.upsert_me(data.name, email=data.email, role=data.role, company=data.company)
        log.info("dados do usuário (pessoa %s) atualizados na página de perfis", pid)
        self.refresh(keep_person_id=pid)
        self._notify_edited(self.store.people.meetings_of(pid))
        return True

    def ask_new_person(self) -> int | None:
        dlg = PersonDialog(self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return None
        d = dlg.data()
        pid = self.store.people.create_person(d.name, email=d.email, role=d.role, company=d.company)
        log.info("nova pessoa %s criada pela página de perfis", pid)
        self.refresh(keep_person_id=pid)
        return pid

    def ask_edit_selected(self) -> bool:
        pid = self.selected_person_id()
        person = self.store.people.get_person(pid) if pid is not None else None
        if person is None or pid is None:
            return False
        if person.get("is_me"):
            return self.edit_me()
        dlg = PersonDialog(self, data=person_data(person))
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return False
        d = dlg.data()
        self.store.people.update_person(pid, d.name, email=d.email, role=d.role, company=d.company)
        log.info("ficha da pessoa %s atualizada na página de perfis", pid)
        self.refresh(keep_person_id=pid)
        self._notify_edited(self.store.people.meetings_of(pid))
        return True

    def ask_enroll_range(self) -> int | None:
        pid = self.selected_person_id()
        person = self._by_id.get(pid) if pid is not None else None
        if person is None:
            return None
        dlg = EnrollRangeDialog(self.store, int(person["id"]), str(person["name"]), self.player, self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return None
        params = dlg.params()
        jid = self.store.jobs.enqueue(int(params["meeting_id"]), JobKind.EMBED_RANGE, params)
        log.info("job %s (embed_range) enfileirado para pessoa %s (reunião %s)", jid, person["id"], params["meeting_id"])
        self.status_note.setText("Cadastro de trecho enfileirado na fila de processamento.")
        if self.on_launch is not None:
            self.on_launch()
        return jid

    def ask_merge_selected(self) -> bool:
        pid = self.selected_person_id()
        source = self.store.people.get_person(pid) if pid is not None else None
        others = [p for p in self.store.people.list_people() if source is not None and int(p["id"]) != int(source["id"])]
        if source is None or not others:
            return False
        dlg = MergePersonDialog(source, others, self)
        return self.merge_selected(*dlg.keep_and_drop()) if dlg.exec() == QDialog.DialogCode.Accepted else False

    def _apply_op(self, title: str, fn: Callable[[], tuple[int | None, list[int]]]) -> int | None:
        try:
            keep, meetings = fn()
        except ValueError as e:
            QMessageBox.warning(self, title, str(e))
            return None
        self.refresh(keep_person_id=keep)
        self._notify_edited(meetings)
        return keep

    def merge_selected(self, keep_id: int, drop_id: int) -> bool:
        return self._apply_op("Mesclar perfis", lambda: (keep_id, profile_ops.merge_people(self.store, keep_id, drop_id))) is not None

    def ask_split_selected(self) -> int | None:
        pid = self.selected_person_id()
        person = self._by_id.get(pid) if pid is not None else None
        if person is None or not self._samples:
            return None
        suggested = profile_ops.suggest_split_groups(self.store, int(person["id"]))
        others = [p for p in self.store.people.list_people() if int(p["id"]) != int(person["id"])]
        dlg = SplitProfileDialog(str(person["name"]), self._samples, suggested, others, self._meeting_titles, self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return None
        return self.split_selected(int(person["id"]), dlg.selected_sample_ids(), dlg.new_name(),
                                   target_person_id=dlg.target_person_id(), role=dlg.role_edit.text().strip(),
                                   company=dlg.company_edit.text().strip())

    def split_selected(self, person_id: int, sample_ids: list[int], new_name: str, *, target_person_id: int | None = None,
                       role: str = "", company: str = "") -> int | None:
        return self._apply_op("Separar perfil", lambda: profile_ops.split_profile(
            self.store, person_id, sample_ids, new_name, target_person_id=target_person_id, role=role, company=company))

    def ask_delete_selected(self) -> bool:
        pid = self.selected_person_id()
        person = self._by_id.get(pid) if pid is not None else None
        if person is None or person.get("is_me"):
            return False
        dlg = DeletePersonDialog(str(person["name"]), self)
        return self.delete_selected(int(person["id"]), keep_names=dlg.keep_names()) if dlg.exec() == QDialog.DialogCode.Accepted else False

    def delete_selected(self, person_id: int, *, keep_names: bool) -> bool:
        try:
            meetings = profile_ops.delete_person(self.store, person_id, keep_names=keep_names)
        except ValueError as e:
            QMessageBox.warning(self, "Apagar pessoa", str(e))
            return False
        self.refresh(keep_person_id=person_id if keep_names else None)
        self._notify_edited(meetings)
        return True

    def play_selected_sample(self) -> bool:
        sample = self.selected_sample()
        if sample is None or self.player is None:
            if sample is not None:
                self.status_note.setText("Reprodução indisponível nesta janela.")
            return False
        rng = sample_play_range(self.store, sample)
        if rng is None:
            self.status_note.setText("Esta amostra não possui áudio vinculado para reprodução.")
            return False
        self.player.play_from(rng[0], rng[2], end_ms=rng[3], channel=rng[1], title=f"Amostra #{sample['id']}")
        return True

    def open_selected_sample_meeting(self) -> None:
        sample = self.selected_sample()
        mid = sample.get("meeting_id") if sample is not None else None
        if sample is None or mid is None or self.on_open_meeting is None:
            return
        rng = sample_play_range(self.store, sample)
        self.on_open_meeting(int(mid), rng[2] if rng is not None else None)


__all__ = ["ProfilesPage"]
