"""F5.8: as partes puras de `scripts/build_exe.py`, sem empacotar. O comando do PyInstaller (em pasta, sem console, os
pacotes que a análise não vê e os fakes/legado de fora); a recusa em duas camadas (o `.exe` aberto, com `opener` injetado,
e a pasta antiga trocada de lado e devolvida, também quando o build cai, e o `.old` que sobrou); a versão do arquivo, o
commit carimbado e o zip para compartilhar (D-081); o lançador; e a sonda sem caminho do usuário nos erros."""
from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
import zipfile
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


build_exe = _load("build_exe")
build_tauri = _load("build_tauri")
exe_probe = _load("exe_probe")


def test_the_command_is_a_windowed_folder_without_the_fakes():
    cmd = build_exe.pyinstaller_command(Path("launcher.py"), Path("icone.ico"), Path("versao.txt"), ["numpy", "torch"])
    for flag in ("--onedir", "--windowed", "--noconfirm", "--exclude-module=tests", "--exclude-module=PySide6",
                 "--exclude-module=shiboken6", "--exclude-module=tkinter", "--exclude-module=pytest",
                 "--collect-submodules=listener", "--name=listener-meet-core",
                 f"--distpath={build_exe.OUT / 'work' / 'pyinstaller-dist'}", "--icon=icone.ico", "--version-file=versao.txt",
                 "--hidden-import=truststore", "--hidden-import=exe_probe", "--copy-metadata=numpy", "--copy-metadata=torch",
                 "--python-option=X utf8"):
        assert flag in cmd
    assert "--clean" not in cmd
    clean_cmd = build_exe.pyinstaller_command(Path("launcher.py"), Path("icone.ico"), Path("versao.txt"), ["numpy"], clean=True)
    assert "--clean" in clean_cmd
    for package in ("av", "filelock"):
        assert f"--collect-submodules={package}" in cmd
    assert f"--additional-hooks-dir={build_exe.HOOKS_DIR}" in cmd
    assert "--exclude-module=torchcodec" in cmd and "--exclude-module=pyannote.audio.sample" in cmd
    for package in ("faster_whisper", "pyannote.audio", "lightning"):
        assert f"--collect-data={package}" in cmd
    assert "--onefile" not in cmd and cmd[-1] == "launcher.py" and cmd[1:3] == ["-m", "PyInstaller"]
    assert build_exe.ICON.is_file()


def test_the_refusal_when_the_old_exe_is_open(tmp_path):
    dist = tmp_path / "listener-meet"
    assert build_exe.check_not_running(dist) is None                          # primeiro build: nada a recusar
    dist.mkdir()

    def busy(path: Path, mode: str) -> Any:
        raise PermissionError(13, "o arquivo está em uso por outro processo")

    for exe_name in ("listener-meet.exe", "listener-meet-core.exe"):
        (dist / exe_name).write_bytes(b"MZ")
        assert build_exe.check_not_running(dist, opener=busy) == build_exe.REFUSAL
        assert build_exe.check_not_running(dist) is None                      # fechado: abre para escrita
        (dist / exe_name).unlink()
    assert "Gerenciador de Tarefas" in build_exe.REFUSAL and "feche o listener-meet" in build_exe.REFUSAL


def _folder(path: Path, marker: str) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    (path / "listener-meet.exe").write_text(marker, encoding="utf-8")
    (path / "listener-meet-core.exe").write_text(marker, encoding="utf-8")
    return path


def _stage_core(out: Path, marker: str = "core") -> Path:
    core = out / "work" / "pyinstaller-dist" / "listener-meet-core"
    core.mkdir(parents=True, exist_ok=True)
    (core / "listener-meet-core.exe").write_text(marker, encoding="utf-8")
    return core


def _fake_ui(tmp_path: Path, *, ok: bool = True) -> Callable[[Path, Path], tuple[Path, float]]:
    def _build(_root: Path, _out: Path) -> tuple[Path, float]:
        ui_exe = tmp_path / "tauri-release" / "listener-meet-ui.exe"
        if ok:
            ui_exe.parent.mkdir(parents=True, exist_ok=True)
            ui_exe.write_text("tauri", encoding="utf-8")
        return ui_exe, 1.5
    return _build


