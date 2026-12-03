"""F5.8: o modo empacotado no código, sem empacotar. O comando do worker, da tela e do preparo da busca com `sys.frozen`
(relança o próprio `.exe`); o ambiente do subprocesso e `spawn_child` (pipes binários, prioridade e EcoQoS); a entrada do
microfone no caminho longo (`entry_name`) e as do próprio app (`own_entries`); o `setup()` do log sem stderr (o `.exe` sem
console); a exceção que escapa do `main()` no log antes do `shutdown`; os logs de lançamento sem caminho; e as flags de
criação dos filhos no Windows (sem o cursor de "carregando")."""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

import listener.__main__ as entry
from listener import log as applog
from listener.platform.common import process
from listener.platform.win32 import consent

EXE = r"C:\Programas\listener-meet\listener-meet.exe"


def test_the_packaged_app_relaunches_its_own_exe_with_the_flags(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", EXE)
    assert process.worker_command() == [EXE, "--worker"]
    assert process.worker_command(light=True) == [EXE, "--worker", "--light"]
    assert process.screen_command("D", 7) == [EXE, "--screen", "--db", "D", "--meeting", "7"]
    assert process.rag_prepare_command() == [EXE, "--prepare-rag"]
    assert process.rag_prepare_command("D") == [EXE, "--prepare-rag", "--db", "D"]


def test_the_venv_still_runs_the_package_and_builds_child_env(tmp_path, monkeypatch):
    monkeypatch.delattr(sys, "frozen", raising=False)
    assert process.worker_command() == [sys.executable, "-m", "listener", "--worker"]
    assert process.screen_command(tmp_path, 7) == [sys.executable, "-m", "listener", "--screen", "--db", str(tmp_path), "--meeting", "7"]
    assert process.rag_prepare_command() == [sys.executable, "-m", "listener", "--prepare-rag"]
    assert process.rag_prepare_command(tmp_path)[-3:] == ["--prepare-rag", "--db", str(tmp_path)]
    env = process.worker_env(2, {"PATH": "/x"})
    assert env["OMP_NUM_THREADS"] == env["MKL_NUM_THREADS"] == "2" and env["PATH"] == "/x"
    assert env["PYTHONUTF8"] == "1" and env["PYANNOTE_METRICS_ENABLED"] == "0"


def test_entry_name_falls_back_to_the_raw_path_when_it_cannot_resolve(monkeypatch):
    def unreadable(self: Path, strict: bool = False) -> Path:
        raise OSError("sem acesso")

    monkeypatch.setattr(Path, "resolve", unreadable)
    assert consent.entry_name(r"C:\Pasta\app.exe") == "C:#Pasta#app.exe"


def test_entry_name_turns_a_short_path_into_the_long_one(tmp_path):
    """O registro guarda o caminho longo; o `.exe` aberto por um caminho 8.3 (o `%TEMP%` desta máquina é `HERCUL~1.CON`)
    tem que dar a mesma entrada. Pulado onde o volume não gera nomes 8.3."""
    if sys.platform != "win32":
        pytest.skip("caminho 8.3 só existe no Windows")
    folder = tmp_path / "pasta com um nome bem comprido"
    folder.mkdir()
    exe = folder / "listener-meet.exe"
    exe.write_bytes(b"")
    buf = ctypes.create_unicode_buffer(1024)
    n = ctypes.WinDLL("kernel32", use_last_error=True).GetShortPathNameW(str(exe), buf, len(buf))
    long_path = str(exe.resolve())
    if not n or buf.value.lower() == long_path.lower():
        pytest.skip("o volume não gera nomes 8.3")
    assert "~" in buf.value
    assert consent.entry_name(buf.value) == consent.entry_name(long_path) == long_path.replace("\\", "#")
    assert consent.entry_name(buf.value, resolve=False) == buf.value.replace("\\", "#")


def test_own_entries_hold_the_raw_and_the_resolved_path(tmp_path, monkeypatch):
    """O `.exe` aberto por um caminho 8.3: não se sabe se o Windows guarda o cru ou o resolvido (unidade mapeada, `subst`,
    junção), então os dois tiram o próprio app."""
    if sys.platform != "win32":
        pytest.skip("caminho 8.3 só existe no Windows")
    folder = tmp_path / "outra pasta com nome comprido"
    folder.mkdir()
    exe = folder / "listener-meet.exe"
    exe.write_bytes(b"")
    buf = ctypes.create_unicode_buffer(1024)
    ctypes.WinDLL("kernel32", use_last_error=True).GetShortPathNameW(str(exe), buf, len(buf))
    if not buf.value or buf.value.lower() == str(exe.resolve()).lower():
        pytest.skip("o volume não gera nomes 8.3")
    consent.own_entries.cache_clear()
    try:
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(sys, "executable", buf.value)
        assert consent.own_entries() == {buf.value.replace("\\", "#").lower(), str(exe.resolve()).replace("\\", "#").lower()}
    finally:
        consent.own_entries.cache_clear()


def test_own_entries_are_the_exe_when_packaged_and_are_kept(monkeypatch):
    consent.own_entries.cache_clear()
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", EXE)
    monkeypatch.setattr(sys, "_base_executable", r"C:\Python312\python.exe", raising=False)
    try:
        assert consent.own_entries() == {"c:#programas#listener-meet#listener-meet.exe"}
        monkeypatch.setattr(sys, "executable", r"C:\Outro\outro.exe")
        assert consent.own_entries() == {"c:#programas#listener-meet#listener-meet.exe"}    # guardado no processo
    finally:
        consent.own_entries.cache_clear()


def test_setup_without_stderr_logs_only_to_the_file(tmp_path, monkeypatch):
    """O `.exe` aberto pelo Explorer não tem stderr (`sys.stderr` None): nenhum handler para ele, o arquivo segue."""
    applog.shutdown()
    monkeypatch.setattr(sys, "stderr", None)
    applog.setup("INFO")
    listener = applog._state.listener
    assert listener is not None and [h.name for h in listener.handlers] == []
    path = applog.attach_file(tmp_path / "logs" / "listener.log")
    applog.get_logger("teste").info("sem console")
    applog.flush()
    assert "sem console" in path.read_text(encoding="utf-8")


def test_the_versions_line_marks_the_exe(tmp_path, monkeypatch):
    applog.setup("INFO")
    path = applog.attach_file(tmp_path / "l.log")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    applog.log_versions()
    monkeypatch.delattr(sys, "frozen")
    applog.log_versions()
    applog.flush()
    lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if "listener-meet" in ln]
    assert f", {sys.platform}, exe, sqlite" in lines[0] and ", exe," not in lines[1]


