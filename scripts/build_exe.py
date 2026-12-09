"""Empacota listener-meet em PASTA (F5.8/F6/F6.16, D-069, D-126, D-156): `listener-meet.exe` (Tauri v2) +
`listener-meet-core.exe` (PyInstaller `--onedir --windowed`), sidecar + UI em paralelo, cache incremental e logs
em `build/exe/logs/`. Use `python scripts\\build_exe.py [--zip] [--clean] [--low-priority]`."""
from __future__ import annotations

import argparse
import concurrent.futures
import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, NamedTuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
OUT = ROOT / "build" / "exe"
ICON = ROOT / "ui" / "src-tauri" / "icons" / "icon.ico"
NAME = "listener-meet"
EXE = f"{NAME}.exe"
CORE_NAME = "listener-meet-core"
CORE_EXE = f"{CORE_NAME}.exe"
DIST = OUT / "dist" / NAME
HOOKS_DIR = ROOT / "scripts" / "pyinstaller_hooks"
STAMP = "build-stamp.txt"                          # D-081: o commit do build, dentro do pacote `listener` (lido pelo Sobre)
UNSHAREABLE = ("o zip é para compartilhar e precisa de um commit: commite as mudanças e gere de novo (o carimbo deu {stamp})")
REFUSAL = ("feche o listener-meet; se já fechou, um processamento em segundo plano ainda roda: espere ou encerre pelo "
           "Gerenciador de Tarefas")
INTERRUPTED = ("sobrou listener-meet.old de um build anterior ao lado de listener-meet: se esse build terminou certo, a "
               "boa é listener-meet; se ele foi interrompido, a boa é a .old. Apague a que não vale e rode de novo")
# as distribuições do log de versões (log.py, worker.py), além das que a sondagem achar carregadas
METADATA = ("numpy", "scipy", "soundfile", "sounddevice", "proc-tap", "PyAudioWPatch", "pycaw", "faster-whisper", "ctranslate2",
            "onnxruntime", "torch", "torchaudio", "pyannote-audio", "huggingface_hub", "google-genai", "openai", "anthropic",
            "truststore", "httpx", "tokenizers", "lightning", "torchmetrics")
METADATA_SKIP = frozenset({"listener-meet"})       # a do próprio app (instalado editável) traria o caminho do repositório
# dados lidos em tempo de execução: o VAD (onnx) do faster-whisper, a configuração da telemetria do pyannote
# (lida na importação) e o version.info do lightning
DATA_PACKAGES = ("faster_whisper", "pyannote.audio", "lightning")
# importações que a análise estática não vê: PyAV (`av._cyutil`), filelock (`filelock._soft`) e `pyannote.audio` (hook exclui `sample`)
WHOLE_PACKAGES = ("av", "filelock")
HIDDEN = ("truststore", "exe_probe")               # o truststore entra por nome (llm/registry.py); a sonda pelo lançador
# salvaguarda contra fakes, toolkits GUI (impede hooks do matplotlib de puxar Tcl/Tk), dev e torchcodec sem FFmpeg (D-025)
EXCLUDES = ("tests", "PySide6", "shiboken6", "PyQt5", "PyQt6", "tkinter", "_tkinter", "turtle", "idlelib", "turtledemo",
            "pytest", "_pytest", "pytest_xdist", "execnet", "mypy", "ruff", "IPython", "jupyter", "notebook", "lib2to3",
            "torchcodec", "pyannote.audio.sample")
METADATA_CACHE = "metadata-cache.json"
# o Python embutido ignora o `PYTHONUTF8` do `worker_env` (medido em 30/10: `utf8_mode` 0 no filho): o modo UTF-8 vai no
# próprio executável, para o app e para todos os filhos, como os filhos do venv já rodam
UTF8_OPTION = "X utf8"
LAUNCHER = '''"""Entrada do listener-meet.exe, gerada por scripts/build_exe.py (F5.8): o mesmo despacho de `python -m listener`;
`--probe` roda a sonda do build (scripts/exe_probe.py)."""
import sys

if "--multiprocessing-fork" in sys.argv:    # filho do multiprocessing (o app não usa hoje): o freeze_support assume e sai
    import multiprocessing

    multiprocessing.freeze_support()
if sys.argv[1:2] == ["--probe"]:
    import exe_probe

    sys.exit(exe_probe.main(sys.argv[2:]))
from listener.__main__ import main

sys.exit(main())
'''
VERSION_INFO = """VSVersionInfo(ffi=FixedFileInfo(filevers={v}, prodvers={v}), kids=[StringFileInfo([StringTable('041604B0', [
  StringStruct('FileDescription', '{name}'), StringStruct('ProductName', '{name}'),
  StringStruct('FileVersion', '{s}'), StringStruct('ProductVersion', '{ps}'),
  StringStruct('InternalName', '{name}'), StringStruct('OriginalFilename', '{exe}')])]),
  VarFileInfo([VarStruct('Translation', [1046, 1200])])])"""


