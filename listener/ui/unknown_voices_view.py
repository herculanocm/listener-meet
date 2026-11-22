"""Aba/seção "Vozes desconhecidas" (F6, U-007): lista os grupos de clusters `sem_nome`/`ambíguo` agrupados por similaridade,
permite ouvir um trecho representativo no `Player` e atribuir todos os clusters do grupo a uma pessoa existente ou nova."""
from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QHeaderView, QLabel, QMessageBox, QPushButton, QStackedWidget,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from ..config.defaults import SPECS
from ..fmt import plural
from ..log import get_logger
from ..pipeline import review
from ..pipeline.unknown_voices import UnknownVoiceGroup, assign_unknown_group, list_unknown_groups
from . import person_picker
from .components import EmptyState
from .person import PersonDialog, person_labels
from .person_picker import Candidate, PersonIndex, PersonPicker
from .theme import PRIMARY, note, set_kind

if TYPE_CHECKING:
    from ..store import Store
    from .player import Player

log = get_logger("ui.unknown_voices")

GROUP_ROLE = Qt.ItemDataRole.UserRole


def _fmt_speech(ms: int) -> str:
    if ms < 60_000:
        return f"{max(1, round(ms / 1000))} s" if ms > 0 else "0 s"
    return f"{ms / 60_000:.1f} min".replace(".", ",")


