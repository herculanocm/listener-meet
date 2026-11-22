"""Escolha opcional do app de reunião preferido no assistente de primeiro uso (F6, U-013).

Fornece `PreferredAppSelector(QWidget)` (incorporado na página final do assistente para manter a contagem
de passos enxuta) e `PreferredAppPage(QWizardPage)` para uso independente em assistentes ou testes."""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from PySide6.QtWidgets import QComboBox, QFormLayout, QLabel, QVBoxLayout, QWidget, QWizardPage

from .keys import note as wrap_note
from .theme import METRICS, role

if TYPE_CHECKING:
    from ..store import Store


@dataclass(frozen=True, slots=True)
class AppChoice:
    key: str
    label: str
    preset_name: str | None
    source_kind: str | None
    source_exe: str | None


APP_CHOICES: tuple[AppChoice, ...] = (
    AppChoice("later", "Decidir depois (no \"Antes de gravar\")", None, None, None),
    AppChoice("teams", "Microsoft Teams", "Teams", "app", "ms-teams.exe"),
    AppChoice("zoom", "Zoom", "Zoom", "app", "Zoom.exe"),
    AppChoice("meet_chrome", "Google Meet (Chrome)", "Meet (navegador)", "app", "chrome.exe"),
    AppChoice("meet_edge", "Google Meet (Edge)", "Meet (navegador)", "app", "msedge.exe"),
    AppChoice("system", "Sistema inteiro (qualquer áudio do computador)", "Sistema inteiro", "system", None),
)
CHOICE_BY_KEY: dict[str, AppChoice] = {c.key: c for c in APP_CHOICES}


def apply_preferred_app(store: Store, choice: AppChoice) -> int | None:
    """Seleciona o preset e a fonte inicial do \"Antes de gravar\" conforme a escolha do assistente."""
    if choice.source_kind is None or choice.preset_name is None:
        return None
    preset_id: int | None = None
    if choice.key == "meet_chrome":
        preset_id = store.meetings.upsert_preset(choice.preset_name, None, None, choice.source_kind, choice.source_exe)
    else:
        existing = next((p for p in store.list_presets() if p["name"] == choice.preset_name), None)
        if existing is not None:
            preset_id = int(existing["id"])
        else:
            preset_id = store.meetings.upsert_preset(choice.preset_name, None, None, choice.source_kind, choice.source_exe)
    store.set_setting("warmup.last_preset_id", str(preset_id))
    store.set_setting("warmup.last_source_kind", choice.source_kind)
    store.set_setting("warmup.last_source_exe", choice.source_exe or "")
    return preset_id


class PreferredAppSelector(QWidget):
    """Seletor opcional do app de reunião preferido, com padrão seguro ("Decidir depois")."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.combo = QComboBox()
        self.combo.setAccessibleName("App de reunião preferido")
        for choice in APP_CHOICES:
            self.combo.addItem(choice.label, choice.key)
        self.hint = wrap_note(
            "Opcional: se escolher agora, o \"Antes de gravar\" já abre com este app selecionado. "
            "Você pode trocar ou criar outros presets depois."
        )
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(METRICS.form_row)
        lay.addWidget(self.combo)
        lay.addWidget(self.hint)

    def selected_key(self) -> str:
        return str(self.combo.currentData() or "later")

    def selected(self) -> AppChoice:
        return CHOICE_BY_KEY.get(self.selected_key(), APP_CHOICES[0])

    def select(self, key: str) -> None:
        idx = self.combo.findData(key)
        if idx >= 0:
            self.combo.setCurrentIndex(idx)

    def apply_to_store(self, store: Store) -> int | None:
        return apply_preferred_app(store, self.selected())


class PreferredAppPage(QWizardPage):
    """Passo opcional de escolha do app de reunião preferido (`QWizardPage`)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setTitle("App de reunião preferido")
        self.setSubTitle("Escolha o app que você mais usa nas reuniões (opcional). Você pode mudar depois a qualquer momento.")
        self.selector = PreferredAppSelector(self)
        self.combo = self.selector.combo
        form = QFormLayout(self)
        form.addRow("App principal", self.selector)

    def selected_key(self) -> str:
        return self.selector.selected_key()

    def selected(self) -> AppChoice:
        return self.selector.selected()

    def select(self, key: str) -> None:
        self.selector.select(key)

    def apply_to_store(self, store: Store) -> int | None:
        return self.selector.apply_to_store(store)


def add_preferred_app_section(layout: QVBoxLayout) -> PreferredAppSelector:
    """Anexa a seção "App de reunião preferido (opcional)" a um layout vertical de página do assistente."""
    heading = QLabel("App de reunião preferido (opcional)")
    role(heading, "body_strong")
    selector = PreferredAppSelector()
    layout.addSpacing(METRICS.card_gap)
    layout.addWidget(heading)
    layout.addWidget(selector)
    return selector


__all__ = ["APP_CHOICES", "CHOICE_BY_KEY", "AppChoice", "PreferredAppPage", "PreferredAppSelector",
           "add_preferred_app_section", "apply_preferred_app"]
