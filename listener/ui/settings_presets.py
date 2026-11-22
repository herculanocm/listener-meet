"""Editor completo de presets por plataforma nas Configurações (F6, CP8): criar, editar, renomear e apagar.

Mantém `PresetsPanel.list` (`QListWidget`) e o botão `"Apagar preset selecionado"` compatíveis com os testes
existentes (`test_d092_small_fixes.py`, `test_enter_keys.py`)."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLineEdit,
                               QListWidget, QListWidgetItem, QPushButton, QVBoxLayout, QWidget)

from . import theme
from .components import InfoBar

if TYPE_CHECKING:
    from ..store import Store
    from ..store.meetings import PresetRow

TRI_CHOICES: tuple[tuple[str, bool | None], ...] = (
    ("Seguir padrão das Configurações", None),
    ("Ligado", True),
    ("Desligado", False),
)
SOURCE_CHOICES: tuple[tuple[str, str], ...] = (
    ("Aplicativo específico", "app"),
    ("Áudio do sistema inteiro", "system"),
)


def _tri_combo(initial: int | bool | None) -> QComboBox:
    combo = QComboBox()
    for label, value in TRI_CHOICES:
        combo.addItem(label, value)
    target = None if initial is None else bool(initial)
    idx = combo.findData(target)
    combo.setCurrentIndex(max(0, idx))
    return combo


def format_preset_item(preset: PresetRow) -> str:
    """Rótulo de linha da lista de presets (mantém o formato `id: nome — fonte exe` esperado pelos testes)."""
    exe = preset.get("source_exe") or ""
    base = f"{preset['id']}: {preset['name']} — {preset['source_kind']} {exe}"
    extras: list[str] = []
    if preset.get("is_in_room"):
        extras.append("sala presencial")
    if preset.get("live_enabled") is not None:
        extras.append("ao vivo: sim" if preset["live_enabled"] else "ao vivo: não")
    return f"{base} ({', '.join(extras)})" if extras else base


def save_preset(store: Store, data: dict[str, Any], existing: PresetRow | None = None) -> int:
    """Cria ou atualiza (incluindo renomeação) um preset no banco via `upsert_preset` / `delete_preset`."""
    name = str(data["name"]).strip()
    source_kind = str(data["source_kind"])
    source_exe = str(data.get("source_exe") or "").strip() or None
    if source_kind != "app":
        source_exe = None
    is_in_room = bool(data.get("is_in_room", False))
    live_enabled: bool | None = data.get("live_enabled")
    live_names: bool | None = data.get("live_names")
    mic_id = existing.get("mic_device_id") if existing is not None else None
    mic_name = existing.get("mic_device_name") if existing is not None else None
    sample_rate = int(existing.get("sample_rate") or 16000) if existing is not None else 16000
    old_id = int(existing["id"]) if existing is not None and "id" in existing else None
    old_name = str(existing.get("name") or "") if existing is not None else ""
    if old_id is not None and name != old_name:
        conflict = next((p for p in store.list_presets() if p["name"] == name and int(p["id"]) != old_id), None)
        if conflict is not None:
            raise ValueError(f"Já existe um preset chamado {name!r}.")
    new_id = store.meetings.upsert_preset(
        name, mic_id, mic_name, source_kind, source_exe, sample_rate, is_in_room,
        live_enabled=live_enabled, live_names=live_names,
    )
    # `upsert_preset` preserva valores antigos com COALESCE quando recebe None; ao editar, permitir limpar para padrão
    if existing is not None and (live_enabled is None or live_names is None):
        store._x(
            "UPDATE presets SET live_enabled = ?, live_names = ? WHERE id = ?",
            (None if live_enabled is None else int(live_enabled), None if live_names is None else int(live_names), new_id),
        )
    if old_id is not None and new_id != old_id:
        if store.get_setting("warmup.last_preset_id") == str(old_id):
            store.set_setting("warmup.last_preset_id", str(new_id))
        store.delete_preset(old_id)
    return new_id


class PresetEditorDialog(QDialog):
    """Diálogo para criar ou editar um preset de gravação."""

    def __init__(self, preset: PresetRow | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.existing = preset
        self.setWindowTitle("Editar preset" if preset is not None else "Novo preset")
        self.setMinimumWidth(420)
        self.error_bar = InfoBar("error")
        self.error_bar.hide()
        self.name_edit = QLineEdit(str(preset.get("name") or "") if preset is not None else "")
        self.name_edit.setPlaceholderText("ex.: Teams, Zoom, Reunião presencial")
        self.kind_combo = QComboBox()
        for label, value in SOURCE_CHOICES:
            self.kind_combo.addItem(label, value)
        kind_val = str(preset.get("source_kind") or "app") if preset is not None else "app"
        self.kind_combo.setCurrentIndex(max(0, self.kind_combo.findData(kind_val)))
        self.exe_edit = QLineEdit(str(preset.get("source_exe") or "") if preset is not None else "")
        self.exe_edit.setPlaceholderText("ex.: ms-teams.exe, Zoom.exe, msedge.exe")
        self.in_room_box = QCheckBox("Sala presencial (várias pessoas no mesmo microfone)")
        self.in_room_box.setChecked(bool(preset.get("is_in_room")) if preset is not None else False)
        self.live_enabled_combo = _tri_combo(preset.get("live_enabled") if preset is not None else None)
        self.live_names_combo = _tri_combo(preset.get("live_names") if preset is not None else None)
        self.kind_combo.currentIndexChanged.connect(self._sync_kind)
        self._build_layout()
        self._sync_kind()

    def _build_layout(self) -> None:
        form = QFormLayout()
        form.addRow("Nome", self.name_edit)
        form.addRow("Fonte de áudio", self.kind_combo)
        form.addRow("Executável", self.exe_edit)
        form.addRow("", self.in_room_box)
        form.addRow("Legenda ao vivo", self.live_enabled_combo)
        form.addRow("Nomes ao vivo", self.live_names_combo)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        theme.primary(self, buttons.button(QDialogButtonBox.StandardButton.Save))
        lay = QVBoxLayout(self)
        lay.addWidget(self.error_bar)
        lay.addLayout(form)
        lay.addWidget(buttons)

    def _sync_kind(self) -> None:
        is_app = self.kind_combo.currentData() == "app"
        self.exe_edit.setEnabled(is_app)
        if not is_app:
            theme.set_invalid(self.exe_edit, False)

    def validation_error(self) -> str | None:
        if not self.name_edit.text().strip():
            return "Informe um nome para o preset."
        if self.kind_combo.currentData() == "app" and not self.exe_edit.text().strip():
            return "Informe o executável do aplicativo (ex.: ms-teams.exe)."
        return None

    def preset_data(self) -> dict[str, Any]:
        kind = str(self.kind_combo.currentData())
        return {
            "name": self.name_edit.text().strip(),
            "source_kind": kind,
            "source_exe": self.exe_edit.text().strip() if kind == "app" else None,
            "is_in_room": self.in_room_box.isChecked(),
            "live_enabled": self.live_enabled_combo.currentData(),
            "live_names": self.live_names_combo.currentData(),
        }

    def _on_accept(self) -> None:
        err = self.validation_error()
        if err is not None:
            self.error_bar.set_text(err)
            self.error_bar.show()
            target = self.name_edit if not self.name_edit.text().strip() else self.exe_edit
            theme.set_invalid(target, True)
            target.setFocus()
            return
        self.accept()


class PresetsPanel(QWidget):
    """Lista de presets com criar, editar/renomear e apagar (o clique de apagar é ligado pelo mixin)."""

    def __init__(self, store: Store, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.store = store
        self.list = QListWidget()
        self.list.setAccessibleName("Lista de presets")
        self.error_bar = InfoBar("error")
        self.error_bar.hide()
        self.btn_new = QPushButton("Novo preset…")
        self.btn_edit = QPushButton("Editar preset…")
        self.btn_delete = QPushButton("Apagar preset selecionado")
        self.btn_new.clicked.connect(self.create_preset)
        self.btn_edit.clicked.connect(self.edit_selected)
        self.list.itemDoubleClicked.connect(self._on_double_click)
        self.list.currentRowChanged.connect(self._sync_buttons)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.btn_new)
        row.addWidget(self.btn_edit)
        row.addWidget(self.btn_delete)
        row.addStretch(1)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.error_bar)
        lay.addWidget(self.list)
        lay.addLayout(row)
        self.reload()

    def reload(self, select_id: int | None = None) -> None:
        self.list.clear()
        selected_row = -1
        for idx, preset in enumerate(self.store.list_presets()):
            item = QListWidgetItem(format_preset_item(preset))
            item.setData(Qt.ItemDataRole.UserRole, int(preset["id"]))
            self.list.addItem(item)
            if select_id is not None and int(preset["id"]) == select_id:
                selected_row = idx
        if selected_row >= 0:
            self.list.setCurrentRow(selected_row)
        self._sync_buttons()

    def selected_id(self) -> int | None:
        item = self.list.currentItem()
        if item is None:
            return None
        pid = item.data(Qt.ItemDataRole.UserRole)
        if pid is not None:
            return int(pid)
        head, _, _ = item.text().partition(":")
        return int(head) if head.strip().isdigit() else None

    def _sync_buttons(self, *_args: object) -> None:
        has_sel = self.list.currentItem() is not None
        self.btn_edit.setEnabled(has_sel)

    def _on_double_click(self, _item: QListWidgetItem) -> None:
        self.edit_selected()

    def create_preset(self) -> int | None:
        dlg = PresetEditorDialog(None, self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return None
        return self._apply_save(dlg.preset_data(), None)

    def edit_selected(self) -> int | None:
        pid = self.selected_id()
        if pid is None:
            return None
        existing = self.store.get_preset(pid)
        if existing is None:
            return None
        dlg = PresetEditorDialog(existing, self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return None
        return self._apply_save(dlg.preset_data(), existing)

    def _apply_save(self, data: dict[str, Any], existing: PresetRow | None) -> int | None:
        self.error_bar.hide()
        try:
            new_id = save_preset(self.store, data, existing)
        except ValueError as exc:
            self.error_bar.set_text(str(exc))
            self.error_bar.show()
            return None
        self.reload(select_id=new_id)
        return new_id


__all__ = ["PresetEditorDialog", "PresetsPanel", "format_preset_item", "save_preset"]
