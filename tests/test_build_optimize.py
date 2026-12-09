"""F6.16: testes de preflight, MSVC universal, bootstrap, caches incrementais, prune_internal e zip atomico."""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import types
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


build_env = _load("build_env")
build_exe = _load("build_exe")
build_tauri = _load("build_tauri")


def _make_fake_vs(tmp_path: Path, *, with_git_shim: bool = False) -> tuple[Path, Path, Path]:
    vs_dir = tmp_path / "VS" / "2022" / "BuildTools"
    for ver in ("14.39.33519", "14.40.33807"):
        vc_bin = vs_dir / "VC" / "Tools" / "MSVC" / ver / "bin" / "Hostx64" / "x64"
        vc_bin.mkdir(parents=True)
        (vc_bin / "cl.exe").write_bytes(b"MZ")
        (vc_bin / "link.exe").write_bytes(b"MZ")
        (vs_dir / "VC" / "Tools" / "MSVC" / ver / "lib" / "x64").mkdir(parents=True)
        (vs_dir / "VC" / "Tools" / "MSVC" / ver / "include").mkdir(parents=True)

    kits = tmp_path / "Kits" / "10"
    for ver in ("10.0.19041.0", "10.0.22621.0"):
        (kits / "bin" / ver / "x64").mkdir(parents=True)
        (kits / "Lib" / ver / "um" / "x64").mkdir(parents=True)
        (kits / "Lib" / ver / "ucrt" / "x64").mkdir(parents=True)
        for sub in ("um", "shared", "ucrt"):
            (kits / "Include" / ver / sub).mkdir(parents=True)

    if with_git_shim:
        git_bin = tmp_path / "Git" / "usr" / "bin"
        git_bin.mkdir(parents=True)
        (git_bin / "link.exe").write_bytes(b"shim")
    return vs_dir, kits, vs_dir.parent.parent


def test_discover_msvc_accepts_already_configured_path(tmp_path: Path):
    vc = tmp_path / "msvc_ready" / "bin"
    vc.mkdir(parents=True)
    (vc / "cl.exe").write_bytes(b"MZ")
    (vc / "link.exe").write_bytes(b"MZ")
    env, ok = build_env.discover_msvc_env(
        base={"PATH": str(vc), "INCLUDE": r"C:\inc", "LIB": r"C:\lib"},
        vs_roots=[],
        kits_roots=[],
    )
    assert ok is True
    assert str(vc) in env["PATH"].split(os.pathsep)
    assert build_env._find_tool_in_path("cl.exe", env["PATH"]) == vc / "cl.exe"
    assert build_env._find_tool_in_path("link.exe", env["PATH"]) == vc / "link.exe"


