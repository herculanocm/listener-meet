"""Editor de atalhos globais por captura direta de teclas (F6, CP8).

`HotkeyEdit(QLineEdit)` captura combinações no formato aceito por `platform.hotkeys().validate()`
(ex.: `ctrl+alt+shift+m`), limpa com `Backspace`/`Delete`/`Esc` sem modificadores e preserva `Tab` e `Enter`
sem modificadores para navegação e acionamento do botão padrão do diálogo (`D-061`, `R-02`).
`HotkeyEditor` herda de `TextEditor` para manter compatibilidade total com `raw()`, `set_raw()` e os testes."""
from __future__ import annotations

from typing import override

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QLineEdit

from .settings_editors import SettingEditor, TextEditor

K = Qt.Key
M = Qt.KeyboardModifier

MODIFIER_KEYS = frozenset({
    K.Key_Control, K.Key_Shift, K.Key_Alt, K.Key_AltGr, K.Key_Meta, K.Key_Super_L, K.Key_Super_R,
})
PASSTHROUGH_KEYS = frozenset({K.Key_Tab, K.Key_Backtab, K.Key_Return, K.Key_Enter})
CLEAR_KEYS = frozenset({K.Key_Backspace, K.Key_Delete, K.Key_Escape})

NAMED_QT_KEYS: dict[Qt.Key, str] = {
    K.Key_Space: "space",
    K.Key_Tab: "tab",
    K.Key_Return: "enter",
    K.Key_Enter: "enter",
    K.Key_Escape: "esc",
    K.Key_Backspace: "backspace",
    K.Key_Delete: "delete",
    K.Key_Insert: "insert",
    K.Key_Home: "home",
    K.Key_End: "end",
    K.Key_PageUp: "pageup",
    K.Key_PageDown: "pagedown",
    K.Key_Left: "left",
    K.Key_Up: "up",
    K.Key_Right: "right",
    K.Key_Down: "down",
    K.Key_Pause: "pause",
    K.Key_Print: "printscreen",
    K.Key_ScrollLock: "scrolllock",
    K.Key_NumLock: "numlock",
}


def key_name_from_qt(key: int) -> str | None:
    """Converte um `Qt.Key` para o nome aceito por `platform/common/hotkeys.py`, ou None."""
    if K.Key_A.value <= key <= K.Key_Z.value:
        return chr(ord("a") + (key - K.Key_A.value))
    if K.Key_0.value <= key <= K.Key_9.value:
        return chr(ord("0") + (key - K.Key_0.value))
    if K.Key_F1.value <= key <= K.Key_F24.value:
        return f"f{key - K.Key_F1.value + 1}"
    try:
        qt_key = Qt.Key(key)
    except ValueError:
        return None
    return NAMED_QT_KEYS.get(qt_key)


def format_hotkey(modifiers: Qt.KeyboardModifier, key: int) -> str | None:
    """Monta a string de atalho (`ctrl+alt+shift+m`) a partir de modificadores + tecla Qt, ou None se incompleto."""
    try:
        if Qt.Key(key) in MODIFIER_KEYS:
            return None
    except ValueError:
        pass
    name = key_name_from_qt(key)
    if name is None:
        return None
    mods: list[str] = []
    if modifiers & M.ControlModifier:
        mods.append("ctrl")
    if modifiers & M.AltModifier:
        mods.append("alt")
    if modifiers & M.ShiftModifier:
        mods.append("shift")
    if modifiers & M.MetaModifier:
        mods.append("win")
    is_fkey = name.startswith("f") and name[1:].isdigit()
    if not mods and not is_fkey:
        return None
    return "+".join([*mods, name])


class HotkeyEdit(QLineEdit):
    """Campo de captura direta de atalho; `Backspace`/`Esc` limpa, `Tab`/`Enter` sem modificadores seguem normais."""

    def __init__(self, text: str = "") -> None:
        super().__init__(text)
        self.setPlaceholderText("Pressione o atalho (Backspace limpa)")
        self.setClearButtonEnabled(True)
        self.setToolTip("Clique aqui e pressione a combinação desejada (ex.: Ctrl+Alt+Shift+M). Backspace ou Esc limpa.")

    @override
    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        mods = event.modifiers() & (M.ControlModifier | M.AltModifier | M.ShiftModifier | M.MetaModifier)
        try:
            qt_key = Qt.Key(key)
        except ValueError:
            qt_key = K.Key_unknown
        if qt_key in MODIFIER_KEYS:
            event.accept()
            return
        if mods == M.NoModifier and qt_key in PASSTHROUGH_KEYS:
            super().keyPressEvent(event)
            return
        if mods == M.NoModifier and qt_key in CLEAR_KEYS:
            self.clear()
            event.accept()
            return
        combo = format_hotkey(mods, key)
        if combo is not None:
            self.setText(combo)
            event.accept()
            return
        event.accept()


class HotkeyEditor(TextEditor):
    """Editor de atalho baseado em `TextEditor` (preserva `raw()`, `set_raw()` e `.edit` como `QLineEdit`)."""

    def __init__(self, key: str, raw: str) -> None:
        SettingEditor.__init__(self, key, raw)
        self.fallback = ""
        self.edit = HotkeyEdit()
        self.widget = self.edit
        self.set_raw(raw)


__all__ = ["HotkeyEdit", "HotkeyEditor", "format_hotkey", "key_name_from_qt"]
