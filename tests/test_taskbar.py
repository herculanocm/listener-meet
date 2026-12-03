"""F5.13 (L1/L2/L3): a barra de tarefas e a trava de instância na camada de plataforma (`listener/platform/`). O Jump List
com objetos COM falsos (incluindo erro no meio, que abandona a lista) e, só no Windows, a lista real montada e abandonada
(`BeginList` e `AbortList`, nunca `CommitList`), a trava de instância única (`CreateMutexW`) e a dica de fixar."""
from __future__ import annotations

import ctypes
import logging
import sys
import uuid
from pathlib import Path
from typing import Any

import pytest

from listener.platform.base import Platform, TaskbarTask

ROOT = Path(__file__).resolve().parent.parent
EXE = r"C:\Programas\listener-meet\listener-meet.exe"
TITLES = ["Gravar…", "Histórico", "Fila de processamento", "Configurações"]
windows = pytest.mark.skipif(sys.platform != "win32", reason="o Jump List e a trava de verdade são do Windows")


def test_the_other_platforms_have_no_taskbar_menu_yet():
    assert Platform.set_taskbar_tasks(None, [TaskbarTask("Histórico", EXE)]) is False   # type: ignore[arg-type]


# ---------------------------------------------------------------- o caminho das chamadas, com objetos falsos (Windows)
class FakeList:
    def __init__(self, calls: list[Any]) -> None:
        self.calls = calls

    def SetAppID(self, app_id: str) -> None:  # noqa: N802 (o nome do método COM)
        self.calls.append(("SetAppID", app_id))

    def BeginList(self, _riid: Any) -> tuple[int, None]:  # noqa: N802 (o nome do método COM)
        self.calls.append("BeginList")
        return 10, None

    def AddUserTasks(self, _items: Any) -> None:  # noqa: N802 (o nome do método COM)
        self.calls.append("AddUserTasks")

    def CommitList(self) -> None:  # noqa: N802 (o nome do método COM)
        self.calls.append("CommitList")

    def AbortList(self) -> None:  # noqa: N802 (o nome do método COM)
        self.calls.append("AbortList")


class FakeItems:
    def __init__(self, calls: list[Any], fail_at: int | None) -> None:
        self.calls, self.fail_at = calls, fail_at

    def AddObject(self, link: Any) -> None:  # noqa: N802 (o nome do método COM)
        if len([c for c in self.calls if c == "AddObject"]) == self.fail_at:
            raise OSError(None, "falhou", None, 0x80004005 - 2**32)
        self.calls.append("AddObject")

    def QueryInterface(self, _interface: Any) -> FakeItems:  # noqa: N802 (o nome do método COM)
        return self


def _fake_com(monkeypatch: pytest.MonkeyPatch, fail_at: int | None = None) -> list[Any]:
    from listener.platform.win32 import jumplist

    calls: list[Any] = []
    made = {jumplist.ICustomDestinationList: FakeList(calls), jumplist.IObjectCollection: FakeItems(calls, fail_at)}
    monkeypatch.setattr(jumplist, "_create", lambda _clsid, interface: made[interface])
    monkeypatch.setattr(jumplist, "shell_link", lambda task: task.title)
    return calls


@windows
@pytest.mark.parametrize("commit", [True, False])
def test_the_calls_go_in_the_order_and_only_the_app_commits(monkeypatch, commit):
    from listener.platform.win32 import jumplist

    calls = _fake_com(monkeypatch)
    tasks = [TaskbarTask(t, EXE, ("--open", "x")) for t in TITLES]
    assert jumplist.publish("listener-meet", tasks, commit=commit) is True
    assert calls == [("SetAppID", "listener-meet"), "BeginList", *["AddObject"] * 4, "AddUserTasks",
                     "CommitList" if commit else "AbortList"]


