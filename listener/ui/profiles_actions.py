"""Diálogos e utilidades de ação da tela de Perfis (`ui/profiles_page.py`, F6, D-120): apagar pessoa com escolha explícita
(manter nomes nas reuniões antigas vs. apagar tudo), mesclar pessoas, separar perfil com sugestão de subgrupos, cadastrar
trecho livre (`JobKind.EMBED_RANGE`) e resolver o intervalo de reprodução de uma amostra."""
from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Any, override

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QPushButton, QRadioButton, QSpinBox, QTreeWidget, QVBoxLayout, QWidget)

from ..fmt import plural
from ..pipeline import review
from ..pipeline.embed_range import MIN_RANGE_MS
from ..store.people import PersonRow, PersonSummaryRow
from ..store.profiles import SampleRow
from .components import Badge, Card
from .person import MAX_LEN, person_labels
from .theme import DANGER, Tone, note, primary, role, set_kind, tone

if TYPE_CHECKING:
    from ..store import Store
    from .player import Player

SAMPLE_PLAY_MS = 5000
SAMPLE_ID_ROLE = Qt.ItemDataRole.UserRole


def sample_play_range(store: Store, sample: SampleRow) -> tuple[int, str | None, int, int] | None:
    """Resolve `(meeting_id, channel, t0_ms, t1_ms)` para ouvir uma amostra de voz no `Player`."""
    cid = sample.get("cluster_id")
    if cid is not None:
        rng = review.clip_range(store, int(cid))
        cluster = store.segments.get_cluster(int(cid))
        if rng is not None and cluster is not None:
            return int(cluster["meeting_id"]), rng[0], rng[1], rng[2]
    sid = sample.get("segment_id")
    if sid is not None:
        seg = store.segments.get_segment(int(sid))
        if seg is not None:
            t0 = int(seg.get("t_start_ms") or 0)
            t1 = int(seg.get("t_end_ms") or (t0 + SAMPLE_PLAY_MS))
            return int(seg["meeting_id"]), seg.get("channel"), t0, min(max(t1, t0 + 1000), t0 + SAMPLE_PLAY_MS)
    mid = sample.get("meeting_id")
    if mid is not None:
        return int(mid), None, 0, SAMPLE_PLAY_MS
    return None


