"""Painel reutilizável "Antes de gravar" (F6, D-120, U-191): aba "Gravar" da `MainWindow` e miolo do `WarmupDialog`.
Colunas e tela em `QScrollArea` sem moldura com rodapé fixo (150 % DPI), grade 2x2 no ao vivo, opções secundárias em
`Collapsible("Mais opções")` e ciclo explícito `activate()` / `deactivate()` / `shutdown()`."""
from __future__ import annotations

import functools
import json
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, override

import numpy as np
from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QHideEvent, QShowEvent
from PySide6.QtWidgets import (QBoxLayout, QCheckBox, QComboBox, QDialogButtonBox, QFormLayout, QFrame, QHBoxLayout, QLabel,
                               QLineEdit, QPushButton, QScrollArea, QStyle, QVBoxLayout, QWidget)

from ..capture.recorder import RecordConfig
from ..config.language import LANGUAGES, default_language, label
from ..llm.glossary_task import GlossaryResult, match_people_locally, request_glossary, split_names
from ..model import MIC_YOU, OUTPUT_YOU, SourceKind
from .components import Card, Collapsible, InfoBar, mic_title
from .devices import FOLLOW_ID, FOLLOW_TEXT, REFRESH_MS, ElidedCombo, fill_mic_combo
from .icons import set_icon
from .meters import LevelMeter
from .sources import SourceTable
from .theme import METRICS, Tone, note, primary
from .warmup_live import GlossaryMixin, LiveBoxes
from .warmup_notice import SETUP, Bars, SetupNotice
from .warmup_screen import ScreenSection
from .warmup_source import MicTestMixin, SourceChoiceMixin

if TYPE_CHECKING:
    from ..platform.base import CaptureHandle, Platform
    from ..store import Store

type WarmupConfig = tuple[RecordConfig, dict[str, Any]]
GLOSSARY_DEBOUNCE_MS, MIC_NAME_CHARS, DIALOG_MARGIN = 1500, 24, 16
SOURCES_MIN_W, SOURCES_MIN_H, AUDIO_STRETCH, MEETING_STRETCH = 420, 132, 5, 4
RECORDING_NOTICE = "Gravação em andamento. Use o widget flutuante para pausar, marcar ou parar."


