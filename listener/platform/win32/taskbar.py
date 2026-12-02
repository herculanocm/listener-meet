"""F5.13: o listener-meet na barra de tarefas (`Win32Taskbar`, herdada pelo `Win32Platform`; o `platform.py` não cresce).

L1 (U-129): a trava de instância única é um mutex `Local\\<nome>` (da sessão do usuário; o nome vem de quem chama, com o
resumo da pasta de configuração), segurado pela vida do processo: o Windows o solta quando o processo sai, mesmo numa queda.
`ERROR_ALREADY_EXISTS` é outra instância; `ERROR_ACCESS_DENIED` também (a de outro processo com outros direitos, como uma
elevada). Qualquer outra falha abre o app sem a trava, como antes dela, com uma linha de log. `AllowSetForegroundWindow`
(`ASFW_ANY`): o processo novo, a quem o clique do usuário deu o direito de trazer janela à frente, o passa adiante antes do
pedido; o que roda usa o `bring_to_front` de sempre. Instâncias próprias do kernel32 e do user32 (`WinDLL`), com as
assinaturas daqui, sem mexer nas de outros módulos. Nada daqui roda fora do Windows.

L2 (U-131): o Jump List em `jumplist.py` (o comtypes só é importado ali, na primeira chamada), com o AppUserModelID do
processo (`platform.py`). L3 (U-132): o texto da dica de fixar, porque o Windows não deixa o app se fixar sozinho."""
from __future__ import annotations

import ctypes
import functools
import sys
from collections.abc import Sequence
from typing import Any

from ...log import get_logger
from ..base import TaskbarTask

log = get_logger("platform.win32.taskbar")

ERROR_FILE_NOT_FOUND, ERROR_ACCESS_DENIED, ERROR_ALREADY_EXISTS = 2, 5, 183
SYNCHRONIZE = 0x00100000                               # F6.5: menor direito para consultar mutex existente sem tomá-lo
ASFW_ANY = 0xFFFFFFFF                                  # (DWORD)-1: qualquer processo pode trazer janela à frente
_HELD: list[int] = []                                  # o handle do mutex vive o processo inteiro (fechar soltaria a trava)
PIN_HINT = ("Dica: para abrir o listener-meet com um clique, clique com o botão direito no ícone dele na barra de tarefas e "
            "escolha Fixar na barra de tarefas.")


@functools.cache
def _kernel32() -> Any:
    if sys.platform != "win32":
        raise OSError("kernel32 só existe no Windows")
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
    k32.CreateMutexW.restype = wintypes.HANDLE
    k32.OpenMutexW.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR)
    k32.OpenMutexW.restype = wintypes.HANDLE
    k32.CloseHandle.argtypes = (wintypes.HANDLE,)
    k32.CloseHandle.restype = wintypes.BOOL
    return k32


@functools.cache
def _user32() -> Any:
    if sys.platform != "win32":
        raise OSError("user32 só existe no Windows")
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.AllowSetForegroundWindow.argtypes = (wintypes.DWORD,)
    user32.AllowSetForegroundWindow.restype = wintypes.BOOL
    return user32


class Win32Taskbar:
    """F5.13: a barra de tarefas no `Win32Platform`. `claim_instance` e `hand_over_foreground` na thread da interface, na
    abertura, antes do tema e do banco."""

    def claim_instance(self, name: str) -> bool:
        if sys.platform != "win32":
            return True
        try:
            k32 = _kernel32()
            ctypes.set_last_error(0)
            handle = k32.CreateMutexW(None, False, f"Local\\{name}")
            error = ctypes.get_last_error()
        except Exception as e:
            log.warning("trava de instância indisponível (%s); o app abre sem ela", e)
            return True
        if not handle:
            if error == ERROR_ACCESS_DENIED:
                log.info("trava de instância segurada por um processo com outros direitos (erro %s)", error)
                return False
            log.warning("trava de instância indisponível (erro %s); o app abre sem ela", error)
            return True
        if error == ERROR_ALREADY_EXISTS:
            k32.CloseHandle(handle)
            return False
        _HELD.append(int(handle))
        return True

    def instance_exists(self, name: str) -> bool:
        """F6.5 (A3): consulta se `Local\\<name>` existe sem criar nem tomar a trava; erro conta como existente."""
        if sys.platform != "win32":
            return False
        try:
            k32 = _kernel32()
            ctypes.set_last_error(0)
            handle = k32.OpenMutexW(SYNCHRONIZE, False, f"Local\\{name}")
            error = ctypes.get_last_error()
        except Exception as e:
            log.warning("consulta da trava de instância falhou (%s); assumindo ocupada", type(e).__name__)
            return True
        if handle:
            k32.CloseHandle(handle)
            return True
        if error == ERROR_FILE_NOT_FOUND:
            return False
        if error == ERROR_ACCESS_DENIED:
            log.info("consulta da trava de instância: ocupada por processo com outros direitos (erro %s)", error)
            return True
        log.warning("consulta da trava de instância falhou (erro %s); assumindo ocupada", error)
        return True

    def hand_over_foreground(self) -> None:
        if sys.platform != "win32":
            return
        try:
            if not _user32().AllowSetForegroundWindow(ASFW_ANY):
                log.debug("AllowSetForegroundWindow recusou (erro %s)", ctypes.get_last_error())
        except Exception as e:
            log.debug("AllowSetForegroundWindow: %s", e)

    def set_taskbar_tasks(self, tasks: Sequence[TaskbarTask]) -> bool:
        """L2 (U-131): o Jump List (`jumplist.py`) com o AppUserModelID do processo, na thread da interface."""
        if sys.platform != "win32":
            return False
        try:
            from . import jumplist
        except Exception as e:                             # sem o comtypes (o extra `win32` ausente)
            log.warning("Jump List indisponível: o comtypes não carregou (%s)", type(e).__name__)
            return False
        from .platform import APP_USER_MODEL_ID

        return jumplist.publish(APP_USER_MODEL_ID, tasks)

    def pin_hint(self) -> str | None:
        return PIN_HINT