def test_the_old_folder_goes_aside_and_leaves_when_the_build_works(tmp_path):
    dist = _folder(tmp_path / "listener-meet", "antigo")
    old = build_exe.move_aside(dist)
    assert old == tmp_path / "listener-meet.old" and not dist.exists()
    assert (old / "listener-meet.exe").read_text(encoding="utf-8") == "antigo"
    _folder(dist, "novo")
    assert build_exe.settle(dist, old, ok=True) is None
    assert not old.exists() and (dist / "listener-meet.exe").read_text(encoding="utf-8") == "novo"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["listener-meet"]          # nem `.old` nem `.apagar`
    assert build_exe.move_aside(tmp_path / "nada") is None and build_exe.settle(dist, None, ok=False) is None


def test_the_old_folder_comes_back_when_the_build_fails(tmp_path):
    dist = _folder(tmp_path / "listener-meet", "antigo")
    old = build_exe.move_aside(dist)
    _folder(dist, "incompleto")                                                 # o PyInstaller parou no meio
    assert build_exe.settle(dist, old, ok=False) is None
    assert (dist / "listener-meet.exe").read_text(encoding="utf-8") == "antigo"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["listener-meet"]


def test_a_folder_with_something_open_is_never_half_deleted(tmp_path, monkeypatch):
    """R-02: apagar é renomear antes; com algo aberto lá dentro a renomeação falha e a pasta fica inteira, com o aviso (o
    dono abriu o `.exe` antigo no meio do build)."""
    dist = _folder(tmp_path / "listener-meet", "antigo")
    old = build_exe.move_aside(dist)
    _folder(dist, "novo")
    rename = Path.rename

    def busy(self: Path, target: Any) -> Path:
        if str(target).endswith(".apagar"):
            raise PermissionError(13, "em uso")
        return rename(self, target)

    monkeypatch.setattr(Path, "rename", busy)
    warning = build_exe.settle(dist, old, ok=True)
    assert warning is not None and "listener-meet.old" in warning and str(tmp_path) not in warning
    assert old is not None and (old / "listener-meet.exe").read_text(encoding="utf-8") == "antigo"
    warning = build_exe.settle(dist, old, ok=False)                            # a parcial também não sai pela metade
    assert warning is not None and (dist / "listener-meet.exe").read_text(encoding="utf-8") == "novo"


def test_an_old_folder_left_alone_by_a_killed_build_comes_back_first(tmp_path):
    """Um build morto (o processo, não o Python) deixou só o `.old`: ele é a pasta boa, volta e segue o caminho normal."""
    _folder(tmp_path / "listener-meet.old", "bom")
    dist = tmp_path / "listener-meet"
    old = build_exe.move_aside(dist)
    assert old == tmp_path / "listener-meet.old" and not dist.exists()
    assert (old / "listener-meet.exe").read_text(encoding="utf-8") == "bom"


def test_an_old_folder_next_to_a_new_one_is_the_owners_choice(tmp_path, monkeypatch, capsys):
    """O `.old` e uma pasta nova lado a lado: só o dono sabe qual vale. O build recusa e não mexe em nenhuma das duas."""
    old = _folder(tmp_path / "dist" / "listener-meet.old", "bom")
    dist = _folder(tmp_path / "dist" / "listener-meet", "parcial")

    def never(*_: Any) -> Any:
        raise AssertionError("não devia preparar nada")

    monkeypatch.setattr(build_exe, "prepare", never)
    assert build_exe.build("0.4.0", dist=dist, out=tmp_path, run=lambda cmd: 0) == 2
    assert build_exe.INTERRUPTED in capsys.readouterr().err
    assert (old / "listener-meet.exe").read_text(encoding="utf-8") == "bom"
    assert (dist / "listener-meet.exe").read_text(encoding="utf-8") == "parcial"