# ---------------------------------------------------------------- partes puras (testadas sem empacotar)
def version_tuple(version: str) -> tuple[int, int, int, int]:
    """As partes inteiras da versão, completadas com zeros até quatro ("0.4.0" -> (0, 4, 0, 0); "0.5.0rc1" -> (0, 5, 0, 0))."""
    numbers: list[int] = []
    for part in version.split("."):
        match = re.match(r"\d+", part)
        if match is None:
            break
        numbers.append(int(match.group()))
    a, b, c, d = [*numbers, 0, 0, 0, 0][:4]
    return a, b, c, d


def pyinstaller_command(launcher: Path, icon: Path, version_file: Path, dists: Sequence[str],
                        stamp_file: Path | None = None, distpath: Path | None = None, *, clean: bool = False) -> list[str]:
    """O comando do PyInstaller, em pasta e sem console; usa cache incremental salvo quando `clean=True` (D-081)."""
    target_dist = distpath or (OUT / "work" / "pyinstaller-dist")
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", *(["--clean"] if clean else ()), "--onedir", "--windowed",
           f"--name={CORE_NAME}", f"--distpath={target_dist}", f"--workpath={OUT / 'work'}", f"--specpath={OUT}",
           f"--paths={ROOT}", f"--paths={ROOT / 'scripts'}", f"--additional-hooks-dir={HOOKS_DIR}",
           f"--icon={icon}", f"--version-file={version_file}", "--collect-submodules=listener",
           f"--python-option={UTF8_OPTION}", "--log-level=WARN"]
    cmd += [f"--exclude-module={m}" for m in EXCLUDES]
    cmd += [f"--collect-data={p}" for p in DATA_PACKAGES]
    cmd += [f"--collect-submodules={p}" for p in WHOLE_PACKAGES]
    cmd += [f"--hidden-import={m}" for m in HIDDEN]
    cmd += [f"--copy-metadata={d}" for d in dists]
    if stamp_file is not None:
        cmd.append(f"--add-data={stamp_file}{os.pathsep}listener")
    return [*cmd, str(launcher)]


def git_stamp(root: Path, run: Callable[..., Any] = subprocess.run) -> str:
    """O commit do build (D-081): delega ao helper compartilhado em `scripts/build_env.py`."""
    from scripts.build_env import git_stamp as _stamp

    return _stamp(root, run)


def make_zip(dist: Path, out: Path, version: str, *, level: int = 3) -> Path:
    """`--zip` (D-081): empacota a pasta inteira com `listener-meet` na raiz via `make_fast_zip` (nível 3)."""
    from scripts.build_tauri import make_fast_zip

    return make_fast_zip(dist, out, NAME, version, level=level)


def check_not_running(dist: Path, opener: Callable[..., Any] = open) -> str | None:
    """Camada 1: um `.exe` vivo do app ou de um worker não abre para escrita (erro de compartilhamento). None = pode seguir."""
    for name in (EXE, CORE_EXE):
        exe = dist / name
        if not exe.exists():
            continue
        try:
            with opener(exe, "r+b"):
                pass
        except OSError:
            return REFUSAL
    return None


class InterruptedBuildError(Exception):
    """Sobrou o `.old` de um build anterior junto com uma pasta nova (o build caiu, ou terminou certo sem conseguir apagar
    o `.old`): só o dono sabe qual das duas vale."""