def test_discover_msvc_rejects_git_bash_shim_and_finds_vs2022_via_vswhere(tmp_path: Path):
    vs_dir, kits, vs_root = _make_fake_vs(tmp_path, with_git_shim=True)
    git_bin = tmp_path / "Git" / "usr" / "bin"
    vswhere = tmp_path / "Installer" / "vswhere.exe"
    vswhere.parent.mkdir(parents=True)
    vswhere.write_bytes(b"MZ")

    def fake_vswhere(cmd: list[str], **_kw: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(cmd, 0, stdout=f"{vs_dir}\n", stderr="")

    # Sem VS nem SDK: shim do Git sozinho nao passa
    _env_bad, ok_bad = build_env.discover_msvc_env(
        base={"PATH": str(git_bin), "INCLUDE": r"C:\inc", "LIB": r"C:\lib"},
        vs_roots=[],
        kits_roots=[],
    )
    assert ok_bad is False

    # Com VS via vswhere + Kits: escolhe maiores versoes e antepoe antes do Git/usr/bin
    env, ok = build_env.discover_msvc_env(
        base={"PATH": str(git_bin)},
        vswhere=vswhere,
        vs_roots=[vs_root.parent],
        kits_roots=[kits],
        run=fake_vswhere,
    )
    assert ok is True
    expected_vc_bin = str(vs_dir / "VC" / "Tools" / "MSVC" / "14.40.33807" / "bin" / "Hostx64" / "x64")
    assert env["PATH"].split(os.pathsep)[0] == expected_vc_bin
    assert "10.0.22621.0" in env["LIB"] and "10.0.22621.0" in env["INCLUDE"]
    assert "14.40.33807" in env["LIB"] and "14.40.33807" in env["INCLUDE"]


def test_discover_msvc_falls_back_to_scopecpp_sdk(tmp_path: Path):
    vc15 = tmp_path / "VS" / "2022" / "Community" / "SDK" / "ScopeCppSDK" / "vc15"
    for rel in ("VC/bin", "SDK/bin", "VC/lib", "SDK/lib", "VC/include", "SDK/include/um", "SDK/include/shared", "SDK/include/ucrt"):
        (vc15 / rel).mkdir(parents=True)
    (vc15 / "VC" / "bin" / "link.exe").write_bytes(b"MZ")
    (vc15 / "SDK" / "bin" / "rc.exe").write_bytes(b"MZ")
    env, ok = build_env.discover_msvc_env(base={"PATH": ""}, vs_roots=[tmp_path / "VS"], kits_roots=[])
    assert ok is True
    assert env["PATH"].startswith(str(vc15 / "VC" / "bin"))
    assert build_env.discover_msvc_env(base={"PATH": ""}, vs_roots=[], kits_roots=[])[1] is False


def test_preflight_reports_missing_tools_dirty_sem_git_and_running_without_user_paths(tmp_path: Path):
    def missing() -> str:
        raise FileNotFoundError("ausente")

    code, msgs, _nz = build_env.preflight(
        tmp_path,
        py_version=(3, 11, 9),
        npm_finder=missing,
        cargo_finder=missing,
        msvc_probe=lambda: ({}, False),
    )
    assert code == build_env.EXIT_MISSING_TOOL
    assert len(msgs) == 4
    joined = "\n".join(msgs)
    assert joined.isascii() and str(tmp_path) not in joined and str(Path.home()) not in joined
    for tool in ("Python 3.12", "npm", "cargo", "MSVC"):
        assert tool in joined

    ok_kw: dict[str, Any] = {
        "py_version": (3, 12, 8),
        "npm_finder": lambda: "npm",
        "cargo_finder": lambda: "cargo",
        "msvc_probe": lambda: ({"PATH": "ok"}, True),
        "running_fn": lambda _d: None,
    }
    assert build_env.preflight(tmp_path, stamp_fn=lambda _r: "abc1234", **ok_kw) == (0, [], False)

    code_dirty, dirty_msgs, _ = build_env.preflight(tmp_path, stamp_fn=lambda _r: "abc1234.dirty", **ok_kw)
    assert code_dirty == build_env.EXIT_STATE and "--no-zip" in dirty_msgs[0] and dirty_msgs[0].isascii()
    assert build_env.preflight(tmp_path, no_zip=True, stamp_fn=lambda _r: "abc1234.dirty", **ok_kw) == (0, [], True)

    code_ng, ng_msgs, eff_nz = build_env.preflight(tmp_path, stamp_fn=lambda _r: "sem-git", **ok_kw)
    assert code_ng == build_env.EXIT_SEM_GIT_NO_ZIP and eff_nz is True
    assert "sem historico git" in ng_msgs[0] and ng_msgs[0].isascii()
    assert build_env.preflight(tmp_path, no_zip=True, stamp_fn=lambda _r: "sem-git", **ok_kw) == (0, [], True)

    busy = {**ok_kw, "running_fn": lambda _d: "build_env: feche o listener-meet"}
    code_busy, busy_msgs, _ = build_env.preflight(tmp_path, stamp_fn=lambda _r: "abc1234", **busy)
    assert code_busy == build_env.EXIT_STATE and "listener-meet" in busy_msgs[0]


def test_check_deps_and_cli_modes(tmp_path: Path, monkeypatch: Any, capsys: Any):
    (tmp_path / "listener").mkdir()
    (tmp_path / "listener" / "__init__.py").write_text('__version__ = "0.35.0"\n', encoding="utf-8")
    deps = build_env.check_deps(tmp_path, which=lambda name: "/bin/uv" if name == "uv" else None, py_ok=True, ui_ok=False)
    assert deps == {"NEED_PY": "0", "NEED_UI": "1", "HAS_UV": "1", "VERSION": "0.35.0"}

    monkeypatch.setattr(build_env, "ROOT", tmp_path)
    monkeypatch.setattr(build_env, "preflight", lambda *_a, **_kw: (10, ["aviso sem-git"], True))
    assert build_env.main(["--preflight"]) == 10
    assert "aviso sem-git" in capsys.readouterr().out

    monkeypatch.setattr(build_env, "check_deps", lambda _r: {"NEED_PY": "1", "NEED_UI": "0", "HAS_UV": "0", "VERSION": "0.35.0"})
    assert build_env.main(["--check-deps"]) == 0
    out = capsys.readouterr().out
    assert "NEED_PY=1" in out and "NEED_UI=0" in out and "VERSION=0.35.0" in out


def test_prune_internal_removes_cpp_artifacts_and_preserves_runtime_files(tmp_path: Path):
    internal = tmp_path / "_internal"
    for rel, content in (
        ("torch/include/torch.h", b"header"),
        ("torch/share/cmake/TorchConfig.cmake", b"cmake"),
        ("numpy/_core/include/arrayobject.h", b"hdr"),
        ("torch/lib/c10.lib", b"lib"),
        ("pkg/foo.a", b"archive"),
        ("pkg/debug.pdb", b"pdb"),
        ("pkg/extra.hpp", b"hpp"),
        ("pkg/kernel.cuh", b"cuh"),
        ("torch/lib/torch_cpu.dll", b"DLLDATA"),
        ("faster_whisper/assets/silero.onnx", b"ONNX"),
        ("numpy/core/_multiarray_umath.pyd", b"PYD"),
        ("listener/app.py", b"print(1)"),
    ):
        p = internal / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(content)

    removed, freed = build_env.prune_internal(internal)
    assert removed == 8 and freed == len(b"header" + b"cmake" + b"hdr" + b"lib" + b"archive" + b"pdb" + b"hpp" + b"cuh")
    assert not (internal / "torch" / "include").exists()
    assert not (internal / "torch" / "share" / "cmake").exists()
    assert not (internal / "numpy" / "_core" / "include").exists()
    assert (internal / "torch" / "lib" / "torch_cpu.dll").is_file()
    assert (internal / "faster_whisper" / "assets" / "silero.onnx").is_file()
    assert (internal / "numpy" / "core" / "_multiarray_umath.pyd").is_file()
    assert (internal / "listener" / "app.py").is_file()
    assert build_env.prune_internal(tmp_path / "missing") == (0, 0)
    assert sys.version_info >= (3, 12)


def test_metadata_fingerprint_ignores_listener_py_edits_and_tracks_locks(tmp_path: Path):
    (tmp_path / "pyproject.toml").write_text('[project]\nversion = "0.35.0"\n', encoding="utf-8")
    (tmp_path / "requirements").mkdir()
    (tmp_path / "requirements" / "windows.txt").write_text("torch==2.8.0\n", encoding="utf-8")
    (tmp_path / "requirements" / "build-windows.txt").write_text("pyinstaller==6.22.3\n", encoding="utf-8")
    (tmp_path / "listener").mkdir()
    (tmp_path / "listener" / "a.py").write_text("x = 1\n", encoding="utf-8")

    fp1 = build_tauri.metadata_fingerprint(tmp_path, ("torch",), ("torchcodec",), ("av",))
    (tmp_path / "listener" / "b.py").write_text("y = 2\n", encoding="utf-8")
    (tmp_path / "listener" / "a.py").write_text("x = 999\n", encoding="utf-8")
    assert build_tauri.metadata_fingerprint(tmp_path, ("torch",), ("torchcodec",), ("av",)) == fp1

    (tmp_path / "requirements" / "build-windows.txt").write_text("pyinstaller==6.23.0\n", encoding="utf-8")
    fp2 = build_tauri.metadata_fingerprint(tmp_path, ("torch",), ("torchcodec",), ("av",))
    assert fp2 != fp1
    assert build_tauri.metadata_fingerprint(tmp_path, ("torch",), ("torchcodec", "x"), ("av",)) != fp2


def _seed_ui_tree(tmp_path: Path) -> Path:
    ui = tmp_path / "ui"
    (ui / "node_modules").mkdir(parents=True)
    (ui / "src").mkdir(parents=True)
    (ui / "public").mkdir(parents=True)
    (ui / "index.html").write_text("<html>1</html>", encoding="utf-8")
    (ui / "overlay.html").write_text("<html>o</html>", encoding="utf-8")
    (ui / "package-lock.json").write_text("{}", encoding="utf-8")
    (ui / "src" / "main.tsx").write_text("export {}\n", encoding="utf-8")
    return ui


def test_build_tauri_shell_skips_vite_when_ui_cache_matches(tmp_path: Path, monkeypatch: Any):
    ui = _seed_ui_tree(tmp_path)
    tauri_bin = ui / "src-tauri" / "target" / "release" / build_tauri.TAURI_BIN
    seen: list[list[str]] = []

    def fake_run(cmd: list[str], stdout: Any = None, **_kw: Any) -> subprocess.CompletedProcess[str]:
        seen.append(list(cmd))
        if cmd[0] == "npm":
            (ui / "dist").mkdir(parents=True, exist_ok=True)
            (ui / "dist" / "index.html").write_text("built", encoding="utf-8")
            (ui / "dist" / "overlay.html").write_text("built", encoding="utf-8")
        elif cmd[0] == "cargo":
            tauri_bin.parent.mkdir(parents=True, exist_ok=True)
            tauri_bin.write_bytes(b"MZ")
        if stdout is not None:
            stdout.write(f"ok {' '.join(cmd)}\n")
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(build_tauri, "find_npm", lambda: "npm")
    monkeypatch.setattr(build_tauri, "find_cargo", lambda: "cargo")
    monkeypatch.setattr(build_tauri.subprocess, "run", fake_run)
    out = tmp_path / "out"
    log_file = out / "logs" / "tauri.log"

    build_tauri.build_tauri_shell(tmp_path, out, log_path=log_file)
    assert [c[0] for c in seen] == ["npm", "cargo"]
    assert "ok npm run build" in log_file.read_text(encoding="utf-8")

    seen.clear()
    build_tauri.build_tauri_shell(tmp_path, out, log_path=log_file)
    assert [c[0] for c in seen] == ["cargo"]

    seen.clear()
    (ui / "src" / "main.tsx").write_text("export const v = 2\n", encoding="utf-8")
    build_tauri.build_tauri_shell(tmp_path, out, log_path=log_file)
    assert [c[0] for c in seen] == ["npm", "cargo"]

    seen.clear()
    (ui / "dist" / "overlay.html").unlink()
    build_tauri.build_tauri_shell(tmp_path, out, log_path=log_file)
    assert [c[0] for c in seen] == ["npm", "cargo"]


def test_build_tauri_shell_prints_log_tail_on_error(tmp_path: Path, monkeypatch: Any, capsys: Any):
    _seed_ui_tree(tmp_path)
    monkeypatch.setattr(build_tauri, "find_npm", lambda: "npm")
    monkeypatch.setattr(build_tauri, "find_cargo", lambda: "cargo")

    def failing_run(cmd: list[str], stdout: Any = None, **_kw: Any) -> subprocess.CompletedProcess[str]:
        if stdout is not None:
            stdout.write("linha 1\nerro critico tauri\n")
        return subprocess.CompletedProcess(cmd, 1)

    monkeypatch.setattr(build_tauri.subprocess, "run", failing_run)
    log_file = tmp_path / "out" / "logs" / "tauri.log"
    with pytest.raises(subprocess.CalledProcessError):
        build_tauri.build_tauri_shell(tmp_path, tmp_path / "out", clean=True, log_path=log_file)
    assert "erro critico tauri" in capsys.readouterr().err


def test_make_fast_zip_is_atomic_on_success_and_failure(tmp_path: Path, monkeypatch: Any):
    dist = tmp_path / "dist" / "listener-meet"
    dist.mkdir(parents=True)
    (dist / "listener-meet.exe").write_bytes(b"MZ")
    target = build_tauri.make_fast_zip(dist, tmp_path / "out", "listener-meet", "0.36.0")
    assert target.is_file() and not target.with_suffix(".zip.tmp").exists()

    class BrokenZip:
        def __init__(self, *_a: Any, **_kw: Any) -> None:
            raise OSError("disco cheio")

    monkeypatch.setattr(build_tauri.zipfile, "ZipFile", BrokenZip)
    out2 = tmp_path / "out2"
    with pytest.raises(OSError, match="disco cheio"):
        build_tauri.make_fast_zip(dist, out2, "listener-meet", "0.36.0")
    assert not (out2 / "listener-meet-0.36.0-win64.zip").exists()
    assert not (out2 / "listener-meet-0.36.0-win64.zip.tmp").exists()


def test_hook_pyannote_excludes_sample_and_subprocess_env_hides_torchcodec(monkeypatch: Any):
    fake_pkg = types.ModuleType("PyInstaller")
    fake_utils = types.ModuleType("PyInstaller.utils")
    fake_hooks = types.ModuleType("PyInstaller.utils.hooks")

    def fake_collect(pkg: str, filter: Any = None) -> list[str]:
        mods = [f"{pkg}.pipelines", f"{pkg}.sample", f"{pkg}.sample.extra", f"{pkg}.core.plda"]
        return [m for m in mods if filter is None or filter(m)]

    fake_hooks.collect_submodules = fake_collect  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "PyInstaller", fake_pkg)
    monkeypatch.setitem(sys.modules, "PyInstaller.utils", fake_utils)
    monkeypatch.setitem(sys.modules, "PyInstaller.utils.hooks", fake_hooks)

    hook_path = ROOT / "scripts" / "pyinstaller_hooks" / "hook-pyannote.audio.py"
    spec = importlib.util.spec_from_file_location("hook_pyannote_test", hook_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.hiddenimports == ["pyannote.audio.pipelines", "pyannote.audio.core.plda"]

    monkeypatch.setenv("PYTHONWARNINGS", "default")
    env = build_exe.subprocess_env()
    assert env["PYTHONWARNINGS"] == (
        "default,ignore:torchcodec is not installed correctly:UserWarning,ignore::UserWarning:pyannote.audio.core.io"
    )
    res = subprocess.run(
        [sys.executable, "-c", "import warnings; warnings.warn('torchcodec is not installed correctly\\n\\nlibtorchcodec', UserWarning)"],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert res.stderr == ""


def test_build_prunes_internal_and_run_pyinstaller_dumps_log_tail(tmp_path: Path, monkeypatch: Any, capsys: Any):
    stage_core = tmp_path / "work" / "pyinstaller-dist" / build_exe.CORE_NAME
    monkeypatch.setattr(build_exe, "prepare", lambda *_a: build_exe.Prepared(Path("l.py"), Path("i.ico"), Path("v.txt"), ["numpy"], []))

    def fake_pyi(_cmd: list[str]) -> int:
        (stage_core / "_internal" / "torch" / "include").mkdir(parents=True)
        (stage_core / "_internal" / "torch" / "include" / "a.h").write_bytes(b"1234")
        (stage_core / build_exe.CORE_EXE).write_text("core", encoding="utf-8")
        return 0

    def fake_ui(_root: Path, _out: Path) -> tuple[Path, float]:
        exe = tmp_path / "ui.exe"
        exe.write_text("tauri", encoding="utf-8")
        return exe, 0.5

    dist = tmp_path / "dist" / "listener-meet"
    assert build_exe.build("0.36.0", dist=dist, out=tmp_path, run=fake_pyi, build_ui=fake_ui) == 0
    assert not (dist / "_internal" / "torch" / "include").exists()
    assert json.loads((tmp_path / "build-info.json").read_text(encoding="utf-8"))["pruned_files"] == 1

    pyi_log = tmp_path / "logs" / "pyinstaller.log"
    monkeypatch.setattr(
        build_exe.subprocess,
        "run",
        lambda cmd, stdout=None, **_kw: (stdout.write("warn\nfalha pyi\n"), subprocess.CompletedProcess(cmd, 1))[1],
    )
    assert build_exe.run_pyinstaller(["pyinstaller"], log_path=pyi_log) == 1
    assert "falha pyi" in pyi_log.read_text(encoding="utf-8")
    assert "falha pyi" in capsys.readouterr().err


def test_gerar_exe_bat_ascii_and_bootstrap_contract():
    raw = (ROOT / "gerar-exe.bat").read_bytes()
    assert raw.isascii() and b"\r\n" in raw
    text = raw.decode("ascii")
    for snippet in (
        "scripts\\build_env.py",
        "--preflight",
        "--check-deps",
        '"!CODE!"=="10"',
        "--no-zip",
        "uv pip install",
        "--prefer-binary",
        "npm ci --no-audit --no-fund --prefer-offline",
        "build\\exe\\logs\\",
    ):
        assert snippet in text