def _prepared(failed: list[str]) -> Any:
    return build_exe.Prepared(Path("l.py"), Path("i.ico"), Path("v.txt"), ["numpy"], failed)


def test_an_interrupted_pyinstaller_gives_the_old_folder_back(tmp_path, monkeypatch):
    """R-01: Ctrl+C (ou exceção) no meio do PyInstaller: o `finally` tira a pasta parcial e devolve a antiga."""
    dist = _folder(tmp_path / "dist" / "listener-meet", "antigo")
    monkeypatch.setattr(build_exe, "prepare", lambda *_: _prepared([]))

    def ctrl_c(_cmd: list[str]) -> int:
        _stage_core(tmp_path, "parcial")
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        build_exe.build("0.4.0", dist=dist, out=tmp_path, run=ctrl_c, build_ui=_fake_ui(tmp_path))
    assert (dist / "listener-meet.exe").read_text(encoding="utf-8") == "antigo"
    assert sorted(p.name for p in dist.parent.iterdir()) == ["listener-meet"]


def test_a_build_that_works_leaves_one_folder_and_the_probe_failures(tmp_path, monkeypatch):
    """R-09: os módulos que a sondagem da metadata não importou vão ao build-info.json (o stderr os mostra no `prepare`)."""
    dist = _folder(tmp_path / "dist" / "listener-meet", "antigo")
    monkeypatch.setattr(build_exe, "prepare", lambda *_: _prepared(["listener.algum"]))

    def works(_cmd: list[str]) -> int:
        _stage_core(tmp_path, "novo")
        return 0

    assert build_exe.build("0.4.0", dist=dist, out=tmp_path, run=works, build_ui=_fake_ui(tmp_path)) == 0
    assert (dist / "listener-meet.exe").read_text(encoding="utf-8") == "tauri"
    assert (dist / "listener-meet-core.exe").read_text(encoding="utf-8") == "novo"
    assert sorted(p.name for p in dist.parent.iterdir()) == ["listener-meet"]
    info = json.loads((tmp_path / "build-info.json").read_text(encoding="utf-8"))
    assert info["exit"] == 0 and info["metadata_probe_failed"] == ["listener.algum"] and info["files"] == 2
    assert "pyinstaller_seconds" in info and info["tauri_seconds"] == 1.5 and "tauri_mb" in info


def test_a_build_without_the_exe_counts_as_failed(tmp_path, monkeypatch):
    dist = _folder(tmp_path / "dist" / "listener-meet", "antigo")
    monkeypatch.setattr(build_exe, "prepare", lambda *_: _prepared([]))
    assert build_exe.build("0.4.0", dist=dist, out=tmp_path, run=lambda cmd: 0, build_ui=_fake_ui(tmp_path)) == 1
    assert (dist / "listener-meet.exe").read_text(encoding="utf-8") == "antigo"


def test_the_old_folder_comes_back_when_the_tauri_build_fails(tmp_path, monkeypatch):
    dist = _folder(tmp_path / "dist" / "listener-meet", "antigo")
    monkeypatch.setattr(build_exe, "prepare", lambda *_: _prepared([]))
    assert build_exe.build("0.4.0", dist=dist, out=tmp_path, run=lambda _c: (_stage_core(tmp_path), 0)[1],
                           build_ui=_fake_ui(tmp_path, ok=False)) == 1
    assert (dist / "listener-meet.exe").read_text(encoding="utf-8") == "antigo"
    assert sorted(p.name for p in dist.parent.iterdir()) == ["listener-meet"]


def test_the_file_version_has_four_integer_parts():
    assert build_exe.version_tuple("0.4.0") == (0, 4, 0, 0)
    assert build_exe.version_tuple("1.2.3.4.5") == (1, 2, 3, 4)
    assert build_exe.version_tuple("0.5.0rc1") == (0, 5, 0, 0)
    assert build_exe.version_tuple("2") == (2, 0, 0, 0)


