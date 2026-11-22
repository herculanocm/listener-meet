"""As páginas das Configurações fora a busca e o ao vivo (F5.4 L3, U-071: saíram do `settings_min.py`, que passava de 400
linhas): Chaves de acesso (U-037), Idioma e avisos (F5.3), Captura com os presets, Atalhos com o estado do registro em selo
(U-075), Processamento (F2, com o transcritor `llm` só com áudio, F3 item 9), LLM (as `llm.*` e as sub-abas dos provedores)
e Log e banco de dados. O subtítulo de cada página diz quando o que está nela vale (U-074) e não tem jargão interno (U-076).

`GeneralPagesMixin` é parte do `SettingsDialog`: lê `store`, `platform`, `hotkey_errors`, `audio_capable`, `provider_tabs` e
`hf_token` dele e registra os editores pelo `_add` dele. F5.7 (U-094): o cartão "Reunião sem gravação" de "Idioma e avisos"
mora em `ui/settings_detect.py`.
F5.11: o "Testar" do token do Hugging Face (U-113, `ui/hf_test.py`), com o resultado no selo e a mensagem ao lado; no
Processamento, o grupo "Avançado" fechado por padrão (U-120, A-34: limiar, margem, alta precisão, pasta, threads e janelas,
`SettingSpec.advanced`) e "Escolher…" na pasta dos modelos, que avisa que a pasta nova baixa tudo de novo.
F5.27 (CP8): na Captura, o cartão "Gravação da tela" com a taxa e o tamanho (`screen_rec.*`, fora a interna do monitor), que
valem a partir do próximo pedaço, mesmo gravando."""
from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtWidgets import (QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QMessageBox, QPushButton,
                               QWidget)

from ..config.defaults import CAPTURE_KEYS, HOTKEY_KEYS, LLM_KEYS, PIPELINE_KEYS, SPECS
from ..config.language import LANGUAGES, SETTING, default_language, label
from ..live.client import live_models_dir
from ..llm.costs import AUDIO_TOKENS_PER_SECOND, fmt_usd, price_for
from ..llm.jobconfig import LlmJobConfig
from ..model import SettingScope
from .components import Badge
from .hf_test import HfTestControl
from .keys import KEYS_TITLE, STORAGE_NOTE, hf_state, keys_cards, note
from .settings_db import DbMaintenancePanel
from .settings_detect import DetectCardMixin
from .settings_editors import ChoiceEditor, GlossaryEditor, SettingEditor, TextEditor
from .settings_hotkeys import HotkeyEditor
from .settings_pages import SettingsPage
from .settings_presets import PresetsPanel
from .theme import Tone

if TYPE_CHECKING:
    from ..platform.base import Platform
    from ..store import Store
    from .providers import ProviderTabs

TOAST_SECONDS = "ui.toast_seconds"                          # F5.3 (U-048): na página "Idioma e avisos"
THEME_SETTING = "ui.theme"                                  # F6 (U-014): tema manual
THEME_CHOICES: tuple[tuple[str, str], ...] = (("Sistema", "system"), ("Claro", "light"), ("Escuro", "dark"))
GLOSSARY_KEY = "pipeline.glossary"
NOW = SettingScope.NOW
SUBTITLES = {
    KEYS_TITLE: "A LLM escreve a ata, o resumo e o título; o token do Hugging Face identifica quem fala. Valem ao salvar.",
    "Idioma e avisos": "O idioma das reuniões novas e do chat sobre todas as reuniões, o tema da interface, o aviso do app no "
                       "canto da tela e o aviso de reunião sem gravação. Aplica agora.",
    "Captura": "O áudio gravado, os alertas de silêncio e de eco e os presets do \"Antes de gravar\". Aplica agora; a linha "
               "diz quando vale só na próxima gravação.",
    "Atalhos": "Valem no Windows inteiro, com o app em segundo plano (ex.: ctrl+alt+shift+r; ctrl+alt sozinho é AltGr no "
               "teclado ABNT2). Aplica agora.",
    "Processamento": "A transcrição e a identificação de quem fala depois da gravação. Vale para o próximo processamento da "
                     "fila.",
    "LLM": "Ata, resumo, título, chat e busca por sentido: qual provedor faz cada um e quanto pode custar. Vale para a "
           "próxima tarefa da LLM e para o chat.",
    "Log e banco de dados": "O arquivo de log do app e a pasta do banco. Aplica agora.",
}
HOTKEY_OK, HOTKEY_FAILED = "Registrado", "Falhou"                       # U-075
SCREEN_CARD = "Gravação da tela"                            # F5.27 (CP8)
SCREEN_REC_KEYS = tuple(k for k, s in SPECS.items() if k.startswith("screen_rec.") and not s.internal)
SCREEN_NOTE = ("Vale a partir do próximo pedaço da tela (até 1 min), mesmo gravando. Mais quadros e mais pixels ocupam mais "
               "disco: 1 quadro por segundo e 1920 px é o padrão.")