class WarmupPane(GlossaryMixin, MicTestMixin, SourceChoiceMixin, QWidget):
    """Miolo do "Antes de gravar" reutilizável na `MainWindow` e no `WarmupDialog`."""
    record_requested = Signal(object)   # emite WarmupConfig = (RecordConfig, dict[str, Any])
    cancelled = Signal()

    def __init__(self, platform: Platform, store: Store, parent: QWidget | None = None, on_settings: Any = None,
                 on_late_call: Callable[[int], Any] | None = None, source_hint: str | None = None,
                 *, show_cancel: bool = False, hint_layout: QBoxLayout | None = None,
                 glossary_requester: Callable[..., GlossaryResult] | None = None) -> None:
        super().__init__(parent)
        self.source_hint, self.platform, self.store = source_hint, platform, store
        self.on_settings, self.on_late_call = on_settings, on_late_call
        self._glossary_fn = glossary_requester or request_glossary
        self._hint_layout = hint_layout
        self._init_state()
        self._build_mic()
        self._build_sources(platform)
        self.meet_box = self._build_meeting(store)
        self._build_footer(show_cancel)
        self._lay_out(self.meet_box)
        self._init_timers()
        self.notice = SetupNotice(store, self.live, self.bars, on_settings, platform.spawn_child, self)
        self.live.set_values(None, None)
        self.live.changed.connect(self._on_live_changed)
        self.notice.refresh()
        self._restore_last_choice()
        self._apply_hint()
        self.mic_combo.currentIndexChanged.connect(self._on_mic_changed)
        self._update_src_status()

    def _init_state(self) -> None:
        self.glossary_result: GlossaryResult | None = None
        self.glossary_call_ids: list[int] = []
        self._accepted = self._active = self._recording_active = False
        self._glossary_seq = self.glossary_requests = self._silent_ticks = 0
        self._glossary_inflight = self._glossary_pending = self._testing = False
        self._mic_handle: CaptureHandle | None = None
        self._r_handle: CaptureHandle | None = None
        self._mic_level = 0.0
        self._test_buffer: list[np.ndarray] = []
        self._r_buffer: list[np.ndarray] = []
        self._pending_source: tuple[str, str] | None = None
        self._devices = self.platform.list_input_devices()
        self.bars = Bars(self)
        self.bars.link.connect(self._on_setup_link)
        self._bars, self._slots = self.bars.bars, self.bars.slots

    def _init_timers(self) -> None:
        self._timer, self._devices_timer, self._test_timer = QTimer(self), QTimer(self), QTimer(self)
        self._timer.setInterval(100)
        self._timer.timeout.connect(self._tick)
        self._devices_timer.setInterval(REFRESH_MS)
        self._devices_timer.timeout.connect(self._refresh_devices)
        self._test_timer.setSingleShot(True)
        self._test_timer.setInterval(3000)
        self._test_timer.timeout.connect(self._finish_test)

    @override
    def _top_layout(self) -> QBoxLayout:
        return self._hint_layout if self._hint_layout is not None else self._root_layout

    def bar(self, slot: str) -> InfoBar:
        return self.bars.bar(slot)

    @override
    def _show_bar(self, slot: str, text: str, kind: str = "warning") -> None:
        self.bars.show(slot, text, kind)

    @property
    def mic_note(self) -> QLabel: return self.bar("mic").label

    @property
    def echo_label(self) -> QLabel: return self.bar("echo").label

    @property
    def setup_note(self) -> QLabel:
        return self.bar(SETUP).label

    def _on_setup_link(self, link: str) -> None:
        self.notice.on_link(link)

    def _on_live_changed(self) -> None:
        self.notice.refresh()

    # ---------------------------------------------------------------- montagem
    def _build_mic(self) -> None:
        self.mic_box = Card(MIC_YOU)
        self.mic_combo = ElidedCombo()
        fill_mic_combo(self.mic_combo, self._devices, FOLLOW_ID, self.platform.default_input_device(), follow=True)
        self.mic_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.mic_combo.setMinimumContentsLength(MIC_NAME_CHARS)
        names = [FOLLOW_TEXT, *(d.name for d in self._devices)]
        longest = max(self.mic_combo.fontMetrics().horizontalAdvance(n) for n in names)
        self.mic_combo.view().setMinimumWidth(longest + 32)
        self.mic_combo.currentTextChanged.connect(self.mic_combo.setToolTip)
        self.mic_combo.setToolTip(self.mic_combo.currentText())
        self.mic_meter = LevelMeter(height=8)
        self.mic_status = QLabel("ouvindo…")
        self.mic_status.setWordWrap(True)
        self.test_btn = QPushButton("Testar 3 s")
        self.test_btn.setToolTip("Grava 3 s do microfone e da saída escolhida, toca o microfone de volta e verifica eco.")
        self.test_btn.clicked.connect(self._test_mic)
        ml = self.mic_box.content
        ml.addWidget(self.mic_combo)
        ml.addWidget(self.mic_meter)
        row = QHBoxLayout()
        row.addWidget(self.mic_status, 1)
        row.addWidget(self.test_btn)
        ml.addLayout(row)
        self._slots["mic"] = (ml, -1, 0)

    def _build_sources(self, platform: Platform) -> None:
        self.src_box = Card(OUTPUT_YOU)
        self.sources = SourceTable(platform)
        self.sources.setMinimumSize(SOURCES_MIN_W, SOURCES_MIN_H)
        self.sources.selection_changed.connect(self._update_src_status)
        self.sources.first_apps_ready.connect(self._apply_pending_source)
        self.src_status = QLabel("")
        note(self.src_status)
        sl = self.src_box.content
        sl.addWidget(self.sources, 1)
        sl.addWidget(self.src_status)
        self._slots["echo"] = (sl, -1, 0)

    def _build_meeting(self, store: Store) -> Card:
        meet_box = Card("Reunião (opcional)")
        self.preset_combo = QComboBox()
        self.preset_combo.addItem("(último usado)", None)
        for p in store.list_presets():
            self.preset_combo.addItem(p["name"], p["id"])
        self.preset_combo.currentIndexChanged.connect(self._apply_preset)
        self.save_preset_btn = QPushButton("Salvar como preset…")
        self.save_preset_btn.clicked.connect(self._save_preset)
        self.title_edit = QLineEdit()
        self.title_edit.setPlaceholderText("título da reunião")
        self.participants_edit = QLineEdit()
        self.participants_edit.setPlaceholderText("participantes esperados, separados por vírgula")
        self.people_edit = self.participants_edit
        self.language_combo = QComboBox()
        for code in LANGUAGES:
            self.language_combo.addItem(label(code), code)
        self.language_combo.setCurrentIndex(max(0, self.language_combo.findData(default_language(store))))
        self.language_combo.setToolTip("Idioma falado: transcrição, legenda ao vivo e o que a IA escrever (padrão nas Configurações)")
        self.lang_combo = self.language_combo
        self.room_check = QCheckBox("Sala de reunião presencial (o microfone ouve outras pessoas)")
        self.room_check.toggled.connect(functools.partial(mic_title, self.mic_box))
        self.live = LiveBoxes(store, self)
        self.live_check, self.names_check = self.live.live_check, self.live.names_check
        self.partial_check, self.suggest_check, self.goal_edit = self.live.partial_check, self.live.suggest_check, self.live.goal_edit
        self.screen_box = ScreenSection(self.platform, store, self)
        self.glossary_edit = QLineEdit()
        self.glossary_edit.setPlaceholderText("termos prováveis para a transcrição (a IA sugere; edite à vontade)")
        self.glossary_status = QLabel("")
        note(self.glossary_status)
        self.glossary_status.setOpenExternalLinks(False)
        self.glossary_status.linkActivated.connect(self._open_settings_from_glossary)
        self._meeting_form(meet_box)
        self._glossary_timer = QTimer(self)
        self._glossary_timer.setSingleShot(True)
        self._glossary_timer.setInterval(GLOSSARY_DEBOUNCE_MS)
        self._glossary_timer.timeout.connect(self.request_glossary)
        self.title_edit.editingFinished.connect(self._glossary_timer.start)
        self.participants_edit.editingFinished.connect(self._glossary_timer.start)
        return meet_box

    def _meeting_form(self, meet_box: Card) -> None:
        """Campos principais + grade 2x2 do ao vivo; secundários recolhidos em "Mais opções" (U-191)."""
        fl = QFormLayout()
        fl.setContentsMargins(0, 0, 0, 0)
        fl.setVerticalSpacing(METRICS.form_row)
        prow = QHBoxLayout()
        prow.addWidget(self.preset_combo, 1)
        prow.addWidget(self.save_preset_btn)
        fl.addRow("Preset", prow)
        fl.addRow("Título", self.title_edit)
        fl.addRow("Participantes", self.participants_edit)
        options = QVBoxLayout()
        options.setSpacing(4)
        options.addWidget(self.room_check)
        options.addLayout(self.live.row())
        fl.addRow(QLabel("Opções"))
        fl.addRow(options)
        self.more_options = Collapsible("Mais opções", meet_box)
        extra = QFormLayout()
        extra.setContentsMargins(0, 4, 0, 0)
        extra.setVerticalSpacing(METRICS.form_row)
        extra.addRow("Idioma da reunião", self.language_combo)
        extra.addRow("Termos prováveis", self.glossary_edit)
        extra.addRow("", self.glossary_status)
        extra.addRow("Objetivo", self.goal_edit)
        self.more_options.content.addLayout(extra)
        meet_box.content.addLayout(fl)
        meet_box.content.addWidget(self.more_options)
        meet_box.content.addStretch(1)

    def _build_footer(self, show_cancel: bool) -> None:
        self.buttons = QDialogButtonBox()
        self.record_btn = self.buttons.addButton("Gravar", QDialogButtonBox.ButtonRole.AcceptRole)
        set_icon(self.record_btn, "record", Tone.ON_ACCENT)
        self.cancel_btn: QPushButton | None = (self.buttons.addButton("Cancelar", QDialogButtonBox.ButtonRole.RejectRole)
                                               if show_cancel else None)
        self.buttons.accepted.connect(self._on_record_clicked)
        self.buttons.rejected.connect(self._on_cancel_clicked)

    def _lay_out(self, meet_box: Card) -> None:
        """U-191: conteúdo em `QScrollArea` sem moldura e rodapé fixo fora da rolagem (visível a 150 % DPI)."""
        audio = QVBoxLayout()
        audio.setSpacing(METRICS.card_gap)
        audio.addWidget(self.mic_box)
        audio.addWidget(self.src_box, 1)
        columns = QHBoxLayout()
        columns.setSpacing(METRICS.card_gap)
        columns.addLayout(audio, AUDIO_STRETCH)
        columns.addWidget(meet_box, MEETING_STRETCH)
        self._body = QWidget()
        body_lay = QVBoxLayout(self._body)
        body_lay.setContentsMargins(0, 0, 0, 0)
        body_lay.setSpacing(METRICS.card_gap)
        body_lay.addLayout(columns, 1)
        body_lay.addWidget(self.screen_box)
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setWidget(self._body)
        self.recording_bar = InfoBar("warning", RECORDING_NOTICE)
        self.recording_bar.hide()
        self._footer_layout = QHBoxLayout()
        self._footer_layout.setSpacing(METRICS.card_gap)
        self._footer_layout.addWidget(self.screen_box.check, 0, Qt.AlignmentFlag.AlignVCenter)
        self._footer_layout.addWidget(self.buttons, 0, Qt.AlignmentFlag.AlignVCenter)
        self._slots[SETUP] = (self._footer_layout, 0, 1)
        self._root_layout = QVBoxLayout(self)
        self._root_layout.setContentsMargins(DIALOG_MARGIN, DIALOG_MARGIN, DIALOG_MARGIN, DIALOG_MARGIN)
        self._root_layout.setSpacing(METRICS.card_gap)
        self._root_layout.addWidget(self.recording_bar)
        self._root_layout.addWidget(self.scroll_area, 1)
        self._root_layout.addLayout(self._footer_layout)
        primary(self, self.record_btn)

    @override
    def sizeHint(self) -> QSize:
        body, footer = self._body.sizeHint(), self._footer_layout.sizeHint()
        sb = self.style().pixelMetric(QStyle.PixelMetric.PM_ScrollBarExtent) + 4
        return QSize(max(body.width() + sb, footer.width()) + 2 * DIALOG_MARGIN,
                     body.height() + footer.height() + 2 * DIALOG_MARGIN + METRICS.card_gap)

    # ---------------------------------------------------------------- ciclo de vida
    def activate(self) -> None:
        """Abre o microfone de monitoramento e inicia a leitura das fontes; seguro chamar várias vezes."""
        if self._recording_active:
            self.recording_bar.show()
            return
        self._active = True
        self._on_shown()
        if self._mic_handle is None:
            self._open_mic()
        self.sources.start()
        self._timer.start()
        self._devices_timer.start()
        self.notice.refresh()
        self.screen_box.resume()

    def deactivate(self) -> None:
        """Para o microfone, as fontes e a prévia da tela ao sair da aba ou esconder a janela."""
        self._active = False
        self._timer.stop()
        self._devices_timer.stop()
        self._cancel_mic_test()
        self._glossary_timer.stop()
        self._glossary_seq += 1
        self.sources.stop()
        self.screen_box.stop()
        self._close_mic()
        self._close_r()

    def reset_session(self) -> None:
        """Limpa estado transitório para reutilizar o `WarmupPane` na próxima gravação."""
        self._accepted, self.glossary_result = False, None
        self.glossary_call_ids.clear()

    def shutdown(self) -> None:
        self.deactivate()
        self.notice.release()

    def set_recording_active(self, active: bool) -> None:
        """Durante gravação real: solta o microfone e bloqueia nova gravação na aba Gravar."""
        self._recording_active = active
        self.recording_bar.setVisible(active)
        self.record_btn.setEnabled(not active)
        self.test_btn.setEnabled(not active)
        if active:
            self.deactivate()
        else:
            self.reset_session()
            if self.isVisible():
                self.activate()

    def submit(self) -> WarmupConfig | None:
        """Valida a tela, salva a última escolha, desativa o monitoramento e devolve `(RecordConfig, fields)`."""
        if not self.screen_box.confirm():
            return None
        self._accepted = True
        self._save_last_choice()
        result = self.result_config()
        self.deactivate()
        return result

    def _on_record_clicked(self) -> None:
        result = self.submit()
        if result is not None:
            self.record_requested.emit(result)

    def _on_cancel_clicked(self) -> None:
        self.deactivate()
        self.cancelled.emit()

    @override
    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if not self._active and not self._recording_active:
            self.activate()

    @override
    def hideEvent(self, event: QHideEvent) -> None:
        super().hideEvent(event)
        if self._active:
            self.deactivate()

    def _update_src_status(self) -> None:
        spec = self.sources.selected_spec()
        self.src_status.setText(f"selecionado: {spec.label or spec.kind}")

    # ---------------------------------------------------------------- resultado
    @override
    def meeting_language(self) -> str:
        """O código do combo "Idioma da reunião" (`pt-BR` ou `en`)."""
        return str(self.language_combo.currentData())

    def result_config(self) -> WarmupConfig:
        cfg = RecordConfig.from_settings(self.store, self._selected_device(), self.sources.selected_spec())
        spec = cfg.source
        platform_name = (spec.exe or "sistema").removesuffix(".exe") if spec.kind == SourceKind.APP else "sistema"
        result = self.glossary_result
        participants = self.participants_edit.text().strip()
        ids = {pid for _name, pid in match_people_locally(split_names(participants), [dict(p) for p in self.store.people.list_people()])[0]}
        ids |= {pid for _name, pid in (result.people if result else ())}
        fields = {
            "title": self.title_edit.text().strip() or None, "participants": participants or None, "platform": platform_name,
            "preset_id": self.preset_combo.currentData(), "is_in_room": self.room_check.isChecked(),
            "glossary": self.glossary_edit.text().strip() or None,
            "expected_people_json": json.dumps(sorted(ids)) if ids else None,
            "glossary_call_ids": list(self.glossary_call_ids), "language": self.meeting_language(),
            **self.live.fields(), "screen_monitor": self.screen_box.monitor_key(),
        }
        return cfg, fields


__all__ = ["AUDIO_STRETCH", "DIALOG_MARGIN", "GLOSSARY_DEBOUNCE_MS", "MEETING_STRETCH", "MIC_NAME_CHARS", "RECORDING_NOTICE",
           "SOURCES_MIN_H", "SOURCES_MIN_W", "WarmupConfig", "WarmupPane"]
