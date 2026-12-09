"""Preflight, descoberta universal de MSVC, checagem de dependencias e limpeza de build (F6.16, CP14, CP15)."""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

PRUNE_DIRS = ("torch/include", "torch/share/cmake", "numpy/_core/include")
PRUNE_EXTS = frozenset({".lib", ".a", ".pdb", ".h", ".hpp", ".cuh"})
VS_YEARS = ("2022", "2019")
VS_EDITIONS = ("BuildTools", "Enterprise", "Professional", "Community")
EXIT_OK = 0
EXIT_STATE = 1
EXIT_MISSING_TOOL = 2
EXIT_SEM_GIT_NO_ZIP = 10


def _env_key(env: dict[str, str], target: str) -> str:
    for key in env:
        if key.upper() == target.upper():
            return key
    return target


def _prepend_paths(env: dict[str, str], key: str, dirs: Sequence[Path]) -> None:
    add = [str(d) for d in dirs if d.is_dir()]
    if not add:
        return
    actual = _env_key(env, key)
    current = [p for p in env.get(actual, "").split(os.pathsep) if p]
    env[actual] = os.pathsep.join([*add, *(p for p in current if p not in add)])


def _is_unix_shim_dir(directory: Path) -> bool:
    norm = directory.as_posix().lower()
    return "/usr/bin" in norm or "/msys" in norm or "/mingw" in norm or "/cygwin" in norm


def _find_tool_in_path(name: str, path_value: str) -> Path | None:
    if hit := shutil.which(name, path=path_value):
        return Path(hit)
    for entry in path_value.split(os.pathsep):
        if entry and (cand := Path(entry) / name).is_file():
            return cand
    return None


def _has_valid_msvc_in_path(env: Mapping[str, str]) -> bool:
    tmp = dict(env)
    path_val = tmp.get(_env_key(tmp, "PATH"), "")
    cl = _find_tool_in_path("cl.exe", path_val)
    link = _find_tool_in_path("link.exe", path_val)
    if cl is None or link is None:
        return False
    if _is_unix_shim_dir(cl.parent) or _is_unix_shim_dir(link.parent):
        return False
    inc = tmp.get(_env_key(tmp, "INCLUDE"), "").strip()
    lib = tmp.get(_env_key(tmp, "LIB"), "").strip()
    return bool(inc and lib)


def _semver_key(name: str) -> tuple[int, ...] | None:
    if not re.fullmatch(r"\d+(?:\.\d+)*", name):
        return None
    return tuple(int(part) for part in name.split("."))


def _highest_dir(parent: Path, predicate: Callable[[Path], bool]) -> Path | None:
    if not parent.is_dir():
        return None
    ranked = [(ver, child) for child in parent.iterdir()
              if child.is_dir() and (ver := _semver_key(child.name)) is not None and predicate(child)]
    return max(ranked, key=lambda item: item[0])[1] if ranked else None


def _program_subpaths(suffix: str) -> tuple[Path, ...]:
    candidates = [os.environ.get("PROGRAMFILES(X86)"), os.environ.get("PROGRAMFILES"),
                  r"C:\Program Files (x86)", r"C:\Program Files"]
    seen: list[Path] = []
    for raw in candidates:
        if not raw:
            continue
        p = Path(raw) / suffix
        if p not in seen:
            seen.append(p)
    return tuple(seen)


def _vs_installs(vswhere: Path | None, vs_roots: Sequence[Path], run: Callable[..., subprocess.CompletedProcess[str]]) -> list[Path]:
    found: list[Path] = []
    pf86 = os.environ.get("PROGRAMFILES(X86)") or r"C:\Program Files (x86)"
    exe = vswhere or (Path(pf86) / "Microsoft Visual Studio" / "Installer" / "vswhere.exe")
    if exe.is_file():
        for req in ("Microsoft.VisualStudio.Component.VC.Tools.x86.x64", None):
            cmd = [str(exe), "-latest", "-products", "*", *(["-requires", req] if req else []), "-property", "installationPath"]
            try:
                res = run(cmd, capture_output=True, text=True, check=False)
            except OSError:
                break
            path = (res.stdout or "").strip()
            if res.returncode == 0 and path and Path(path) not in found:
                found.append(Path(path))
    for root in vs_roots:
        for year in VS_YEARS:
            for ed in VS_EDITIONS:
                cand = root / year / ed
                if cand.is_dir() and cand not in found:
                    found.append(cand)
    return found