def move_aside(dist: Path) -> Path | None:
    """Camada 2: a pasta antiga vira `.old` (renomear falha se algo dela estiver aberto: o OSError sobe e quem chama
    recusa). Um `.old` que já existe é de um build interrompido e nunca sai sem decidir qual vale: sozinho, ele é a pasta
    boa e volta antes; junto com uma pasta nova, a escolha é do dono (`InterruptedBuildError`). None sem pasta antiga."""
    old = dist.with_name(dist.name + ".old")
    if old.exists():
        if dist.exists():
            raise InterruptedBuildError(INTERRUPTED)
        old.rename(dist)
    if not dist.exists():
        return None
    dist.rename(old)
    return old


def discard(path: Path) -> None:
    """Renomeia antes de apagar para falhar inteiro caso algo esteja aberto."""
    doomed = path.with_name(path.name + ".apagar")
    if doomed.exists():
        shutil.rmtree(doomed, ignore_errors=True)
    path.rename(doomed)
    shutil.rmtree(doomed, ignore_errors=True)


def settle(dist: Path, old: Path | None, ok: bool) -> str | None:
    """Limpa `.old` no sucesso ou restaura `.old` na falha."""
    if old is None:
        return None
    try:
        if ok:
            discard(old)
            return None
        if dist.exists():
            discard(dist)
        old.rename(dist)
    except OSError:
        where = "a pasta antiga ficou em" if ok else "a pasta antiga não voltou; está em"
        return f"{where} {old.name} (algo aberto): feche e apague ou renomeie à mão"
    return None


# ---------------------------------------------------------------- etapas com efeito
def subprocess_env() -> dict[str, str]:
    warn = "ignore:torchcodec is not installed correctly:UserWarning,ignore::UserWarning:pyannote.audio.core.io"
    existing = os.environ.get("PYTHONWARNINGS", "").strip()
    combined = f"{existing},{warn}" if existing else warn
    return dict(os.environ, PYTHONPATH=str(ROOT), PYANNOTE_METRICS_ENABLED="0", HF_HUB_OFFLINE="1",
                PYTHONUTF8="1", PYTHONWARNINGS=combined)


def metadata_fingerprint(root: Path = ROOT) -> str:
    from scripts.build_tauri import metadata_fingerprint as _fp

    return _fp(root, METADATA, EXCLUDES, (*DATA_PACKAGES, *WHOLE_PACKAGES, *HIDDEN))


def loaded_distributions(cache_path: Path | None = None, *, clean: bool = False,
                         probe: Callable[[], tuple[list[str], list[str]]] | None = None) -> tuple[list[str], list[str], bool]:
    """`METADATA` mais as distribuições carregadas pelo core, com cache em `build/exe/metadata-cache.json`."""
    from scripts.build_tauri import CLOSURE_PROBE, read_metadata_cache, write_metadata_cache

    fp = metadata_fingerprint()
    if cache_path is not None and not clean and (hit := read_metadata_cache(cache_path, fp)) is not None:
        return hit, [], True
    if probe is not None:
        dists, failed = probe()
    else:
        done = subprocess.run([sys.executable, "-c", CLOSURE_PROBE], env=subprocess_env(), capture_output=True,  # noqa: S603
                              text=True, encoding="utf-8", check=True)
        parsed = json.loads(done.stdout.strip().splitlines()[-1])
        dists = sorted((set(METADATA) | set(parsed["dists"])) - METADATA_SKIP)
        failed = list(parsed["failed"])
    if cache_path is not None and not failed:
        write_metadata_cache(cache_path, fp, dists)
    return dists, failed, False


class Prepared(NamedTuple):
    launcher: Path
    icon: Path
    version_file: Path
    dists: list[str]
    failed: list[str]                                  # os módulos que a sondagem da metadata não importou
    stamp_file: Path | None = None                     # D-081: o commit, dentro do pacote `listener`
    clean_needed: bool = False                         # True quando `--clean` ou lock/módulos mudaram desde o último build