class UnknownVoicesView(QWidget):
    """Lista de grupos de vozes desconhecidas com reprodução no `Player` e atribuição em lote."""

    def __init__(
        self,
        store: Store,
        player: Player | None = None,
        on_assigned: Callable[[list[int]], None] | None = None,
        on_open_meeting: Callable[[int, int | None], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.store = store
        self.player = player
        self.on_assigned = on_assigned
        self.on_open_meeting = on_open_meeting
        self.groups: list[UnknownVoiceGroup] = []
        self.stack = QStackedWidget(self)
        self.empty = EmptyState("person", "Nenhuma voz desconhecida pendente nas reuniões processadas.", "", self)
        self.content = self._build_content()
        self.stack.addWidget(self.empty)
        self.stack.addWidget(self.content)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.stack, 1)

    def _build_content(self) -> QWidget:
        box = QWidget(self)
        self.tree = QTreeWidget(box)
        self.tree.setColumnCount(4)
        self.tree.setHeaderLabels(["Grupo", "Reuniões", "Tempo de fala", "Onde aparece"])
        self.tree.setRootIsDecorated(False)
        self.tree.setUniformRowHeights(True)
        head = self.tree.header()
        head.setStretchLastSection(True)
        head.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        head.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        head.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.itemSelectionChanged.connect(self._sync_buttons)
        self.status_label = QLabel("", box)
        note(self.status_label)
        self.btn_play = QPushButton("Ouvir", box)
        self.btn_open = QPushButton("Abrir reunião", box)
        self.btn_assign = QPushButton("Atribuir grupo…", box)
        set_kind(self.btn_assign, PRIMARY)
        self.btn_play.clicked.connect(self.play_selected)
        self.btn_open.clicked.connect(self.open_selected_meeting)
        self.btn_assign.clicked.connect(self.ask_assign_selected)
        bar = QHBoxLayout()
        bar.addWidget(self.btn_play)
        bar.addWidget(self.btn_open)
        bar.addStretch(1)
        bar.addWidget(self.btn_assign)
        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.tree, 1)
        lay.addWidget(self.status_label)
        lay.addLayout(bar)
        return box

    def refresh(self) -> int:
        """Recarrega os grupos do banco e devolve quantos grupos desconhecidos existem."""
        self.groups = list_unknown_groups(self.store)
        self.tree.clear()
        for idx, grp in enumerate(self.groups):
            where = ", ".join(dict.fromkeys(c.meeting_title for c in grp.clusters))
            item = QTreeWidgetItem(self.tree, [
                f"Voz desconhecida #{grp.group_id}",
                plural(grp.meeting_count, "reunião", "reuniões"),
                _fmt_speech(grp.total_speech_ms),
                where,
            ])
            item.setData(0, GROUP_ROLE, idx)
        self.stack.setCurrentWidget(self.content if self.groups else self.empty)
        first = self.tree.topLevelItem(0)
        if self.groups and first is not None:
            self.tree.setCurrentItem(first)
        self.status_label.setText("")
        self._sync_buttons()
        return len(self.groups)

    def selected_group(self) -> UnknownVoiceGroup | None:
        item = self.tree.currentItem()
        if item is None:
            return None
        idx = item.data(0, GROUP_ROLE)
        if idx is None or not (0 <= int(idx) < len(self.groups)):
            return None
        return self.groups[int(idx)]

    def _sync_buttons(self) -> None:
        grp = self.selected_group()
        has = grp is not None
        self.btn_play.setEnabled(has and self.player is not None)
        self.btn_open.setEnabled(has and self.on_open_meeting is not None)
        self.btn_assign.setEnabled(has)

    def play_selected(self) -> bool:
        grp = self.selected_group()
        if grp is None:
            return False
        if self.player is None:
            self.status_label.setText("Reprodução indisponível nesta janela.")
            return False
        rng = review.clip_range(self.store, grp.representative_cluster_id)
        if rng is None:
            self.status_label.setText("Esta voz ainda não tem trecho de áudio disponível.")
            return False
        rep = grp.clusters[0]
        self.player.play_from(rep.meeting_id, rng[1], end_ms=rng[2], channel=rng[0],
                              title=f"Voz desconhecida #{grp.group_id}")
        return True

    def open_selected_meeting(self) -> None:
        grp = self.selected_group()
        if grp is None or self.on_open_meeting is None:
            return
        rep = grp.clusters[0]
        rng = review.clip_range(self.store, rep.cluster_id)
        self.on_open_meeting(rep.meeting_id, rng[1] if rng is not None else None)

    def ask_assign_selected(self) -> bool:
        grp = self.selected_group()
        if grp is None:
            return False
        pid = self._pick_or_create_person(grp)
        if pid is None:
            return False
        return self.assign_selected(pid)

    def _pick_or_create_person(self, grp: UnknownVoiceGroup) -> int | None:
        people = self.store.people.list_people()
        if not people:
            return self._create_person_dialog("")
        candidates = [
            Candidate(int(p["id"]), label, str(p["name"]), str(p.get("role") or ""), str(p.get("company") or ""))
            for p, label in zip(people, person_labels(people), strict=True)
        ]
        picker = PersonPicker(self, PersonIndex(candidates, ()),
                              question=f"Quem é a Voz desconhecida #{grp.group_id}?",
                              threshold=float(self.store.get(SPECS["pipeline.threshold"])))
        try:
            pick = person_picker.run(picker)
        finally:
            picker.deleteLater()
        if pick.person_id is not None:
            return int(pick.person_id)
        if pick.new_name is not None:
            return self._create_person_dialog(pick.new_name)
        return None

    def _create_person_dialog(self, name: str) -> int | None:
        dlg = PersonDialog(self, name=name)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return None
        data = dlg.data()
        return self.store.people.create_person(data.name, email=data.email, role=data.role, company=data.company)

    def assign_selected(self, person_id: int, *, learn: bool = True) -> bool:
        grp = self.selected_group()
        if grp is None:
            return False
        try:
            meetings = assign_unknown_group(self.store, list(grp.cluster_ids), person_id, learn=learn)
        except ValueError as e:
            QMessageBox.warning(self, "Vozes desconhecidas", str(e))
            return False
        log.info("grupo desconhecido %d atribuído à pessoa %s (%d reunião(ões))", grp.group_id, person_id, len(meetings))
        self.refresh()
        if self.on_assigned is not None and meetings:
            self.on_assigned(meetings)
        return True


__all__ = ["UnknownVoicesView"]