def _pick_vc_tools(vs_dir: Path) -> tuple[Path, Path, Path] | None:
    def _valid(ver_dir: Path) -> bool:
        bin_dir = ver_dir / "bin" / "Hostx64" / "x64"
        return (bin_dir / "cl.exe").is_file() and (bin_dir / "link.exe").is_file() and (ver_dir / "lib" / "x64").is_dir()

    chosen = _highest_dir(vs_dir / "VC" / "Tools" / "MSVC", _valid)
    if chosen is None:
        return None
    return chosen / "bin" / "Hostx64" / "x64", chosen / "lib" / "x64", chosen / "include"


def _pick_win_sdk(kits_roots: Sequence[Path]) -> tuple[list[Path], list[Path], list[Path]] | None:
    for kit in kits_roots:
        def _valid(ver_dir: Path, root: Path = kit) -> bool:
            ver = ver_dir.name
            return (root / "Lib" / ver / "um" / "x64").is_dir() and (root / "Lib" / ver / "ucrt" / "x64").is_dir()

        inc_base = kit / "Include"
        chosen = _highest_dir(inc_base, _valid)
        if chosen is None:
            continue
        ver = chosen.name
        bins = [kit / "bin" / ver / "x64", kit / "bin" / "x64"]
        libs = [kit / "Lib" / ver / "um" / "x64", kit / "Lib" / ver / "ucrt" / "x64"]
        incs = [kit / "Include" / ver / sub for sub in ("um", "shared", "ucrt") if (kit / "Include" / ver / sub).is_dir()]
        return bins, libs, incs
    return None


def discover_msvc_sdk(vs_roots: Sequence[Path] | None = None) -> Path | None:
    """Fallback legado: procura `ScopeCppSDK\\vc15` dentro das instalacoes do Visual Studio no Windows."""
    bases = _program_subpaths("Microsoft Visual Studio") if vs_roots is None else vs_roots
    for base in bases:
        if not base.is_dir():
            continue
        for cand in sorted(base.glob("*/*/SDK/ScopeCppSDK/vc15")):
            if (cand / "VC" / "bin" / "link.exe").is_file() and (cand / "SDK" / "bin" / "rc.exe").is_file():
                return cand
    return None


def _apply_scope_sdk(env: dict[str, str], sdk: Path) -> dict[str, str]:
    _prepend_paths(env, "PATH", [sdk / "VC" / "bin", sdk / "SDK" / "bin"])
    _prepend_paths(env, "LIB", [sdk / "VC" / "lib", sdk / "SDK" / "lib"])
    _prepend_paths(env, "INCLUDE", [sdk / "VC" / "include", sdk / "SDK" / "include" / "um",
                                     sdk / "SDK" / "include" / "shared", sdk / "SDK" / "include" / "ucrt"])
    return env


