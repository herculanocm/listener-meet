"""Helper de build da casca Tauri v2 + frontend React no Windows (Lote W3, F6 / D-126)."""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile
from collections.abc import Mapping, Sequence
from importlib import metadata
from pathlib import Path
from typing import Any

TAURI_BIN = "listener-meet-ui.exe"
STORED_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".zip", ".whl", ".flac", ".mp3", ".mp4", ".woff2"})
ZIP_LEVEL = 3


def _env_key(env: dict[str, str], target: str) -> str:
    for k in env:
        if k.upper() == target.upper():
            return k
    return target


def _prepend_paths(env: dict[str, str], key: str, dirs: list[Path]) -> None:
    add = [str(d) for d in dirs if d.is_dir()]
    if not add:
        return
    actual = _env_key(env, key)
    current = [p for p in env.get(actual, "").split(os.pathsep) if p]
    merged = [*add, *(p for p in current if p not in add)]
    env[actual] = os.pathsep.join(merged)


def find_cargo() -> str:
    """Localiza `cargo` no PATH ou em `%USERPROFILE%\\.cargo\\bin`."""
    found = shutil.which("cargo")
    if found:
        return found
    ext = ".exe" if os.name == "nt" else ""
    cand = Path.home() / ".cargo" / "bin" / f"cargo{ext}"
    if cand.is_file():
        return str(cand)
    raise FileNotFoundError("build_tauri: cargo não encontrado no PATH nem em ~/.cargo/bin")


def find_npm() -> str:
    """Localiza `npm` (`npm.cmd` tem prioridade no Windows para subprocess sem shell)."""
    for name in ("npm.cmd", "npm") if os.name == "nt" else ("npm",):
        found = shutil.which(name)
        if found:
            return found
    raise FileNotFoundError("build_tauri: npm não encontrado no PATH")


def discover_msvc_sdk() -> Path | None:
    """Procura `ScopeCppSDK\\vc15` dentro das instalações do Visual Studio no Windows."""
    roots = (Path(r"C:\Program Files\Microsoft Visual Studio"), Path(r"C:\Program Files (x86)\Microsoft Visual Studio"))
    for base in roots:
        if not base.is_dir():
            continue
        for cand in sorted(base.glob("*/*/SDK/ScopeCppSDK/vc15")):
            if (cand / "VC" / "bin" / "link.exe").is_file() and (cand / "SDK" / "bin" / "rc.exe").is_file():
                return cand
    return None


def msvc_env(base: Mapping[str, str] | None = None, sdk_dir: Path | None = None) -> dict[str, str]:
    """Prepara `PATH`, `LIB` e `INCLUDE` com `~/.cargo/bin` e `ScopeCppSDK\\vc15` quando `link.exe` não está no PATH."""
    env = dict(os.environ if base is None else base)
    cargo_bin = Path.home() / ".cargo" / "bin"
    _prepend_paths(env, "PATH", [cargo_bin])
    path_key = _env_key(env, "PATH")
    chosen = sdk_dir
    if chosen is None and not shutil.which("link.exe", path=env.get(path_key, "")):
        chosen = discover_msvc_sdk()
    if chosen is not None:
        _prepend_paths(env, "PATH", [chosen / "VC" / "bin", chosen / "SDK" / "bin"])
        _prepend_paths(env, "LIB", [chosen / "VC" / "lib", chosen / "SDK" / "lib"])
        _prepend_paths(
            env,
            "INCLUDE",
            [chosen / "VC" / "include", chosen / "SDK" / "include" / "um", chosen / "SDK" / "include" / "shared",
             chosen / "SDK" / "include" / "ucrt"],
        )
    return env


def is_file_writable(path: Path) -> bool:
    """True se o arquivo ainda não existe ou pode ser aberto para escrita (sem estar travado por outro processo)."""
    if not path.exists():
        return True
    try:
        with path.open("r+b"):
            return True
    except OSError:
        return False


def _version_matches(actual: str, expected: str) -> bool:
    """Aceita sufixo local `+cpu` quando o lock não fixa sufixo (ex.: `torch==2.8.0` vs `2.8.0+cpu`)."""
    return actual == expected or ("+" not in expected and actual.split("+", 1)[0] == expected)


def build_tools_satisfied(req_file: Path, *, check_pkg: str | None = None) -> bool:
    """True quando todas as distribuições pinadas (`pkg==ver`) em `req_file` já estão instaladas no venv."""
    if not req_file.is_file():
        return False
    checked = 0
    for raw in req_file.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or "==" not in line:
            continue
        pkg, expected = (part.strip() for part in line.split("==", 1))
        try:
            if not _version_matches(metadata.version(pkg), expected):
                return False
        except metadata.PackageNotFoundError:
            return False
        checked += 1
    if check_pkg is not None:
        try:
            metadata.version(check_pkg)
        except metadata.PackageNotFoundError:
            return False
    return checked > 0


def ui_deps_satisfied(ui_dir: Path) -> bool:
    """True quando `ui/node_modules` existe e satisfaz as dependências não-opcionais de `ui/package-lock.json`."""
    nm = ui_dir / "node_modules"
    hidden_lock = nm / ".package-lock.json"
    if not nm.is_dir() or not (nm / ".bin").is_dir() or not hidden_lock.is_file():
        return False
    src_lock = ui_dir / "package-lock.json"
    if not src_lock.is_file():
        return True
    try:
        wanted = json.loads(src_lock.read_text(encoding="utf-8")).get("packages")
        installed = json.loads(hidden_lock.read_text(encoding="utf-8")).get("packages")
    except (OSError, ValueError):
        return False
    if not isinstance(wanted, dict) or not isinstance(installed, dict):
        return False
    for path, meta in wanted.items():
        if not path or not isinstance(meta, dict) or meta.get("optional"):
            continue
        cur = installed.get(path)
        if not isinstance(cur, dict) or cur.get("version") != meta.get("version"):
            return False
    return True