def test_the_launcher_dispatches_the_app_the_probe_and_the_multiprocessing_child():
    code = build_exe.LAUNCHER
    compile(code, "listener_meet.py", "exec")
    assert "from listener.__main__ import main" in code and 'sys.argv[1:2] == ["--probe"]' in code
    assert '"--multiprocessing-fork" in sys.argv' in code and "freeze_support()" in code


def test_the_script_refuses_outside_windows(monkeypatch, capsys):
    monkeypatch.setattr(sys, "platform", "linux")
    assert build_exe.main() == 2 and "só para o Windows" in capsys.readouterr().err


def test_the_version_file_carries_the_name_and_the_version():
    text = build_exe.VERSION_INFO.format(v=build_exe.version_tuple("0.5.0"), s="0.5.0", ps="0.5.0+45fb4ad", name="listener-meet",
                                         exe="listener-meet.exe")
    assert "filevers=(0, 5, 0, 0)" in text and "'FileDescription', 'listener-meet'" in text and "'FileVersion', '0.5.0'" in text
    assert "'ProductVersion', '0.5.0+45fb4ad'" in text                         # D-081: a de produto leva o commit


def _git(head: str, changed: str = "", code: int = 0) -> Callable[..., Any]:
    def run(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        if "rev-parse" in cmd:
            return subprocess.CompletedProcess(cmd, code, stdout=head, stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout=changed, stderr="")
    return run


def test_the_stamp_is_the_short_commit_dirty_with_changes_or_no_git(tmp_path):
    """D-081: o hash curto; `.dirty` com arquivo rastreado mudado sem commit; "sem-git" fora de um repositório ou sem git."""
    assert build_exe.git_stamp(tmp_path, run=_git("45fb4ad\n")) == "45fb4ad"
    assert build_exe.git_stamp(tmp_path, run=_git("45fb4ad\n", " M listener/__init__.py\n")) == "45fb4ad.dirty"
    assert build_exe.git_stamp(tmp_path, run=_git("", code=128)) == "sem-git"

    def no_git(*_: Any, **__: Any) -> Any:
        raise FileNotFoundError(2, "git")

    assert build_exe.git_stamp(tmp_path, run=no_git) == "sem-git"
    assert re.fullmatch(r"[0-9a-f]{7,40}(\.dirty)?|sem-git", build_exe.git_stamp(ROOT))     # o git de verdade, aqui


def test_the_build_stamps_the_commit_in_the_package_and_the_product_version(tmp_path, monkeypatch):
    """D-081: o carimbo chega ao `prepare`, entra no pacote `listener` pelo `--add-data` e vai à versão de produto."""
    dist = tmp_path / "dist" / "listener-meet"
    stamp_file = tmp_path / "stamp" / build_exe.STAMP
    seen: dict[str, Any] = {}

    def prepare(version: str, stamp: str) -> Any:
        seen["stamp"] = stamp
        return build_exe.Prepared(Path("l.py"), Path("i.ico"), Path("v.txt"), ["numpy"], [], stamp_file)

    def works(cmd: list[str]) -> int:
        seen["cmd"] = cmd
        _stage_core(tmp_path, "novo")
        return 0

    monkeypatch.setattr(build_exe, "prepare", prepare)
    assert build_exe.build("0.5.0", dist=dist, out=tmp_path, run=works, stamp="45fb4ad", build_ui=_fake_ui(tmp_path)) == 0
    assert seen["stamp"] == "45fb4ad" and f"--add-data={stamp_file}{os.pathsep}listener" in seen["cmd"]
    info = json.loads((tmp_path / "build-info.json").read_text(encoding="utf-8"))
    assert (info["version"], info["product_version"]) == ("0.5.0", "0.5.0+45fb4ad")


def test_the_zip_has_the_version_in_the_name_and_the_folder_at_the_root(tmp_path):
    """D-081 (`--zip`): o que se compartilha é a pasta inteira (o `.exe` sozinho não roda), com o nome dela na raiz."""
    dist = _folder(tmp_path / "dist" / "listener-meet", "novo")
    (dist / "_internal").mkdir()
    (dist / "_internal" / "python312.dll").write_bytes(b"MZ")
    _folder(tmp_path / "dist" / "listener-meet.old", "antigo")                 # a vizinha fica fora
    target = build_exe.make_zip(dist, tmp_path, "0.5.0")
    assert target == tmp_path / "listener-meet-0.5.0-win64.zip"
    with zipfile.ZipFile(target) as archive:
        names = sorted(n for n in archive.namelist() if not n.endswith("/"))
    assert names == [
        "listener-meet/_internal/python312.dll",
        "listener-meet/listener-meet-core.exe",
        "listener-meet/listener-meet.exe",
    ]


def test_the_zip_needs_a_commit_and_refuses_before_building(monkeypatch, capsys):
    """D-081: o zip compartilhado sempre corresponde a um commit; a recusa vem antes dos ~7 min do build."""
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(build_exe, "build", lambda *_, **__: pytest.fail("não devia construir"))
    for stamp in ("45fb4ad.dirty", "sem-git"):
        monkeypatch.setattr(build_exe, "git_stamp", lambda _root, stamp=stamp: stamp)
        assert build_exe.main(["--zip"]) == 2 and stamp in capsys.readouterr().err


def test_the_probe_errors_carry_no_user_path():
    """R-05: o JSON da sonda é para ser colado: a pasta do `.exe` vira `<app>` e a do usuário `~`, a mais específica antes
    (a do app pode estar dentro da do usuário), sem diferença de maiúsculas."""
    home = r"C:\Users\Fulano"
    app = home + r"\Apps\listener-meet"
    text = (r"ModuleNotFoundError: c:\users\fulano\apps\listener-meet\_internal\x.pyd; "
            r"C:\Users\Fulano\AppData\Local\y; C:\Outro\z")
    assert exe_probe.scrub(text, app, home) == r"ModuleNotFoundError: <app>\_internal\x.pyd; ~\AppData\Local\y; C:\Outro\z"
    assert exe_probe.scrub("sem caminho", "", "") == "sem caminho"


def test_the_verdict_requires_stack_utf8_and_no_tests_or_pyside6():
    """Aceite 5: pilha, pyannote e UTF-8 no filho precisam passar, sem `tests` nem `PySide6` no build."""
    base: dict[str, Any] = {
        "stack": {"torch": {"ok": True}, "faster_whisper": {"ok": True}},
        "pyannote": {"ok": True},
        "child_utf8_mode": {"value": "1"},
        "tests_in_build": False,
        "pyside6_in_build": False,
    }
    assert exe_probe.verdict(base) is True
    assert exe_probe.verdict({**base, "stack": {"torch": {"ok": False}}}) is False
    assert exe_probe.verdict({**base, "pyannote": {"ok": False}}) is False
    assert exe_probe.verdict({**base, "child_utf8_mode": {"value": "0"}}) is False
    assert exe_probe.verdict({**base, "tests_in_build": True}) is False
    assert exe_probe.verdict({**base, "pyside6_in_build": True}) is False


def test_msvc_env_prepends_sdk_paths_and_is_file_writable(tmp_path):
    sdk = tmp_path / "vc15"
    for rel in ("VC/bin", "SDK/bin", "VC/lib", "SDK/lib", "VC/include", "SDK/include/um", "SDK/include/shared", "SDK/include/ucrt"):
        (sdk / rel).mkdir(parents=True)
    env = build_tauri.msvc_env(base={"PATH": r"C:\Windows\System32", "LIB": r"C:\oldlib"}, sdk_dir=sdk)
    assert env["PATH"].startswith(f"{sdk / 'VC' / 'bin'}{os.pathsep}{sdk / 'SDK' / 'bin'}")
    assert env["LIB"].startswith(f"{sdk / 'VC' / 'lib'}{os.pathsep}{sdk / 'SDK' / 'lib'}")
    for sub in ("VC/include", "SDK/include/um", "SDK/include/shared", "SDK/include/ucrt"):
        assert str(sdk / sub) in env["INCLUDE"]

    target = tmp_path / "bin.exe"
    assert build_tauri.is_file_writable(target)
    target.write_bytes(b"MZ")
    assert build_tauri.is_file_writable(target)

    def locked_open(_self: Path, _mode: str) -> Any:
        raise PermissionError(13, "travado")

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(Path, "open", locked_open)
        assert not build_tauri.is_file_writable(target)


def test_build_runs_pyinstaller_and_tauri_in_parallel(tmp_path, monkeypatch):
    """Otimização do build: PyInstaller e Tauri v2 rodam concorrentemente (barreira de 2 threads)."""
    import threading

    barrier = threading.Barrier(2, timeout=3.0)
    dist = tmp_path / "dist" / "listener-meet"
    monkeypatch.setattr(build_exe, "prepare", lambda *_: _prepared([]))

    def pyi(_cmd: list[str]) -> int:
        barrier.wait()
        _stage_core(tmp_path, "novo")
        return 0

    def ui(_root: Path, _out: Path) -> tuple[Path, float]:
        barrier.wait()
        exe = tmp_path / "tauri-release" / "listener-meet-ui.exe"
        exe.parent.mkdir(parents=True, exist_ok=True)
        exe.write_text("tauri", encoding="utf-8")
        return exe, 0.2

    assert build_exe.build("0.26.0", dist=dist, out=tmp_path, run=pyi, build_ui=ui) == 0
    assert (dist / "listener-meet.exe").read_text(encoding="utf-8") == "tauri"
    assert (dist / "listener-meet-core.exe").read_text(encoding="utf-8") == "novo"


def test_metadata_cache_reuses_probe_and_clean_forces_refresh(tmp_path):
    cache = tmp_path / "metadata-cache.json"
    calls = 0

    def fake_probe() -> tuple[list[str], list[str]]:
        nonlocal calls
        calls += 1
        return ["numpy", "torch"], []

    dists1, failed1, hit1 = build_exe.loaded_distributions(cache, probe=fake_probe)
    assert (dists1, failed1, hit1, calls) == (["numpy", "torch"], [], False, 1)
    dists2, failed2, hit2 = build_exe.loaded_distributions(cache, probe=fake_probe)
    assert (dists2, failed2, hit2, calls) == (["numpy", "torch"], [], True, 1)
    dists3, failed3, hit3 = build_exe.loaded_distributions(cache, clean=True, probe=fake_probe)
    assert (dists3, failed3, hit3, calls) == (["numpy", "torch"], [], False, 2)


def test_build_tools_satisfied_checks_pinned_versions(tmp_path):
    from importlib import metadata

    req = tmp_path / "build.txt"
    pytest_ver = metadata.version("pytest")
    req.write_text(f"# comment\npytest=={pytest_ver}\n", encoding="utf-8")
    assert build_tauri.build_tools_satisfied(req) is True
    req.write_text("pytest==0.0.0\n", encoding="utf-8")
    assert build_tauri.build_tools_satisfied(req) is False
    req.write_text("pacote-inexistente-xyz==1.0.0\n", encoding="utf-8")
    assert build_tauri.build_tools_satisfied(req) is False
    assert build_tauri.build_tools_satisfied(tmp_path / "nao-existe.txt") is False


def test_make_zip_stores_already_compressed_extensions(tmp_path):
    dist = _folder(tmp_path / "dist" / "listener-meet", "novo")
    (dist / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"x" * 200)
    target = build_exe.make_zip(dist, tmp_path, "0.26.0")
    with zipfile.ZipFile(target) as zf:
        by_name = {info.filename: info.compress_type for info in zf.infolist()}
    assert by_name["listener-meet/logo.png"] == zipfile.ZIP_STORED
    assert by_name["listener-meet/listener-meet.exe"] == zipfile.ZIP_DEFLATED


def test_ui_deps_satisfied_and_version_matches_cpu_suffix(tmp_path):
    assert build_tauri._version_matches("2.8.0+cpu", "2.8.0") is True
    assert build_tauri._version_matches("2.8.0", "2.8.0") is True
    assert build_tauri._version_matches("2.8.1+cpu", "2.8.0") is False
    assert build_tauri._version_matches("2.8.0", "2.8.0+cpu") is False

    ui = tmp_path / "ui"
    ui.mkdir()
    lock = {
        "packages": {
            "": {"version": "0.33.1"},
            "node_modules/react": {"version": "19.1.0"},
            "node_modules/linux-only": {"version": "1.0.0", "optional": True},
        },
    }
    (ui / "package-lock.json").write_text(json.dumps(lock), encoding="utf-8")
    assert build_tauri.ui_deps_satisfied(ui) is False

    (ui / "node_modules" / ".bin").mkdir(parents=True)
    installed = {"packages": {"node_modules/react": {"version": "19.1.0"}}}
    (ui / "node_modules" / ".package-lock.json").write_text(json.dumps(installed), encoding="utf-8")
    assert build_tauri.ui_deps_satisfied(ui) is True

    lock["packages"]["node_modules/react"]["version"] = "19.2.0"
    (ui / "package-lock.json").write_text(json.dumps(lock), encoding="utf-8")
    assert build_tauri.ui_deps_satisfied(ui) is False


def test_build_refuses_early_when_tauri_prereqs_are_missing(tmp_path, monkeypatch, capsys):
    """Falta de ui/node_modules, npm ou cargo recusa antes de prepare/PyInstaller e devolve a pasta antiga."""
    dist = _folder(tmp_path / "dist" / "listener-meet", "antigo")
    monkeypatch.setattr(build_exe, "ROOT", tmp_path)
    monkeypatch.setattr(build_exe, "prepare", lambda *_: pytest.fail("não devia rodar prepare"))
    assert build_exe.build("0.33.1", dist=dist, out=tmp_path, run=lambda _: pytest.fail("não devia rodar PyInstaller")) == 2
    assert "ui/node_modules" in capsys.readouterr().err
    assert (dist / "listener-meet.exe").read_text(encoding="utf-8") == "antigo"
    assert (ROOT / "gerar-exe.bat").read_bytes().isascii()


def test_build_tauri_shell_passes_locked_to_cargo(tmp_path, monkeypatch):
    """`cargo build` usa `--locked` para não sujar `ui/src-tauri/Cargo.lock` durante o empacotamento."""
    (tmp_path / "ui" / "node_modules").mkdir(parents=True)
    tauri_bin = tmp_path / "ui" / "src-tauri" / "target" / "release" / build_tauri.TAURI_BIN
    seen: list[list[str]] = []

    def fake_run(cmd: list[str], **_kw: Any) -> Any:
        seen.append(list(cmd))
        if cmd[0] == "cargo":
            tauri_bin.parent.mkdir(parents=True, exist_ok=True)
            tauri_bin.write_bytes(b"MZ")
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(build_tauri, "find_npm", lambda: "npm")
    monkeypatch.setattr(build_tauri, "find_cargo", lambda: "cargo")
    monkeypatch.setattr(build_tauri.subprocess, "run", fake_run)
    exe, _secs = build_tauri.build_tauri_shell(tmp_path, tmp_path / "out")
    assert exe == tauri_bin
    assert seen == [["npm", "run", "build"], ["cargo", "build", "--release", "--locked", "--features", "custom-protocol"]]


def test_cargo_lock_keeps_app_version_aligned_without_mutating_crates():
    """Cargo.lock mantém `listener-meet-ui` na versão do app e não altera crates de terceiros (`dom_query`)."""
    from listener import __version__

    lock = (ROOT / "ui" / "src-tauri" / "Cargo.lock").read_text(encoding="utf-8")
    assert f'name = "listener-meet-ui"\nversion = "{__version__}"\n' in lock
    assert 'name = "dom_query"\nversion = "0.30.0"\n' in lock
    assert '"dom_query 0.30.0"' in lock
