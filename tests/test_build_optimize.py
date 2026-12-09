"""F6.16: testes de preflight, MSVC universal, bootstrap, caches incrementais, prune_internal e zip atomico."""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

ROOT = Path(__file__).resolve().parent.parent


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


build_env = _load("build_env")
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
    assert env["PATH"].startswith(str(vc))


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
