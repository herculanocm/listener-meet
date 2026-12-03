"""F5.13 / F6: privacidade do log da trava de instância (`platform/win32/taskbar.py`), o comando `--open` e o despacho
de `listener.__main__` (filhos e diagnósticos sem abrir serviço, e saída 2 amigável sem subcomando)."""
from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import listener.__main__ as entry
from listener.model import OpenTarget
from listener.platform.common import process

ROOT = Path(__file__).resolve().parent.parent
EXE = r"C:\Programas\listener-meet\listener-meet.exe"


def test_the_log_of_the_lock_carries_no_path_nor_name():
    """D-053: nenhum caminho (a pasta de configuração traz o nome do usuário), nome ou título no log da trava."""
    from tests.log_privacy import leaks

    assert leaks(ROOT / "listener/platform/win32/taskbar.py") == []


def test_the_open_command_is_the_exe_when_packaged_and_the_package_in_the_venv(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", EXE)
    assert process.open_command(OpenTarget.QUEUE) == [EXE, "--open", "queue"]
    monkeypatch.delattr(sys, "frozen")
    monkeypatch.setattr(sys, "executable", "python")
    assert process.open_command("record") == ["python", "-m", "listener", "--open", "record"]


# ---------------------------------------------------------------- Aceite 2: o despacho
def _fake_subcommands(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    calls: list[Any] = []

    def child(module: str) -> Callable[[list[str]], int]:
        def main(argv: list[str]) -> int:
            calls.append((module, argv))
            return 7
        return main

    def diagnostic(name: str) -> Callable[[Any], int]:
        def fn(_args: Any) -> int:
            calls.append(name)
            return 5
        return fn

    for module in ("listener.pipeline.worker", "listener.live.proc", "listener.pipeline.hf_check",
                   "listener.screen_rec.proc", "listener.service.server"):
        monkeypatch.setitem(sys.modules, module, SimpleNamespace(main=child(module)))
    for name in ("selftest", "check", "downgrade"):
        monkeypatch.setattr(entry, name, diagnostic(name))
    return calls


def test_the_children_and_the_diagnostics_dispatch_without_asking_for_the_lock(monkeypatch):
    calls = _fake_subcommands(monkeypatch)
    assert entry._dispatch(["--worker", "--db", "D", "--light"]) == 7
    assert entry._dispatch(["--live", "--db", "D", "--meeting", "3"]) == 7
    assert entry._dispatch(["--hf-check", "--db", "D"]) == 7
    assert entry._dispatch(["--screen", "--db", "D", "--meeting", "3"]) == 7
    assert entry._dispatch(["--service", "--db", "D", "--port", "0"]) == 7
    assert calls == [("listener.pipeline.worker", ["--db", "D", "--light"]), ("listener.live.proc", ["--db", "D", "--meeting", "3"]),
                     ("listener.pipeline.hf_check", ["--db", "D"]), ("listener.screen_rec.proc", ["--db", "D", "--meeting", "3"]),
                     ("listener.service.server", ["--db", "D", "--port", "0"])]
    calls.clear()
    assert [entry._dispatch(a) for a in (["--selftest"], ["--check", "D"], ["--downgrade", "D", "8"])] == [5, 5, 5]
    assert calls == ["selftest", "check", "downgrade"]


def test_main_without_subcommand_exits_2_with_friendly_guidance(capsys):
    assert entry.main([]) == 2
    err = capsys.readouterr().err
    assert "listener-meet.exe" in err and "--service" in err
