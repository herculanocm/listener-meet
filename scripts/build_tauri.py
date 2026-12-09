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

from scripts.build_env import discover_msvc_sdk as _discover_msvc_sdk
from scripts.build_env import msvc_env as _msvc_env

TAURI_BIN = "listener-meet-ui.exe"
STORED_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".zip", ".whl", ".flac", ".mp3", ".mp4", ".woff2"})
ZIP_LEVEL = 3
UI_DIST_CACHE = "ui-dist-cache.json"
UI_DIST_INPUTS = ("ui/index.html", "ui/overlay.html", "ui/package.json", "ui/package-lock.json", "ui/vite.config.ts")
CLOSURE_PROBE = """
import importlib, json, pkgutil, sys
import listener
failed = []
for m in pkgutil.walk_packages(listener.__path__, "listener.", onerror=failed.append):
    if not m.name.endswith("__main__"):
        try:
            importlib.import_module(m.name)
        except Exception:
            failed.append(m.name)
for name in ("torch", "pyannote.audio", "faster_whisper", "ctranslate2", "onnxruntime", "google.genai", "openai", "anthropic"):
    try:
        importlib.import_module(name)
    except Exception:
        failed.append(name)
from importlib.metadata import packages_distributions
dists = packages_distributions()
loaded = sorted({d for m in list(sys.modules) for d in dists.get(m.split(".")[0], [])})
print(json.dumps({"dists": loaded, "failed": sorted(set(failed))}))
"""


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
    return _discover_msvc_sdk()


def msvc_env(base: Mapping[str, str] | None = None, sdk_dir: Path | None = None) -> dict[str, str]:
    """Prepara `PATH`, `LIB` e `INCLUDE` com `~/.cargo/bin` e MSVC / Windows SDK."""
    return _msvc_env(base, sdk_dir)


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


def tail_log(log_path: Path, *, limit: int = 40) -> str:
    """Devolve as ultimas linhas de um arquivo de log para diagnostico rapido no stderr."""
    if not log_path.is_file():
        return ""
    lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    return "\n".join(lines[-limit:])


def _run_logged(
    cmd: Sequence[str],
    *,
    cwd: Path,
    env: Mapping[str, str] | None = None,
    log_path: Path | None = None,
) -> None:
    if log_path is None:
        env_kw: dict[str, Any] = {"env": dict(env)} if env is not None else {}
        subprocess.run(list(cmd), cwd=str(cwd), check=True, **env_kw)  # noqa: S603
        return
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8", errors="replace") as handle:
        handle.write(f"$ {' '.join(cmd)}\n")
        res = subprocess.run(  # noqa: S603
            list(cmd),
            cwd=str(cwd),
            env=dict(env) if env is not None else None,
            stdout=handle,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    if res.returncode != 0:
        if tail := tail_log(log_path):
            print(tail, file=sys.stderr)
        raise subprocess.CalledProcessError(res.returncode, list(cmd))


def ui_dist_fingerprint(root: Path) -> str:
    """Hash deterministico das entradas do frontend React/Vite para pular recompilacao identica."""
    paths: set[Path] = set()
    for rel in UI_DIST_INPUTS:
        if (p := root / rel).is_file():
            paths.add(p)
    ui_dir = root / "ui"
    if ui_dir.is_dir():
        for pattern in ("tsconfig*.json", ".env*"):
            paths.update(p for p in ui_dir.glob(pattern) if p.is_file())
        for folder_name in ("src", "public"):
            folder = ui_dir / folder_name
            if folder.is_dir():
                paths.update(p for p in folder.rglob("*") if p.is_file())
    h = hashlib.sha256()
    for path in sorted(paths, key=lambda p: p.relative_to(root).as_posix()):
        rel_posix = path.relative_to(root).as_posix()
        h.update(rel_posix.encode("utf-8"))
        h.update(b"\0")
        h.update(path.read_bytes())
        h.update(b"\0")
    return h.hexdigest()[:16]


def ui_dist_up_to_date(root: Path, cache_path: Path, fingerprint: str) -> bool:
    """True quando os artefatos `ui/dist/{index,overlay}.html` existem e batem com o ultimo hash."""
    dist_dir = root / "ui" / "dist"
    if not (dist_dir / "index.html").is_file() or not (dist_dir / "overlay.html").is_file():
        return False
    if not cache_path.is_file():
        return False
    with contextlib.suppress(OSError, ValueError):
        cached = json.loads(cache_path.read_text(encoding="utf-8"))
        return bool(cached.get("fingerprint") == fingerprint)
    return False


def _write_ui_dist_cache(cache_path: Path, fingerprint: str) -> None:
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps({"fingerprint": fingerprint}, ensure_ascii=False), encoding="utf-8")