def prepare(version: str, stamp: str = "dev", clean: bool = False) -> Prepared:
    """O lançador, o ícone, o arquivo de versão, o carimbo do commit e a lista da metadata, todos em `build/exe/`."""
    if not ICON.is_file():
        raise FileNotFoundError(f"ícone do build ausente: {ICON}")
    for sub in ("launcher", "stamp"):
        (OUT / sub).mkdir(parents=True, exist_ok=True)
    launcher = OUT / "launcher" / "listener_meet.py"
    launcher.write_text(LAUNCHER, encoding="utf-8")
    version_file = OUT / "version-info.txt"
    ver_txt = VERSION_INFO.format(v=version_tuple(version), s=version, ps=f"{version}+{stamp}", name=CORE_NAME, exe=CORE_EXE)
    version_file.write_text(ver_txt, encoding="utf-8")
    stamp_file = OUT / "stamp" / STAMP
    stamp_file.write_text(stamp, encoding="utf-8")
    dists, failed, hit = loaded_distributions(OUT / METADATA_CACHE, clean=clean)
    if failed:
        print(f"build_exe: a sondagem da metadata não importou: {', '.join(failed)}", file=sys.stderr)
    return Prepared(launcher, ICON, version_file, dists, failed, stamp_file, clean_needed=(clean or not hit))


def run_pyinstaller(cmd: list[str], *, log_path: Path | None = None) -> int:
    env = subprocess_env()
    if log_path is None:
        return subprocess.run(cmd, cwd=str(ROOT), env=env, check=False).returncode  # noqa: S603
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("w", encoding="utf-8", errors="replace") as handle:
        res = subprocess.run(cmd, cwd=str(ROOT), env=env, stdout=handle, stderr=subprocess.STDOUT,  # noqa: S603
                             text=True, encoding="utf-8", errors="replace", check=False)
    if res.returncode != 0:
        from scripts.build_tauri import tail_log

        if tail := tail_log(log_path):
            print(tail, file=sys.stderr)
    return res.returncode


def refuse(message: str) -> int:
    print(f"build_exe: {message}", file=sys.stderr)
    return 2


def _run_parallel(run: Callable[[list[str]], int], cmd: list[str],
                  build_ui: Callable[[Path, Path], tuple[Path, float]], out: Path) -> tuple[int, float, Path | None, float]:
    """Roda PyInstaller e casca Tauri v2 em paralelo (1-2 núcleos no PyInstaller, demais em Vite + Cargo); exceção espera o outro ramo."""
    def _pyi() -> tuple[int, float]:
        t = time.perf_counter()
        return run(cmd), time.perf_counter() - t

    with concurrent.futures.ThreadPoolExecutor(max_workers=2, thread_name_prefix="build") as pool:
        f_tauri = pool.submit(build_ui, ROOT, out)
        f_pyi = pool.submit(_pyi)
        code, pyi_s = f_pyi.result()
        if code != 0:
            with contextlib.suppress(Exception):
                f_tauri.result()
            return code, pyi_s, None, 0.0
        tauri_exe, tauri_s = f_tauri.result()
        return code, pyi_s, tauri_exe, tauri_s


def _make_runners(
    run: Callable[[list[str]], int],
    build_ui: Callable[[Path, Path], tuple[Path, float]] | None,
    out: Path,
    need_clean: bool,
) -> tuple[Callable[[list[str]], int], Callable[[Path, Path], tuple[Path, float]]]:
    run_step = (lambda c: run_pyinstaller(c, log_path=out / "logs" / "pyinstaller.log")) if run is run_pyinstaller else run
    if build_ui is not None:
        return run_step, build_ui
    from scripts.build_tauri import build_tauri_shell

    print("build_exe: compilando PyInstaller + Tauri v2 em paralelo (logs em build/exe/logs/)", flush=True)
    return run_step, lambda r, o: build_tauri_shell(r, o, clean=need_clean, log_path=out / "logs" / "tauri.log")


def _stage_dist(stage_core: Path, dist: Path, tauri_exe: Path | None) -> tuple[int, float]:
    if not (stage_core / CORE_EXE).is_file() or tauri_exe is None or not tauri_exe.is_file():
        return 0, 0.0
    from scripts.build_env import prune_internal

    pruned_files, pruned_bytes = prune_internal(stage_core / "_internal")
    shutil.copy2(tauri_exe, stage_core / EXE)
    dist.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(stage_core), str(dist))
    return pruned_files, pruned_bytes / 1024 / 1024