def discover_msvc_env(
    base: Mapping[str, str] | None = None,
    sdk_dir: Path | None = None,
    *,
    vswhere: Path | None = None,
    vs_roots: Sequence[Path] | None = None,
    kits_roots: Sequence[Path] | None = None,
    run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> tuple[dict[str, str], bool]:
    """Resolve `PATH`/`LIB`/`INCLUDE` para MSVC + Windows SDK em ordem deterministica; devolve `(env, encontrado)`."""
    env = dict(os.environ if base is None else base)
    _prepend_paths(env, "PATH", [Path.home() / ".cargo" / "bin"])
    if sdk_dir is not None:
        return _apply_scope_sdk(env, sdk_dir), True
    if _has_valid_msvc_in_path(env):
        return env, True
    roots = _program_subpaths("Microsoft Visual Studio") if vs_roots is None else vs_roots
    kits = _program_subpaths(r"Windows Kits\10" if os.name == "nt" else "Windows Kits/10") if kits_roots is None else kits_roots
    if sdk := _pick_win_sdk(kits):
        for vs_dir in _vs_installs(vswhere, roots, run):
            if vc := _pick_vc_tools(vs_dir):
                vc_bin, vc_lib, vc_inc = vc
                sdk_bins, sdk_libs, sdk_incs = sdk
                _prepend_paths(env, "PATH", [vc_bin, *sdk_bins])
                _prepend_paths(env, "LIB", [vc_lib, *sdk_libs])
                _prepend_paths(env, "INCLUDE", [vc_inc, *sdk_incs])
                return env, True
    if legacy := discover_msvc_sdk(roots):
        return _apply_scope_sdk(env, legacy), True
    return env, False


def msvc_env(base: Mapping[str, str] | None = None, sdk_dir: Path | None = None) -> dict[str, str]:
    """Compatibilidade com callers de build_tauri: retorna apenas o dict de ambiente."""
    return discover_msvc_env(base, sdk_dir)[0]


def prune_internal(internal_dir: Path) -> tuple[int, int]:
    """Remove headers, libs estaticas, PDBs e CMake nao usados em runtime dentro de `_internal/`."""
    if not internal_dir.is_dir():
        return 0, 0
    files, freed = 0, 0
    for rel in PRUNE_DIRS:
        target = internal_dir / rel
        if not target.is_dir():
            continue
        for item in target.rglob("*"):
            if item.is_file():
                files += 1
                freed += item.stat().st_size
        shutil.rmtree(target)
    for item in internal_dir.rglob("*"):
        if item.is_file() and item.suffix.lower() in PRUNE_EXTS:
            freed += item.stat().st_size
            item.unlink()
            files += 1
    return files, freed


def git_stamp(root: Path, run: Callable[..., Any] = subprocess.run) -> str:
    """Commit curto do repositorio, `.dirty` com alteracao local ou `sem-git`."""
    try:
        head = run(["git", "-C", str(root), "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=False)
        commit = (head.stdout or "").strip()
        if head.returncode != 0 or not commit:
            return "sem-git"
        changed = run(["git", "-C", str(root), "status", "--porcelain", "--untracked-files=no"],
                      capture_output=True, text=True, check=False)
    except OSError:
        return "sem-git"
    return f"{commit}.dirty" if (changed.stdout or "").strip() else commit


def _default_running_check(dist: Path) -> str | None:
    if dist.with_name(dist.name + ".old").exists() and dist.exists():
        return "build_env: sobrou listener-meet.old ao lado de listener-meet; remova a que nao vale antes do build."
    for exe_name in ("listener-meet.exe", "listener-meet-core.exe"):
        exe = dist / exe_name
        if not exe.exists():
            continue
        try:
            with exe.open("r+b"):
                pass
        except OSError:
            return "build_env: feche o listener-meet (ou encerre workers abertos no Gerenciador de Tarefas) antes do build."
    return None


def _missing_tool_messages(
    py_version: Sequence[int] | None,
    npm_finder: Callable[[], str],
    cargo_finder: Callable[[], str],
    msvc_probe: Callable[[], tuple[dict[str, str], bool]],
) -> list[str]:
    missing: list[str] = []
    ver = sys.version_info if py_version is None else py_version
    if tuple(ver[:2]) < (3, 12):
        missing.append("Python 3.12+ ausente -> winget install Python.Python.3.12 (python.org/downloads)")
    for finder, hint in (
        (npm_finder, "Node.js / npm ausente -> winget install OpenJS.NodeJS.LTS (nodejs.org)"),
        (cargo_finder, "Rust / cargo ausente -> winget install Rustlang.Rustup (rustup.rs)"),
    ):
        try:
            finder()
        except (FileNotFoundError, OSError):
            missing.append(hint)
    if not msvc_probe()[1]:
        missing.append("MSVC Build Tools / Windows SDK ausente -> winget install Microsoft.VisualStudio.2022.BuildTools")
    return missing


def _default_find_npm() -> str:
    for name in ("npm.cmd", "npm") if os.name == "nt" else ("npm",):
        if found := shutil.which(name):
            return found
    raise FileNotFoundError("npm ausente")


def _default_find_cargo() -> str:
    if found := shutil.which("cargo"):
        return found
    ext = ".exe" if os.name == "nt" else ""
    cand = Path.home() / ".cargo" / "bin" / f"cargo{ext}"
    if cand.is_file():
        return str(cand)
    raise FileNotFoundError("cargo ausente")


def preflight(
    root: Path,
    *,
    no_zip: bool = False,
    dist: Path | None = None,
    py_version: Sequence[int] | None = None,
    npm_finder: Callable[[], str] | None = None,
    cargo_finder: Callable[[], str] | None = None,
    msvc_probe: Callable[[], tuple[dict[str, str], bool]] | None = None,
    stamp_fn: Callable[[Path], str] | None = None,
    running_fn: Callable[[Path], str | None] | None = None,
) -> tuple[int, list[str], bool]:
    """Valida pre-requisitos, estado do git e app em execucao antes de baixar dependencias."""
    missing = _missing_tool_messages(
        py_version,
        npm_finder or _default_find_npm,
        cargo_finder or _default_find_cargo,
        msvc_probe or discover_msvc_env,
    )
    if missing:
        return EXIT_MISSING_TOOL, [f"build_env: pre-requisito ausente - {m}" for m in missing], no_zip
    target_dist = dist or (root / "build" / "exe" / "dist" / "listener-meet")
    if busy_msg := (running_fn or _default_running_check)(target_dist):
        return EXIT_STATE, [busy_msg], no_zip
    stamp = (stamp_fn or git_stamp)(root)
    if stamp.endswith(".dirty") and not no_zip:
        return EXIT_STATE, ["build_env: mudancas locais sem commit; commite ou rode `gerar-exe.bat --no-zip`."], no_zip
    if stamp == "sem-git" and not no_zip:
        return (EXIT_SEM_GIT_NO_ZIP,
                ["build_env: repositorio sem historico git (ZIP do GitHub); seguindo com --no-zip apenas com o .exe local."],
                True)
    return EXIT_OK, [], no_zip


def _read_version(root: Path) -> str:
    init = root / "listener" / "__init__.py"
    if init.is_file():
        match = re.search(r'__version__\s*=\s*["\']([^"\']+)["\']', init.read_text(encoding="utf-8"))
        if match:
            return match.group(1)
    return "0.0.0"


def check_deps(
    root: Path,
    *,
    which: Callable[[str], str | None] = shutil.which,
    py_ok: bool | None = None,
    ui_ok: bool | None = None,
) -> dict[str, str]:
    """Retorna flags ASCII para o `gerar-exe.bat` pular pip/npm quando os locks ja estao satisfeitos."""
    if py_ok is None:
        from scripts.build_tauri import build_tools_satisfied

        py_ok = (build_tools_satisfied(root / "requirements" / "windows.txt", check_pkg="listener-meet")
                 and build_tools_satisfied(root / "requirements" / "build-windows.txt"))
    if ui_ok is None:
        from scripts.build_tauri import ui_deps_satisfied

        ui_ok = ui_deps_satisfied(root / "ui")
    return {
        "NEED_PY": "0" if py_ok else "1",
        "NEED_UI": "0" if ui_ok else "1",
        "HAS_UV": "1" if which("uv") else "0",
        "VERSION": _read_version(root),
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="build_env")
    parser.add_argument("--preflight", action="store_true")
    parser.add_argument("--no-zip", action="store_true")
    parser.add_argument("--check-deps", action="store_true")
    args = parser.parse_args(argv)
    if args.preflight:
        code, messages, _effective_no_zip = preflight(ROOT, no_zip=args.no_zip)
        stream = sys.stdout if code in (EXIT_OK, EXIT_SEM_GIT_NO_ZIP) else sys.stderr
        for msg in messages:
            print(msg, file=stream)
        return code
    if args.check_deps:
        for key, value in check_deps(ROOT).items():
            print(f"{key}={value}")
        return EXIT_OK
    parser.print_help()
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