def test_main_logs_the_escaping_exception_before_the_shutdown(tmp_path, monkeypatch):
    """Antes o `finally` tirava o handler e o `excepthook` rodava depois, sem arquivo: o traceback se perdia (F5.8)."""
    applog.setup("INFO")
    path = applog.attach_file(tmp_path / "l.log")

    def broken(_argv: Any) -> int:
        raise RuntimeError("módulo que faltou no build")

    monkeypatch.setattr(entry, "_dispatch", broken)
    with pytest.raises(RuntimeError):
        entry.main([])
    text = path.read_text(encoding="utf-8")
    assert "exceção não tratada" in text and "Traceback" in text and "RuntimeError: módulo que faltou no build" in text


def test_the_escaping_exception_reaches_stderr_once(capsys, monkeypatch):
    """R-03: o `main` loga a exceção (o stderr do venv) e o `excepthook`, que roda depois do `shutdown`, não a repete pelo
    `lastResort`; o aviso de queda continua indo ao notificador, se houver."""
    applog.shutdown()
    applog.setup("INFO")                                            # o handler de stderr no stderr capturado
    notes: list[str] = []
    applog.set_crash_notifier(notes.append)

    def broken(_argv: Any) -> int:
        raise RuntimeError("caiu no despacho")

    monkeypatch.setattr(entry, "_dispatch", broken)
    try:
        with pytest.raises(RuntimeError) as info:
            entry.main([])
        applog.handle_exception(RuntimeError, info.value, info.value.__traceback__)    # o excepthook, depois do main
    finally:
        applog.set_crash_notifier(None)
    err = capsys.readouterr().err
    assert err.count("exceção não tratada") == 1 and err.count("Traceback") == 1 and err.count("caiu no despacho") == 2
    assert notes == ["RuntimeError: caiu no despacho"]


def test_launch_logs_keep_only_the_exe_name_and_the_flags(tmp_path):
    exe, db = str(tmp_path / "listener-meet.exe"), str(tmp_path / "banco")
    assert applog.argv_text([exe, "--prepare-rag", "--db", db]) == "listener-meet.exe --prepare-rag --db"
    assert applog.argv_text([exe, "--screen", "--db", db, "--meeting", "7"]) == "listener-meet.exe --screen --db --meeting 7"
    assert applog.argv_text(process.worker_command()).endswith(" -m listener --worker") and applog.argv_text([]) == ""


def test_launch_logs_drop_the_value_of_path_flags_also_inline_and_relative(tmp_path):
    """R-06: `--db=PASTA` sai inteiro só como `--db`; o valor das flags de caminho sai mesmo relativo e sem barra."""
    exe, db = str(tmp_path / "listener-meet.exe"), str(tmp_path / "banco")
    assert applog.argv_text([exe, "--screen", f"--db={db}", "--meeting=7"]) == "listener-meet.exe --screen --db --meeting=7"
    assert applog.argv_text([exe, "--worker", "--db", "banco", "--once"]) == "listener-meet.exe --worker --db --once"
    assert applog.argv_text([exe, "--selftest", "--app", "Teams.exe", "--check=relatorio"]) == \
        "listener-meet.exe --selftest --app --check"
    assert applog.argv_text([exe, str(tmp_path / "script.py"), "--worker", "listener"]) == \
        "listener-meet.exe --worker listener"