@windows
def test_an_error_midway_abandons_the_list_and_logs_one_line_without_the_path(monkeypatch, caplog):
    from listener.platform.win32 import jumplist

    calls = _fake_com(monkeypatch, fail_at=2)
    with caplog.at_level(logging.INFO, logger="listener.platform.win32.jumplist"):
        assert jumplist.publish("listener-meet", [TaskbarTask(t, EXE) for t in TITLES]) is False
    assert calls == [("SetAppID", "listener-meet"), "BeginList", "AddObject", "AddObject", "AbortList"]
    assert "Jump List não atualizado (OSError 0x80004005)" in caplog.text and "Programas" not in caplog.text


# ---------------------------------------------------------------- a lista de verdade (Windows; nunca o `CommitList`)
@windows
def test_a_task_reads_back_the_exe_the_arguments_the_icon_and_the_title():
    from comtypes import GUID

    from listener.platform.win32 import jumplist

    task = TaskbarTask("Fila de processamento", r"C:\Programas\listener meet\listener-meet.exe", ("--open", "queue"))
    link = jumplist.shell_link(task)
    assert link.GetPath(0x4) == task.program                               # SLGP_RAWPATH: o caminho como foi dado
    assert link.GetArguments() == "--open queue" and link.GetDescription() == task.title
    assert link.GetIconLocation() == (task.program, 0)
    store = link.QueryInterface(jumplist.IPropertyStore)
    key = jumplist.PropertyKey(GUID(jumplist.PKEY_TITLE[0]), jumplist.PKEY_TITLE[1])
    value = store.GetValue(ctypes.byref(key))
    try:
        assert value.vt == jumplist.VT_LPWSTR and ctypes.wstring_at(value.value.pwszVal) == task.title
    finally:
        if sys.platform == "win32":                                    # o mypy das outras plataformas não tem o `windll`
            ctypes.windll.ole32.PropVariantClear(ctypes.byref(value))
    assert ctypes.sizeof(jumplist.PropVariant) == (24 if ctypes.sizeof(ctypes.c_void_p) == 8 else 16)


@windows
def test_the_real_list_is_built_whole_and_abandoned(caplog):
    from listener.platform.win32 import jumplist

    tasks = [TaskbarTask(title, EXE, ("--open", target))
             for title, target in zip(TITLES, ("record", "history", "queue", "settings"), strict=True)]
    with caplog.at_level(logging.INFO, logger="listener.platform.win32.jumplist"):
        assert jumplist.publish("listener-meet.teste", tasks, commit=False) is True
    assert "Jump List montado e abandonado: 4 tarefa(s)" in caplog.text


def test_the_log_of_the_jump_list_carries_no_path_nor_name():
    from tests.log_privacy import leaks

    assert leaks(ROOT / "listener/platform/win32/jumplist.py") == []


# ---------------------------------------------------------------- L1/L3: trava Win32 e dica de fixar (U-132)
PIN = ("Dica: para abrir o listener-meet com um clique, clique com o botão direito no ícone dele na barra de tarefas e "
       "escolha Fixar na barra de tarefas.")


def test_the_pin_hint_is_the_spec_line_on_windows_and_none_elsewhere():
    from listener.platform.win32.taskbar import Win32Taskbar

    assert Win32Taskbar().pin_hint() == PIN
    assert Platform.pin_hint(None) is None                                        # type: ignore[arg-type]


@windows
def test_the_lock_is_taken_once_per_name_and_the_focus_is_handed_over():
    from listener.platform.common import paths
    from listener.platform.win32.taskbar import Win32Taskbar
    from listener.service.recovery import service_lock_name

    real = service_lock_name(paths.config_dir())
    names = [f"listener-meet-teste-{uuid.uuid4().hex[:12]}" for _ in range(2)]
    assert real not in names
    taskbar = Win32Taskbar()
    assert taskbar.claim_instance(names[0]) is True
    assert taskbar.claim_instance(names[0]) is False                 # a trava já existe (aqui, deste mesmo processo)
    assert taskbar.claim_instance(names[1]) is True
    taskbar.hand_over_foreground()                                   # sem janela à frente, o Windows pode recusar: só não falha