def build_tauri_shell(root: Path, out: Path, *, clean: bool = False, log_path: Path | None = None) -> tuple[Path, float]:
    """Compila frontend Vite (`ui/`) e casca Tauri release (`--features custom-protocol`); retorna `(exe, segundos)`."""
    t0 = time.perf_counter()
    if err := check_tauri_prereqs(root):
        raise FileNotFoundError(err)
    npm = find_npm()
    cargo = find_cargo()
    if log_path is not None:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text("", encoding="utf-8")
    ui_cache = out / UI_DIST_CACHE
    ui_fp = ui_dist_fingerprint(root)
    if clean or not ui_dist_up_to_date(root, ui_cache, ui_fp):
        _run_logged([npm, "run", "build"], cwd=root / "ui", log_path=log_path)
        _write_ui_dist_cache(ui_cache, ui_fp)
    default_target = root / "ui" / "src-tauri" / "target"
    custom_target = not is_file_writable(default_target / "release" / TAURI_BIN)
    target_dir = (out / "tauri-target") if custom_target else default_target
    cmd = [cargo, "build", "--release", "--locked", "--features", "custom-protocol"]
    if custom_target:
        cmd.extend(["--target-dir", str(target_dir)])
    _run_logged(cmd, cwd=root / "ui" / "src-tauri", env=msvc_env(), log_path=log_path)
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
                     stamp: str = "dev", pyi_s: float = 0.0, tauri_s: float = 0.0,
                     pruned_files: int = 0, pruned_mb: float = 0.0) -> dict[str, Any]:
    extra = {**folder_stats(dist), "pyinstaller_seconds": round(pyi_s, 1), "tauri_seconds": round(tauri_s, 1),
             "tauri_mb": round((dist / exe_name).stat().st_size / 1024 / 1024, 1)} if code == 0 and (dist / exe_name).exists() else {}
    if code == 0 and pruned_files > 0:
        extra["pruned_files"] = pruned_files
        extra["pruned_mb"] = round(pruned_mb, 1)
    info: dict[str, Any] = {"exit": code, "seconds": round(seconds, 1), "version": version, "product_version": f"{version}+{stamp}",
                            "pyinstaller": _dist_version("pyinstaller"),
                            "hooks_contrib": _dist_version("pyinstaller-hooks-contrib"), "python": sys.version.split()[0],
                            "metadata_probe_failed": failed, **extra}
    (out / "build-info.json").write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
    return info


def metadata_fingerprint(
    root: Path,
    metadata_names: Sequence[str],
    excludes: Sequence[str],
    extra: Sequence[str] = (),
) -> str:
    """Hash da versao Python (major.minor), locks e configuracao do empacotamento para cache incremental."""
    h = hashlib.sha256()
    h.update(f"{sys.version_info[:2]}|{tuple(metadata_names)}|{tuple(excludes)}|{tuple(extra)}".encode())
    for rel in ("pyproject.toml", "requirements/windows.txt", "requirements/build-windows.txt"):
        p = root / rel
        if p.is_file():
            h.update(p.read_bytes())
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
    """Empacota `dist` com `dist.name` na raiz em nivel 3 de forma atomica (`.tmp` + `os.replace`)."""
    target = out / f"{name}-{version}-win64.zip"
    tmp = target.with_suffix(".zip.tmp")
    out.mkdir(parents=True, exist_ok=True)
    files = sorted(p for p in dist.rglob("*") if p.is_file())
    try:
        with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=level) as archive:
            for path in files:
                arcname = f"{dist.name}/{path.relative_to(dist).as_posix()}"
                comp = zipfile.ZIP_STORED if path.suffix.lower() in STORED_EXTS else zipfile.ZIP_DEFLATED
                archive.write(path, arcname, compress_type=comp)
        tmp.replace(target)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return target