def test_the_children_start_without_the_busy_cursor(monkeypatch):
    """Com o `.exe` os filhos são processos de janela: sem `STARTF_FORCEOFFFEEDBACK` o Windows mostraria o cursor de
    "carregando" a cada worker e filho interativo. As flags seguem: sem janela, o worker abaixo do normal e, pela F5.18
    (PF-02), os filhos de `spawn_child` em NORMAL."""
    if sys.platform != "win32":
        pytest.skip("as flags de criação só existem no Windows")
    from listener.platform.win32 import platform as win_platform

    seen: list[dict[str, Any]] = []

    class FakePopen:
        pid = 4321

        def __init__(self, argv: list[str], **kw: Any) -> None:
            seen.append(kw)

    monkeypatch.setattr(win_platform.subprocess, "Popen", FakePopen)
    plat = win_platform.Win32Platform()
    assert plat.spawn_detached(["x.exe", "--worker"]) == 4321
    plat.spawn_child(["x.exe", "--screen"])
    for kw in seen:
        assert kw["startupinfo"].dwFlags & win_platform.STARTF_FORCEOFFFEEDBACK
    assert seen[0]["creationflags"] == win_platform.WORKER_FLAGS == win_platform.CREATE_NO_WINDOW | win_platform.BELOW_NORMAL_PRIORITY_CLASS
    assert seen[1]["creationflags"] == win_platform.CHILD_FLAGS == win_platform.CREATE_NO_WINDOW | win_platform.NORMAL_PRIORITY_CLASS
    assert seen[0]["stdout"] == subprocess.DEVNULL and seen[1]["stdout"] == subprocess.PIPE


@pytest.mark.lento                                           # D-050: subprocesso
def test_spawn_child_has_binary_pipes_and_lower_priority():
    """stdin e stdout binários (nada de tradução de fim de linha), stderr descartado; no posix, nice +10 pelo pai."""
    code = ("import os, sys; d = sys.stdin.buffer.read(); sys.stderr.write('ruído' * 100); "
            "sys.stdout.buffer.write(d[::-1] + str(os.nice(0) if hasattr(os, 'nice') else -99).encode())")
    p = process.spawn_child([sys.executable, "-c", code])
    out, err = p.communicate(b"a\r\nb\x00\xff", timeout=30)
    assert p.returncode == 0 and err is None and out[:6] == b"\xff\x00b\n\ra"
    if sys.platform != "win32":
        assert int(out[6:]) == min(process.NICE_MAX, os.nice(0) + process.NICE_STEP)
        assert process.lower_priority_of(2**22 + 12345) is False                                # pid inexistente: não levanta
        assert process.disable_own_power_throttling() is False and process.sync_stdout_handle() is None


@pytest.mark.lento                                           # D-050: subprocesso
def test_win32_spawn_child_is_normal_priority_without_window():
    """Só no Windows: prioridade NORMAL pelas flags de criação (F5.18 PF-02), pipes binários e EcoQoS desligado no próprio
    processo."""
    if sys.platform != "win32":
        pytest.skip("Win32Platform.spawn_child só existe no Windows")
    from listener.platform.win32.platform import (NORMAL_PRIORITY_CLASS, POWER_THROTTLING_EXECUTION_SPEED, PROCESS_POWER_THROTTLING,
                                                  ProcessPowerThrottlingState, Win32Platform)

    plat = Win32Platform()
    p = plat.spawn_child([sys.executable, "-c", "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())"])
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = ctypes.c_void_p
        h = k32.OpenProcess(0x1000, False, p.pid)                                                # PROCESS_QUERY_LIMITED_INFORMATION
        assert k32.GetPriorityClass(ctypes.c_void_p(h)) == NORMAL_PRIORITY_CLASS
        k32.CloseHandle(ctypes.c_void_p(h))
    finally:
        out, _ = p.communicate(b"\r\n\x00", timeout=30)                                          # type: ignore[attr-defined]
    assert out == b"\r\n\x00"
    if plat.disable_own_power_throttling():
        state = ProcessPowerThrottlingState(1, 0, 0)
        k32.GetCurrentProcess.restype = ctypes.c_void_p
        if k32.GetProcessInformation(ctypes.c_void_p(k32.GetCurrentProcess()), PROCESS_POWER_THROTTLING, ctypes.byref(state),
                                     ctypes.sizeof(state)):                                      # Windows 11 e Server 2022+
            assert state.ControlMask & POWER_THROTTLING_EXECUTION_SPEED and not state.StateMask & POWER_THROTTLING_EXECUTION_SPEED
