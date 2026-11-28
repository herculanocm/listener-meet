"""Processos, portável (F2 item 2, CP15): lançar o worker solto do app, baixar a própria prioridade, medir a memória e
montar o comando e o ambiente do worker. O win32 sobrescreve `spawn_detached`, `spawn_child`, `lower_own_priority` e
`memory_rss` em `platform/win32/`; aqui fica o que serve a posix (e ao Windows sem a camada, como fallback). Nunca
`preexec_fn` (não é seguro num processo com threads): o filho ao vivo da F4 é rebaixado pelo pai logo depois de nascer."""
from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path

NICE_STEP = 10
NICE_MAX = 19
WORKER_FLAG = "--worker"
LIGHT_FLAG = "--light"           # F3: worker leve (só jobs `llm`, sem torch)
LIVE_FLAG = "--live"             # F4: processo ao vivo (legendas), preso à gravação
SCREEN_FLAG = "--screen"         # F5.27: o filho da gravação da tela, preso à tela da reunião
OPEN_FLAG = "--open"             # F5.13: a tela pedida ao app (o ícone fixado, o Jump List)


def worker_command(light: bool = False, db_dir: str | Path | None = None) -> list[str]:
    """`python -m listener --worker [--light] [--db DIR]` no venv; `listener-meet.exe --worker ...` no executável empacotado
    (PyInstaller, R-10; F5.8), que liga `sys.frozen` e tem o próprio `.exe` em `sys.executable`."""
    flags = [WORKER_FLAG, *([LIGHT_FLAG] if light else []), *(("--db", str(db_dir)) if db_dir else ())]
    if getattr(sys, "frozen", False):
        return [sys.executable, *flags]
    return [sys.executable, "-m", "listener", *flags]


def live_command(db_dir: str | Path, meeting_id: int) -> list[str]:
    """`python -m listener --live --db DIR --meeting ID` no venv; `listener-meet.exe --live ...` empacotado (F4, F5.8)."""
    flags = [LIVE_FLAG, "--db", str(db_dir), "--meeting", str(int(meeting_id))]
    if getattr(sys, "frozen", False):
        return [sys.executable, *flags]
    return [sys.executable, "-m", "listener", *flags]


def screen_command(db_dir: str | Path, meeting_id: int) -> list[str]:
    """F5.27: `python -m listener --screen --db DIR --meeting ID` no venv; `listener-meet.exe --screen ...` empacotado, pelo
    mesmo caminho do `--live`."""
    flags = [SCREEN_FLAG, "--db", str(db_dir), "--meeting", str(int(meeting_id))]
    if getattr(sys, "frozen", False):
        return [sys.executable, *flags]
    return [sys.executable, "-m", "listener", *flags]


def live_prepare_command(db_dir: str | Path | None = None, what: str = "live") -> list[str]:
    """`--live --prepare [--what rag] [--db DIR]`: baixa `small` e `base` (o padrão, `live`) ou o e5-small da busca local
    (`rag`, F5.1 A-08) fora da gravação, com progresso em linhas JSON no stdout."""
    flags = [LIVE_FLAG, "--prepare", *(("--what", what) if what != "live" else ()), *(("--db", str(db_dir)) if db_dir else ())]
    if getattr(sys, "frozen", False):
        return [sys.executable, *flags]
    return [sys.executable, "-m", "listener", *flags]


def hf_check_command(db_dir: str | Path | None = None) -> list[str]:
    """`--hf-check [--db DIR]` (F5.11, A-29): o teste do token do Hugging Face num filho; o token vai pelo stdin, nunca aqui."""
    flags = ["--hf-check", *(("--db", str(db_dir)) if db_dir else ())]
    if getattr(sys, "frozen", False):
        return [sys.executable, *flags]
    return [sys.executable, "-m", "listener", *flags]


def open_command(target: str) -> list[str]:
    """F5.13: `--open <tela>` (history, queue, settings ou record), o pedido ao app que já roda ou a tela da abertura; o
    comando de cada tarefa do Jump List (só o `.exe` as publica: no venv, o comando abriria um console)."""
    flags = [OPEN_FLAG, str(target)]
    if getattr(sys, "frozen", False):
        return [sys.executable, *flags]
    return [sys.executable, "-m", "listener", *flags]