HOTKEY_W = 240                                              # o campo do atalho, igual em todas as linhas
MODELS_DIR = "pipeline.models_dir"
NEW_MODELS_DIR = ("Pasta nova: os modelos (transcrição, vozes, legenda ao vivo e busca local) são baixados de novo nela, no "
                  "próximo uso; a pasta antiga fica como está.")      # U-120


def breakable_path(path: object) -> str:
    """O caminho com um ponto de quebra invisível (U+200B) depois de cada separador: um caminho longo não tem espaço onde
    quebrar e, numa linha só, alargava o formulário além do diálogo."""
    return str(path).replace("\\", "\\\u200b").replace("/", "/\u200b")


def audio_cost_text(store: Store) -> str:
    """"≈ US$ 0,12 por hora de áudio" com o preço de áudio do modelo rápido do provedor ativo (32 tokens/s, F3A-40)."""
    cfg = LlmJobConfig.from_store(store)
    price = price_for(store.providers.list_prices(cfg.provider_kind or None), cfg.provider_kind, cfg.fast_model)
    if price is None:
        return "sem preço cadastrado para estimar o custo por hora de áudio"
    per_hour = AUDIO_TOKENS_PER_SECOND * 3600 * (price.audio_usd_m or price.input_usd_m) / 1_000_000
    return f"≈ {fmt_usd(per_hour)} por hora de áudio no modelo {cfg.fast_model}"