class DeletePersonDialog(QDialog):
    """Confirmação explícita (CP3, D-120): apagar só a voz mantendo o nome nas reuniões antigas, ou apagar tudo (LGPD)."""

    def __init__(self, name: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Apagar pessoa")
        self.setMinimumWidth(460)
        intro = QLabel(f"O que você deseja fazer com {name}?", self)
        intro.setWordWrap(True)
        intro.setTextFormat(Qt.TextFormat.PlainText)
        self.radio_keep = QRadioButton("Manter nome nas reuniões antigas (apagar só a voz)", self)
        self.radio_keep.setChecked(True)
        keep_note = QLabel("Remove o perfil de voz e as amostras; a pessoa continua com o nome nas reuniões já gravadas.", self)
        keep_note.setWordWrap(True)
        note(keep_note)
        self.radio_all = QRadioButton("Apagar tudo (remover nome das reuniões)", self)
        all_note = QLabel("Remove a ficha, o perfil de voz e o vínculo com falas, legendas e ações em todas as reuniões.", self)
        all_note.setWordWrap(True)
        note(all_note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel, self)
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Cancelar")
        self.btn_confirm = buttons.addButton("Apagar", QDialogButtonBox.ButtonRole.AcceptRole)
        set_kind(self.btn_confirm, DANGER)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        for w in (intro, self.radio_keep, keep_note, self.radio_all, all_note, buttons):
            lay.addWidget(w)

    def keep_names(self) -> bool:
        return self.radio_keep.isChecked()


class MergePersonDialog(QDialog):
    """Escolhe com qual pessoa mesclar; quando a selecionada é `is_me`, ela sempre fica como destino (`keep_id`)."""

    def __init__(self, source: PersonRow, others: Sequence[PersonRow], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Mesclar perfis")
        self.setMinimumWidth(440)
        self._source_id = int(source["id"])
        self._source_is_me = bool(source.get("is_me"))
        self._other_ids = [int(p["id"]) for p in others]
        msg = (f"Escolha a pessoa que será absorvida em {source['name']} (Você):"
               if self._source_is_me else f"Escolha o perfil que vai absorver {source['name']}:")
        intro = QLabel(msg, self)
        intro.setWordWrap(True)
        intro.setTextFormat(Qt.TextFormat.PlainText)
        self.combo = QComboBox(self)
        for label, pid in zip(person_labels(list(others)), self._other_ids, strict=True):
            self.combo.addItem(label, pid)
        info = QLabel("As amostras de voz, falas e referências das reuniões serão unificadas no perfil mantido.", self)
        info.setWordWrap(True)
        note(info)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        self.btn_ok = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.btn_ok.setText("Mesclar")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Cancelar")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        primary(self, self.btn_ok)
        lay = QVBoxLayout(self)
        for w in (intro, self.combo, info, buttons):
            lay.addWidget(w)

    def keep_and_drop(self) -> tuple[int, int]:
        other_id = int(self.combo.currentData())
        return (self._source_id, other_id) if self._source_is_me else (other_id, self._source_id)


class SplitProfileDialog(QDialog):
    """Seleciona amostras (ou um subgrupo sugerido por `group_samples`) para mover a uma nova pessoa ou a outra existente."""

    def __init__(self, person_name: str, samples: Sequence[SampleRow], suggested: Sequence[Sequence[int]],
                 others: Sequence[PersonRow], meeting_titles: dict[int, str], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Separar perfil de voz")
        self.setMinimumSize(500, 440)
        self._suggested = [list(g) for g in suggested]
        intro = QLabel(f"Selecione as amostras de {person_name} que pertencem a outra voz:", self)
        intro.setWordWrap(True)
        intro.setTextFormat(Qt.TextFormat.PlainText)
        self.group_combo = QComboBox(self)
        self._build_group_selector()
        self.sample_list = self._build_sample_list(samples, meeting_titles)
        form = self._build_dest_form(others)
        self.error = QLabel("", self)
        tone(self.error, Tone.DANGER)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        self.btn_ok = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.btn_ok.setText("Separar")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Cancelar")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        primary(self, self.btn_ok)
        self.dest_combo.currentIndexChanged.connect(self._sync_dest)
        self.group_combo.currentIndexChanged.connect(self._apply_suggested)
        lay = QVBoxLayout(self)
        lay.addWidget(intro)
        self.group_combo.setVisible(len(self._suggested) >= 2)
        lay.addWidget(self.group_combo)
        lay.addWidget(self.sample_list, 1)
        lay.addLayout(form)
        lay.addWidget(self.error)
        lay.addWidget(buttons)
        self._sync_dest()

    def _build_dest_form(self, others: Sequence[PersonRow]) -> QFormLayout:
        self.dest_combo = QComboBox(self)
        self.dest_combo.addItem("Criar nova pessoa", None)
        for label, p in zip(person_labels(list(others)), others, strict=True):
            self.dest_combo.addItem(label, int(p["id"]))
        self.name_edit = self._line("Nome da nova pessoa", MAX_LEN["name"])
        self.role_edit = self._line("Cargo (opcional)", MAX_LEN["role"])
        self.company_edit = self._line("Empresa (opcional)", MAX_LEN["company"])
        form = QFormLayout()
        for label, w in (("Destino", self.dest_combo), ("Nome", self.name_edit), ("Cargo", self.role_edit),
                         ("Empresa", self.company_edit)):
            form.addRow(label, w)
        return form

    def _line(self, placeholder: str, max_len: int) -> QLineEdit:
        edit = QLineEdit(self)
        edit.setPlaceholderText(placeholder)
        edit.setMaxLength(max_len)
        return edit

    def _build_group_selector(self) -> None:
        self.group_combo.addItem("Selecionar amostras manualmente", -1)
        for i, grp in enumerate(self._suggested):
            self.group_combo.addItem(f"Subgrupo sugerido {i + 1} ({plural(len(grp), 'amostra', 'amostras')})", i)

    def _build_sample_list(self, samples: Sequence[SampleRow], titles: dict[int, str]) -> QListWidget:
        lw = QListWidget(self)
        for s in samples:
            mid = s.get("meeting_id")
            where = titles.get(int(mid), f"Reunião #{mid}") if mid is not None else "Cadastro sem reunião"
            text = f"#{s['id']} · {s.get('source') or ''} · {where}"
            item = QListWidgetItem(text, lw)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            item.setData(SAMPLE_ID_ROLE, int(s["id"]))
        return lw

    def _apply_suggested(self) -> None:
        idx = self.group_combo.currentData()
        if idx is None or int(idx) < 0 or int(idx) >= len(self._suggested):
            return
        wanted = set(self._suggested[int(idx)])
        for i in range(self.sample_list.count()):
            item = self.sample_list.item(i)
            sid = int(item.data(SAMPLE_ID_ROLE))
            item.setCheckState(Qt.CheckState.Checked if sid in wanted else Qt.CheckState.Unchecked)

    def _sync_dest(self) -> None:
        is_new = self.dest_combo.currentData() is None
        for w in (self.name_edit, self.role_edit, self.company_edit):
            w.setEnabled(is_new)

    def selected_sample_ids(self) -> list[int]:
        out: list[int] = []
        for i in range(self.sample_list.count()):
            item = self.sample_list.item(i)
            if item.checkState() == Qt.CheckState.Checked:
                out.append(int(item.data(SAMPLE_ID_ROLE)))
        return out

    def target_person_id(self) -> int | None:
        val = self.dest_combo.currentData()
        return None if val is None else int(val)

    def new_name(self) -> str:
        return self.name_edit.text().strip()

    @override
    def accept(self) -> None:
        if not self.selected_sample_ids():
            self.error.setText("Selecione ao menos uma amostra para separar.")
            return
        if self.target_person_id() is None and not self.new_name():
            self.error.setText("Informe o nome da nova pessoa ou escolha um destino existente.")
            self.name_edit.setFocus()
            return
        super().accept()


class EnrollRangeDialog(QDialog):
    """Escolhe reunião, canal e intervalo [início, fim] em segundos para enfileirar `JobKind.EMBED_RANGE`."""

    def __init__(self, store: Store, person_id: int, person_name: str, player: Player | None = None,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Cadastrar trecho de áudio")
        self.setMinimumWidth(460)
        self._person_id = int(person_id)
        self._player = player
        intro = QLabel(f"Escolha o trecho onde {person_name} fala sozinho(a):", self)
        intro.setWordWrap(True)
        intro.setTextFormat(Qt.TextFormat.PlainText)
        form = self._build_form(store)
        self.error = QLabel("", self)
        tone(self.error, Tone.DANGER)
        self.btn_listen = QPushButton("Ouvir trecho", self)
        self.btn_listen.setEnabled(self._player is not None and self.meeting_combo.count() > 0)
        self.btn_listen.clicked.connect(self._listen_clicked)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        self.btn_ok = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.btn_ok.setText("Enfileirar cadastro")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Cancelar")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        primary(self, self.btn_ok)
        foot = QHBoxLayout()
        foot.addWidget(self.btn_listen)
        foot.addStretch(1)
        foot.addWidget(buttons)
        lay = QVBoxLayout(self)
        lay.addWidget(intro)
        lay.addLayout(form)
        lay.addWidget(self.error)
        lay.addLayout(foot)

    def _build_form(self, store: Store) -> QFormLayout:
        self.meeting_combo = QComboBox(self)
        for m in store.list_meetings():
            mid, dur = int(m["id"]), int(m.get("duration_ms") or 0)
            title = str(m.get("title") or m.get("title_llm") or f"Reunião #{mid}")
            self.meeting_combo.addItem(f"{title} ({dur // 1000} s)", mid)
        self.channel_combo = QComboBox(self)
        self.channel_combo.addItem("Saída da reunião (canal R)", "R")
        self.channel_combo.addItem("Seu microfone (canal L)", "L")
        self.start_spin, self.end_spin = self._spin(0, 0), self._spin(1, 5)
        form = QFormLayout()
        for label, w in (("Reunião", self.meeting_combo), ("Canal", self.channel_combo),
                         ("Início", self.start_spin), ("Fim", self.end_spin)):
            form.addRow(label, w)
        return form

    def _spin(self, low: int, value: int) -> QSpinBox:
        s = QSpinBox(self)
        s.setSuffix(" s")
        s.setRange(low, 86_400)
        s.setValue(value)
        return s

    def params(self) -> dict[str, Any]:
        mid = self.meeting_combo.currentData()
        return {
            "person_id": self._person_id,
            "meeting_id": int(mid) if mid is not None else 0,
            "channel": str(self.channel_combo.currentData() or "R"),
            "t0_ms": int(self.start_spin.value()) * 1000,
            "t1_ms": int(self.end_spin.value()) * 1000,
        }

    def _listen_clicked(self) -> None:
        if self._player is None or self.meeting_combo.currentData() is None:
            return
        p = self.params()
        if p["t1_ms"] > p["t0_ms"]:
            self._player.play_from(p["meeting_id"], p["t0_ms"], end_ms=p["t1_ms"], channel=p["channel"],
                                   title="Trecho para cadastro")

    @override
    def accept(self) -> None:
        if self.meeting_combo.currentData() is None:
            self.error.setText("Nenhuma reunião disponível para cadastrar trecho.")
            return
        p = self.params()
        if p["t1_ms"] - p["t0_ms"] < MIN_RANGE_MS:
            self.error.setText("O fim precisa ser ao menos 1 segundo depois do início.")
            return
        super().accept()


def voice_badge_text(samples: int) -> str:
    return plural(samples, "amostra", "amostras") if samples else "Sem perfil de voz"


class MeCard(Card):
    """Cartão fixo 'Você' no topo da página de Perfis: nome, cargo, empresa, amostras e botão de edição."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("Você", parent)
        self.name_label = QLabel("Configure seus dados", self)
        role(self.name_label, "body_strong")
        self.name_label.setTextFormat(Qt.TextFormat.PlainText)
        self.meta_label = QLabel("", self)
        note(self.meta_label)
        self.meta_label.setTextFormat(Qt.TextFormat.PlainText)
        self.badge = Badge("Sem perfil de voz", Tone.NEUTRAL, self)
        self.btn_edit = QPushButton("Editar meus dados…", self)
        info = QVBoxLayout()
        info.addWidget(self.name_label)
        info.addWidget(self.meta_label)
        row = QHBoxLayout()
        row.addLayout(info, 1)
        row.addWidget(self.badge)
        row.addWidget(self.btn_edit)
        self.content.addLayout(row)

    def update_from(self, me: PersonSummaryRow | None) -> None:
        if me is None:
            self.name_label.setText("Configure seus dados")
            self.meta_label.setText("Seu nome e cargo aparecem nas reuniões no canal do microfone.")
            self.badge.setText("Sem perfil de voz")
            self.badge.set_tone(Tone.NEUTRAL)
            return
        samples, meetings = int(me.get("sample_count") or 0), int(me.get("meeting_count") or 0)
        parts = [x for x in (me.get("role") or "", me.get("company") or "") if x]
        parts.append(f"{plural(meetings, 'reunião', 'reuniões')} · {plural(samples, 'amostra', 'amostras')}")
        self.name_label.setText(str(me["name"]))
        self.meta_label.setText(" · ".join(parts))
        self.badge.setText(voice_badge_text(samples))
        self.badge.set_tone(Tone.SUCCESS if samples else Tone.NEUTRAL)


def make_tree(parent: QWidget, headers: list[str], *, stretch_first: bool) -> QTreeWidget:
    tree = QTreeWidget(parent)
    tree.setColumnCount(len(headers))
    tree.setHeaderLabels(headers)
    tree.setRootIsDecorated(False)
    tree.setUniformRowHeights(True)
    head = tree.header()
    head.setStretchLastSection(not stretch_first)
    if stretch_first:
        head.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for c in range(1, len(headers)):
            head.setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
    return tree


__all__ = ["DeletePersonDialog", "EnrollRangeDialog", "MeCard", "MergePersonDialog", "SplitProfileDialog",
           "make_tree", "sample_play_range", "voice_badge_text"]