def check_tauri_prereqs(root: Path) -> str | None:
    """Valida `ui/node_modules`, `npm` e `cargo` antes de iniciar o PyInstaller; devolve motivo ou None."""
    if not (root / "ui" / "node_modules").is_dir():
        return "build_tauri: ui/node_modules ausente (rode `cd ui && npm ci` ou `gerar-exe.bat`)"
    for finder in (find_npm, find_cargo):
        try:
            finder()
        except FileNotFoundError as e:
            return str(e)
    return None


def build_tauri_shell(root: Path, out: Path) -> tuple[Path, float]:
    """Compila frontend Vite (`ui/`) e casca Tauri release (`--features custom-protocol`); retorna `(exe, segundos)`."""
    t0 = time.perf_counter()
    if err := check_tauri_prereqs(root):
        raise FileNotFoundError(err)
    npm = find_npm()
    cargo = find_cargo()
    subprocess.run([npm, "run", "build"], cwd=str(root / "ui"), check=True)  # noqa: S603
    default_target = root / "ui" / "src-tauri" / "target"
    custom_target = not is_file_writable(default_target / "release" / TAURI_BIN)
    target_dir = (out / "tauri-target") if custom_target else default_target
    cmd = [cargo, "build", "--release", "--locked", "--features", "custom-protocol"]
    if custom_target:
        cmd.extend(["--target-dir", str(target_dir)])
    subprocess.run(cmd, cwd=str(root / "ui" / "src-tauri"), env=msvc_env(), check=True)  # noqa: S603
    exe = target_dir / "release" / TAURI_BIN
    if not exe.is_file():
        raise FileNotFoundError(f"build_tauri: binário Tauri ausente após build ({exe.name})")
    return exe, round(time.perf_counter() - t0, 1)


def folder_stats(folder: Path) -> dict[str, float]:
    files = [p for p in folder.rglob("*") if p.is_file()]
    return {"files": len(files), "mb": round(sum(p.stat().st_size for p in files) / 1024 / 1024, 1)}


def _dist_version(name: str) -> str:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return "ausente"


def write_build_info(out: Path, dist: Path, exe_name: str, code: int, seconds: float, version: str, failed: list[str],
                     stamp: str = "dev", pyi_s: float = 0.0, tauri_s: float = 0.0) -> dict[str, Any]:
    extra = {**folder_stats(dist), "pyinstaller_seconds": round(pyi_s, 1), "tauri_seconds": round(tauri_s, 1),
             "tauri_mb": round((dist / exe_name).stat().st_size / 1024 / 1024, 1)} if code == 0 and (dist / exe_name).exists() else {}
    info: dict[str, Any] = {"exit": code, "seconds": round(seconds, 1), "version": version, "product_version": f"{version}+{stamp}",
                            "pyinstaller": _dist_version("pyinstaller"),
                            "hooks_contrib": _dist_version("pyinstaller-hooks-contrib"), "python": sys.version.split()[0],
                            "metadata_probe_failed": failed, **extra}
    (out / "build-info.json").write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
    return info


def metadata_fingerprint(root: Path, metadata_names: Sequence[str], excludes: Sequence[str]) -> str:
    """Hash da versão do Python, locks e lista de módulos de `listener/` para reusar `CLOSURE_PROBE` e cache incremental."""
    h = hashlib.sha256()
    h.update(f"{sys.version_info[:3]}|{tuple(metadata_names)}|{tuple(excludes)}".encode())
    for rel in ("pyproject.toml", "requirements/windows.txt"):
        p = root / rel
        if p.is_file():
            h.update(p.read_bytes())
    pkg = root / "listener"
    if pkg.is_dir():
        mods = sorted(p.relative_to(root).as_posix() for p in pkg.rglob("*.py") if "__pycache__" not in p.parts)
        h.update("\n".join(mods).encode("utf-8"))
    return h.hexdigest()[:16]


def read_metadata_cache(cache_path: Path, fingerprint: str) -> list[str] | None:
    if not cache_path.is_file():
        return None
    with contextlib.suppress(OSError, ValueError, KeyError):
        cached = json.loads(cache_path.read_text(encoding="utf-8"))
        if cached.get("fingerprint") == fingerprint and cached.get("failed") == [] and isinstance(cached.get("dists"), list):
            return list(cached["dists"])
    return None


def write_metadata_cache(cache_path: Path, fingerprint: str, dists: Sequence[str]) -> None:
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps({"fingerprint": fingerprint, "dists": list(dists), "failed": []}, ensure_ascii=False),
                          encoding="utf-8")


def make_fast_zip(dist: Path, out: Path, name: str, version: str, *, level: int = ZIP_LEVEL) -> Path:
    """Empacota `dist` com `dist.name` na raiz em nível 3 (~1,9x mais rápido), sem recomprimir `STORED_EXTS`."""
    target = out / f"{name}-{version}-win64.zip"
    files = sorted(p for p in dist.rglob("*") if p.is_file())
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=level) as archive:
        for path in files:
            arcname = f"{dist.name}/{path.relative_to(dist).as_posix()}"
            comp = zipfile.ZIP_STORED if path.suffix.lower() in STORED_EXTS else zipfile.ZIP_DEFLATED
            archive.write(path, arcname, compress_type=comp)
    return target