def build(version: str, dist: Path = DIST, out: Path = OUT, run: Callable[[list[str]], int] = run_pyinstaller,
          stamp: str = "dev", build_ui: Callable[[Path, Path], tuple[Path, float]] | None = None,
          *, clean: bool = False) -> int:
    """Recusa antes de mexer, troca `.old` de lado, gera sidecar PyInstaller + casca Tauri v2 em paralelo; restaura `.old`."""
    if refusal := check_not_running(dist):
        return refuse(refusal)
    try:
        old = move_aside(dist)
    except (InterruptedBuildError, OSError) as e:
        return refuse(str(e) if isinstance(e, InterruptedBuildError) else REFUSAL)
    stage_core = out / "work" / "pyinstaller-dist" / CORE_NAME
    shutil.rmtree(stage_core, ignore_errors=True)
    t0 = time.perf_counter()
    code, ok, failed, pyi_s, tauri_s, pruned_files, pruned_mb = 1, False, [], 0.0, 0.0, 0, 0.0
    try:
        prereq_err: str | None = None
        if build_ui is None:
            from scripts.build_tauri import check_tauri_prereqs

            prereq_err = check_tauri_prereqs(ROOT)
        if prereq_err is not None:
            code = refuse(prereq_err)
        else:
            prepared = prepare(version, stamp, clean) if clean else prepare(version, stamp)
            failed = prepared.failed
            need_clean = clean or bool(getattr(prepared, "clean_needed", False))
            cmd = pyinstaller_command(prepared.launcher, prepared.icon, prepared.version_file, prepared.dists,
                                      prepared.stamp_file, distpath=stage_core.parent, clean=need_clean)
            run_step, ui_step = _make_runners(run, build_ui, out, need_clean)
            code, pyi_s, tauri_exe, tauri_s = _run_parallel(run_step, cmd, ui_step, out)
            if code == 0:
                pruned_files, pruned_mb = _stage_dist(stage_core, dist, tauri_exe)
            ok = code == 0 and (dist / EXE).is_file() and (dist / CORE_EXE).is_file()
    finally:
        shutil.rmtree(stage_core, ignore_errors=True)
        if warning := settle(dist, old, ok):
            print(f"build_exe: {warning}", file=sys.stderr)
    result = 0 if ok else (code or 1)
    from scripts.build_tauri import write_build_info

    info = write_build_info(out, dist, EXE, result, time.perf_counter() - t0, version, failed, stamp, pyi_s, tauri_s,
                            pruned_files=pruned_files, pruned_mb=pruned_mb)
    print(json.dumps(info, ensure_ascii=False))
    return result


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):              # mensagens em PT-BR também com a saída num pipe (cp1252 por padrão)
        with contextlib.suppress(Exception):
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    if sys.platform != "win32":
        print("build_exe: o executável é só para o Windows (F5.8; Linux e macOS ficam para a F7)", file=sys.stderr)
        return 2
    parser = argparse.ArgumentParser(prog="build_exe", description="o listener-meet.exe em pasta (F5.8/F6, D-081)")
    parser.add_argument("--zip", action="store_true", help="também o zip com a versão no nome, para compartilhar")
    parser.add_argument("--clean", action="store_true", help="força análise limpa do PyInstaller e ignora o cache de metadata")
    parser.add_argument("--low-priority", action="store_true", help="roda abaixo do normal para dividir CPU com outras tarefas")
    args = parser.parse_args(argv)
    stamp = git_stamp(ROOT)
    if args.zip and (stamp.endswith(".dirty") or stamp == "sem-git"):
        return refuse(UNSHAREABLE.format(stamp=stamp))     # antes do build: o zip sempre corresponde a um commit
    from listener import __version__
    from listener.platform import get_platform

    plat = get_platform()
    if args.low_priority:
        plat.lower_own_priority()
    else:
        plat.disable_own_power_throttling()                # evita Windows 11 EcoQoS jogar PyInstaller para os E-cores
    OUT.mkdir(parents=True, exist_ok=True)
    code = build(__version__, stamp=stamp, clean=args.clean)
    if code == 0 and args.zip:
        target = make_zip(DIST, OUT, __version__)
        print(json.dumps({"zip": str(target), "mb": round(target.stat().st_size / 1024 / 1024, 1)}, ensure_ascii=False))
    return code


if __name__ == "__main__":
    sys.exit(main())