class GeneralPagesMixin(DetectCardMixin):
    """As páginas comuns do `SettingsDialog`."""
    store: Store
    platform: Platform
    hotkey_errors: dict[str, str]
    audio_capable: bool
    provider_tabs: ProviderTabs
    hf_token: QLineEdit
    _editors: dict[str, SettingEditor]

    def _add(self, page: SettingsPage, form: QFormLayout, key: str, editor: SettingEditor | None = None,
             badge: tuple[str, Tone] | None = None, *, compact: bool = False) -> SettingEditor:
        raise NotImplementedError

    def _keys_page(self) -> SettingsPage:
        page = SettingsPage(KEYS_TITLE, SUBTITLES[KEYS_TITLE])
        cards, hf = keys_cards(self.provider_tabs, self.hf_token)
        self.hf_badge: Badge = hf.badge
        self.hf_detail: QLabel = hf.detail
        for card in cards:
            page.content.addWidget(card)
        page.content.addWidget(note(STORAGE_NOTE))
        page.finish()
        self.hf_token.textChanged.connect(self._hf_changed)
        parent = self if isinstance(self, QWidget) else None
        self.hf_test = HfTestControl(self.hf_token, hf.button, self.platform.spawn_child, self.store.base_dir, parent)
        self.hf_test.shown.connect(self._hf_show)
        return page

    def _hf_changed(self, _text: str) -> None:
        self._hf_show("", Tone.NEUTRAL, "")

    def _hf_show(self, badge: str, value: Tone, detail: str) -> None:
        """U-113: o resultado do teste do token no selo, com a mensagem ao lado; sem selo, o do campo (informado ou não)."""
        if not badge:
            badge, value = hf_state(self.hf_token.text())
        self.hf_badge.setText(badge)
        self.hf_badge.set_tone(value)
        self.hf_detail.setText(detail)

    def _language_page(self) -> SettingsPage:
        """"Idioma e avisos" (F5.3, A-03): o idioma padrão, o tema manual (F6, U-014) e o aviso no canto da tela."""
        page = SettingsPage("Idioma e avisos", SUBTITLES["Idioma e avisos"], NOW)
        form = page.form()
        lang = ChoiceEditor(SETTING, default_language(self.store), [(label(code), code) for code in LANGUAGES])
        lang.widget.setToolTip("O idioma das reuniões novas (transcrição, legenda ao vivo e tudo o que a LLM escreve) e do chat "
                               "sobre todas as reuniões. Cada reunião guarda o seu: a gravada não muda daqui.")
        self.language_combo = lang.combo
        self._add(page, form, SETTING, lang)
        theme_ed = ChoiceEditor(THEME_SETTING, self.store.get_setting(THEME_SETTING), THEME_CHOICES)
        theme_ed.widget.setToolTip("Escolha claro, escuro ou seguir o Windows. Aplica na hora ao salvar; o Contraste Alto do "
                                   "sistema sempre prevalece.")
        self.theme_combo = theme_ed.combo
        self._add(page, form, THEME_SETTING, theme_ed)
        toast = self._add(page, form, TOAST_SECONDS)
        toast.widget.setToolTip("Quanto tempo o aviso do listener-meet (ata pronta, erro na fila, download...) fica no canto da "
                                "tela; com o mouse em cima ele não some. De 0 a 60; 0 desliga o aviso do app e volta ao balão "
                                "do Windows.")
        self._detect_card(page)                                  # F5.7 (U-094)
        page.finish()
        return page

    def _capture_page(self) -> SettingsPage:
        page = SettingsPage("Captura", SUBTITLES["Captura"], NOW)
        form = page.form()
        for key in CAPTURE_KEYS:
            self._add(page, form, key)
        screen = page.form(SCREEN_CARD)                        # F5.27: liga-se no "Antes de gravar"; aqui, a taxa e o tamanho
        for key in SCREEN_REC_KEYS:
            self._add(page, screen, key)
        page.add_note(screen, SCREEN_NOTE)
        presets = page.card("Presets")
        self.presets_panel = PresetsPanel(self.store)
        self.presets: QListWidget = self.presets_panel.list
        self.presets_panel.btn_delete.clicked.connect(self._delete_preset)
        presets.content.addWidget(self.presets_panel)
        page.finish()
        return page

    def _hotkeys_page(self) -> SettingsPage:
        """Os atalhos com captura direta de teclas (F6) e o estado do registro em selo (U-075)."""
        page = SettingsPage("Atalhos", SUBTITLES["Atalhos"], NOW)
        form = page.form()
        for key in HOTKEY_KEYS:
            combo = self.store.get_setting(key)
            failed = self.hotkey_errors.get(combo) if combo else None
            badge = (HOTKEY_FAILED, Tone.DANGER) if failed else (HOTKEY_OK, Tone.SUCCESS) if combo else None
            ed = self._add(page, form, key, HotkeyEditor(key, combo), badge=badge, compact=True)
            ed.widget.setMinimumWidth(HOTKEY_W)
            if failed:
                page.add_note(form, f"O Windows não registrou: {failed}")
        page.finish()
        return page

    def _processing_page(self) -> SettingsPage:
        """U-120 (A-34): o que mexe na identificação e no desempenho fica no "Avançado", fechado; os editores de lá nascem com
        a página (o Salvar valida e grava todos) e um erro de validação dentro dele o abre (`show_problem`)."""
        page = SettingsPage("Processamento", SUBTITLES["Processamento"], NOW)
        form = page.form()
        for key in PIPELINE_KEYS:
            if not SPECS[key].advanced:
                editor = GlossaryEditor(key, self.store.get_setting(key)) if key == GLOSSARY_KEY else None
                self._add(page, form, key, editor)
        self.advanced, advanced = page.group("Avançado")
        for key in PIPELINE_KEYS:
            if key == MODELS_DIR:
                self._models_dir_row(page, advanced)
            elif SPECS[key].advanced:
                self._add(page, advanced, key)
        self._transcriber_choice()
        page.finish()
        return page

    def _models_dir_row(self, page: SettingsPage, form: QFormLayout) -> None:
        """U-120: a pasta dos modelos com "Escolher…"; a pasta padrão à vista no campo vazio e o aviso da pasta nova."""
        ed = TextEditor(MODELS_DIR, self.store.get_setting(MODELS_DIR))
        self._editors[MODELS_DIR] = ed
        self.models_dir = ed.edit
        self.models_dir.setPlaceholderText(str(live_models_dir("")))
        browse = QPushButton("Escolher…")
        browse.clicked.connect(self._browse_models)
        row = QHBoxLayout()
        row.addWidget(self.models_dir, 1)
        row.addWidget(browse)
        form.addRow(SPECS[MODELS_DIR].label, row)
        self.models_note = page.add_note(form, NEW_MODELS_DIR)
        self.models_note.hide()
        self.models_dir.textChanged.connect(self._models_dir_changed)

    def _models_dir_changed(self, text: str) -> None:
        saved = self._editors[MODELS_DIR].saved
        self.models_note.setVisible(text.strip() != saved.strip())

    def _browse_models(self) -> None:
        parent = self if isinstance(self, QWidget) else None
        start = self.models_dir.text().strip() or str(live_models_dir(""))
        chosen = QFileDialog.getExistingDirectory(parent, "Pasta dos modelos", start)
        if chosen:
            self.models_dir.setText(chosen)

    def _transcriber_choice(self) -> None:
        """F3 item 9: a transcrição pela LLM só com um provedor ativo com chave cujo modelo rápido aceite áudio."""
        ed = self._editors["pipeline.transcriber"]
        i = ed.combo.findData("llm") if isinstance(ed, ChoiceEditor) else -1
        if i < 0 or not isinstance(ed, ChoiceEditor):
            return
        if not self.audio_capable:
            ed.combo.model().item(i).setEnabled(False)  # type: ignore[attr-defined]
            ed.combo.setToolTip("transcrição pela LLM: precisa de um provedor ativo com chave cujo modelo rápido aceite áudio")
        else:
            ed.combo.setToolTip(f"transcrição pela LLM: {audio_cost_text(self.store)}")

    def _llm_page(self) -> SettingsPage:
        page = SettingsPage("LLM", SUBTITLES["LLM"], NOW)
        form = page.form("Geral")
        for key in LLM_KEYS:
            self._add(page, form, key)
        page.card("Provedores").content.addWidget(self.provider_tabs)
        page.finish()
        return page

    def _data_page(self) -> SettingsPage:
        """O log (aplica agora) e a manutenção do banco (F6, U-010): tamanho, projeção, backup e mover pasta."""
        page = SettingsPage("Log e banco de dados", SUBTITLES["Log e banco de dados"], NOW)
        form = page.form("Log")
        log_path = TextEditor("log.path", self.store.get_setting("log.path"), str(self.store.default_log_path()))
        self._editors["log.path"] = log_path
        self.log_path = log_path.edit
        browse = QPushButton("Escolher…")
        browse.clicked.connect(self._browse_log)
        row = QHBoxLayout()
        row.addWidget(self.log_path, 1)
        row.addWidget(browse)
        form.addRow(SPECS["log.path"].label, row)
        self._add(page, form, "log.level")
        db = page.card("Banco de dados")
        self.db_panel = DbMaintenancePanel(self.store, self.platform)
        self.db_panel.db_moved.connect(self._on_db_moved)
        db.content.addWidget(self.db_panel)
        page.finish()
        return page

    def _on_db_moved(self, _new_dir: str) -> None:
        return None

    def _browse_log(self) -> None:
        parent = self if isinstance(self, QWidget) else None
        f, _ = QFileDialog.getSaveFileName(parent, "Arquivo de log", self.log_path.text(), "Log (*.log);;Todos (*)")
        if f:
            self.log_path.setText(f)

    def _delete_preset(self) -> None:
        it = self.presets.currentItem()
        if not it:
            return
        pid = self.presets_panel.selected_id()
        if pid is None:
            return
        _head, _, label = it.text().partition(":")
        # D-092: apagar pede confirmação, com o "Não" no Enter (como o descarte, D-076)
        name = label.split(" — ", 1)[0].strip()                       # "id: nome — fonte exe" na lista
        parent = self if isinstance(self, QWidget) else None
        answer = QMessageBox.question(parent, "Apagar preset", f"Apagar o preset {name}?",
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                      QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.store.delete_preset(pid)
        self.presets.takeItem(self.presets.row(it))
        self.presets_panel._sync_buttons()


__all__ = ["HOTKEY_FAILED", "HOTKEY_OK", "SUBTITLES", "THEME_CHOICES", "THEME_SETTING", "TOAST_SECONDS",
           "GeneralPagesMixin", "audio_cost_text", "breakable_path"]