def worker_env(torch_threads: int, base: Mapping[str, str] | None = None) -> dict[str, str]:
    """Ambiente do subprocesso: threads limitadas antes de importar torch e CTranslate2 (D-F2-3), sem avisos de symlink e
    sem a telemetria do pyannote, que vem ligada e manda metadados e o IP a `otel.pyannote.ai` (backlog, pergunta 16)."""
    env = dict(os.environ if base is None else base)
    n = str(max(1, int(torch_threads)))
    env.update({"OMP_NUM_THREADS": n, "MKL_NUM_THREADS": n, "CT2_VERBOSE": "0", "HF_HUB_DISABLE_SYMLINKS_WARNING": "1",
                "PYTHONUTF8": "1", "PYANNOTE_METRICS_ENABLED": "0"})
    return env


def spawn_detached(argv: list[str], env: Mapping[str, str] | None = None) -> int:
    """Lança o processo numa sessão própria (sobrevive ao fim do app, P2) sem herdar os descritores; devolve o pid."""
    p = subprocess.Popen(argv, env=dict(env) if env is not None else None, stdin=subprocess.DEVNULL,  # noqa: S603
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True,
                         start_new_session=sys.platform != "win32")
    return int(p.pid)


def live_env(threads: int, base: Mapping[str, str] | None = None) -> dict[str, str]:
    """Ambiente do processo ao vivo: as threads do Whisper (`live.threads`) também limitam OpenMP e MKL antes da carga."""
    return worker_env(threads, base)


def spawn_child(argv: list[str], env: Mapping[str, str] | None = None) -> subprocess.Popen[bytes]:
    """F4: filho com stdin e stdout binários e stderr descartado, na sessão do app (morre com a gravação); no posix, `nice
    +10` aplicado pelo pai logo depois de nascer (`setpriority`, o equivalente seguro do `preexec_fn`)."""
    p = subprocess.Popen(argv, env=dict(env) if env is not None else None, stdin=subprocess.PIPE,  # noqa: S603
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, close_fds=True)
    lower_priority_of(p.pid)
    return p


def disable_own_power_throttling() -> bool:
    """EcoQoS só existe no Windows (`platform/win32`); aqui não há o que desligar (False)."""
    return False


def sync_stdout_handle() -> None:
    """No posix o fd 1 já é o descritor do SO: nada a sincronizar depois do `dup2`."""


def lower_priority_of(pid: int) -> bool:
    """`nice` do processo `pid` + 10 (até 19) no posix; no Windows a prioridade vai nas flags de criação (False aqui)."""
    if sys.platform == "win32":
        return False
    try:
        current = os.getpriority(os.PRIO_PROCESS, pid)
        os.setpriority(os.PRIO_PROCESS, pid, min(NICE_MAX, current + NICE_STEP))
    except OSError:
        return False
    return True


def lower_own_priority() -> bool:
    """`nice +10` no posix. No Windows sem a camada de plataforma não há o que fazer aqui (False)."""
    if sys.platform == "win32":
        return False
    try:
        os.nice(NICE_STEP)
    except OSError:
        return False
    return True


def set_own_priority(idle: bool) -> bool:
    """F5.18 (PF-02): a classe ociosa durante a gravação só existe no Windows (`platform/win32`). No posix o `nice` só sobe sem
    privilégio (não haveria volta) e o worker já nasce com `nice +10`: nada muda aqui (False)."""
    del idle
    return False


def memory_rss() -> int | None:
    """RSS atual em bytes (Linux: `/proc/self/statm`; macOS: `ru_maxrss`, que é o pico); None quando não dá para ler."""
    if sys.platform == "win32":
        return None
    try:
        if sys.platform == "linux":
            pages = int(Path("/proc/self/statm").read_text().split()[1])
            return pages * os.sysconf("SC_PAGE_SIZE")
        import resource

        peak = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
        return peak if sys.platform == "darwin" else peak * 1024
    except (OSError, ValueError, ImportError):
        return None
