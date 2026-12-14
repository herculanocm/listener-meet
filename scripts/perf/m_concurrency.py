"""F6.20 lote 0 `concurrency`: o wall até três cargas do job pesado terminarem num trecho real de reunião: a diarização do R
(`PyannoteDiarizer.diarize`), o Whisper do R e o Whisper do L (`FasterWhisperTranscriber.transcribe`, como o runner).

Variantes (`--variants`, intercaladas):
- `serie12`: um processo, as três em série com `--torch-threads` (o job de hoje).
- `thrVWK` (ex.: `thr444`): um processo, três threads ao mesmo tempo; torch com V threads e o Whisper com `num_workers=2`
  e W threads por trabalhador; sufixo `k0` liga `KMP_BLOCKTIME=0` e `OMP_WAIT_POLICY=PASSIVE`.
- `procVWL` (ex.: `proc444`): três processos ao mesmo tempo (V, W e L threads), cada um com o seu modelo.
Os modelos carregam antes do relógio (filho imprime `ready` e espera `go` no stdin). Saída por variante: wall total, wall
e RTF por carga, RSS de pico e, contra a primeira variante da mesma rodada, a semelhança das palavras de cada Whisper.
D-059: nada de texto de fala nos JSON; só contagens e razões."""
from __future__ import annotations

import json
import re
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np

from . import audio
from .common import Report, child_env, interleaved, parse_child, rss_mb, start_child

TASKS = ("diar", "wr", "wl")
KMP0 = {"KMP_BLOCKTIME": "0", "OMP_WAIT_POLICY": "PASSIVE"}
QUIET = {"PYTHONWARNINGS": "ignore"}            # o stderr não enche o pipe antes do `ready`
VARIANT_RE = re.compile(r"^(serie|thr|proc)(\d+)?(k0)?$")


def parse_variant(label: str, total: int) -> dict[str, Any]:
    """`serie12` -> série com 12; `thr444` -> V=4, W=4 (2 trabalhadores); `proc444` -> V, R e L com 4 cada."""
    m = VARIANT_RE.match(label)
    if m is None:
        raise SystemExit(f"variante desconhecida: {label}")
    mode, digits, k0 = m.group(1), m.group(2) or "", bool(m.group(3))
    if mode == "serie":
        return {"label": label, "mode": "serial", "threads": int(digits or total), "k0": k0}
    nums = [int(c) for c in digits] if len(digits) == 3 else [4, 4, 4]
    return {"label": label, "mode": "threads" if mode == "thr" else "procs", "v": nums[0], "w": nums[1], "l": nums[2], "k0": k0}


def _decode(store: Any, meeting_id: int, offset_min: float, minutes: float) -> tuple[np.ndarray, np.ndarray]:
    t0 = round(offset_min * 60_000)
    t1 = t0 + round(minutes * 60_000)
    total = audio.meeting_ms(store, meeting_id)
    if total < t1:
        raise SystemExit(f"a reunião {meeting_id} tem {total / 60_000:.1f} min; o trecho pede até {t1 / 60_000:.1f}")
    return audio.decode_channel(store, meeting_id, "R", t0, t1), audio.decode_channel(store, meeting_id, "L", t0, t1)


def run(args: Any, report: Report, store: Any, db_dir: Path | None, language: str) -> None:
    if store is None or args.meeting is None:
        raise SystemExit("concurrency precisa de --meeting e do banco real")
    right, left = _decode(store, int(args.meeting), float(args.offset_min), float(args.minutes))
    tmp = Path(tempfile.mkdtemp(prefix="perf-conc-"))
    npy_r, npy_l = audio.save_npy(right, tmp / "r.npy"), audio.save_npy(left, tmp / "l.npy")
    variants = [parse_variant(v.strip(), int(args.torch_threads)) for v in str(args.variants).split(",") if v.strip()]
    common = {"npy_r": npy_r, "npy_l": npy_l, "db": db_dir, "language": language}
    walls: dict[str, list[float]] = {}
    base_words: dict[int, dict[str, Any]] = {}
    for run_idx, variant in interleaved(variants, args.runs):
        result = _run_variant(variant, common)
        words = result.pop("words", {})
        ref = base_words.setdefault(run_idx, words)
        result["vs_first"] = {k: _similar(ref.get(k), words.get(k)) for k in ("wr", "wl")} if ref is not words else None
        report.add("concurrency_run", variant=variant["label"], run=run_idx + 1, **result)
        if result.get("wall_s") is not None:
            walls.setdefault(variant["label"], []).append(float(result["wall_s"]))
    for p in (npy_r, npy_l):
        p.unlink(missing_ok=True)
    tmp.rmdir()
    best = {k: min(v) for k, v in walls.items()}
    base = best.get(variants[0]["label"])
    ratio = {k: round(v / base, 3) for k, v in best.items()} if base else {}
    report.finish(best_wall_s=best, ratio_to_first=ratio, meeting=int(args.meeting), offset_min=args.offset_min,
                  minutes=args.minutes, language=language)


def _similar(a: Any, b: Any) -> dict[str, Any] | None:
    """Semelhança de duas listas de palavras normalizadas (sem expor o texto)."""
    if a is None or b is None:
        return None
    from difflib import SequenceMatcher

    return {"ratio": round(SequenceMatcher(None, a, b, autojunk=False).ratio(), 4), "n_a": len(a), "n_b": len(b),
            "equal": a == b}


def _child_tail(task_args: list[str], common: dict[str, Any]) -> list[str]:
    tail = ["conc", "--npy-r", str(common["npy_r"]), "--npy-l", str(common["npy_l"]), "--language", common["language"], *task_args]
    if common["db"] is not None:
        tail += ["--db", str(common["db"])]
    return tail


def _run_variant(v: dict[str, Any], common: dict[str, Any]) -> dict[str, Any]:
    extra = QUIET | (KMP0 if v["k0"] else {})
    if v["mode"] == "procs":
        specs = [("diar", v["v"]), ("wr", v["w"]), ("wl", v["l"])]
        procs = [start_child(_child_tail(["--mode", "single", "--task", t, "--threads", str(n)], common),
                             child_env(n, extra), stdin=-1) for t, n in specs]
    elif v["mode"] == "serial":
        procs = [start_child(_child_tail(["--mode", "serial", "--threads", str(v["threads"])], common),
                             child_env(v["threads"], extra), stdin=-1)]
    else:
        total = v["v"] + 2 * v["w"]
        procs = [start_child(_child_tail(["--mode", "threads", "--tv", str(v["v"]), "--tw", str(v["w"])], common),
                             child_env(total, extra), stdin=-1)]
    return _gather(procs)


def _gather(procs: list[Any]) -> dict[str, Any]:
    """Espera todos dizerem `ready`, manda `go` a todos juntos e junta as linhas JSON (wall = fim mais tardio - início mais cedo)."""
    for p in procs:
        line = p.stdout.readline()
        if not line.startswith("ready"):
            for q in procs:
                q.kill()
            out, err = p.communicate()
            return {"error": "filho não ficou pronto", "detail": parse_child(line + out, err, p.returncode)}
    for p in procs:
        p.stdin.write("go\n")
        p.stdin.flush()
    results = []
    for p in procs:
        out, err = p.communicate()
        results.append(parse_child(out, err, p.returncode))
    errors = [r for r in results if "error" in r]
    if errors:
        return {"error": "filho falhou", "detail": errors[0]}
    tasks: dict[str, Any] = {}
    words: dict[str, Any] = {}
    for r in results:
        tasks.update(r["tasks"])
        words.update(r.get("words", {}))
    start = min(t["t0"] for t in tasks.values())
    end = max(t["t1"] for t in tasks.values())
    for t in tasks.values():
        t["wall_s"] = round(t.pop("t1") - t.pop("t0"), 2)
    return {"wall_s": round(end - start, 2), "tasks": tasks, "peak_rss_mb": [r.get("peak_rss_mb") for r in results],
            "load_s": [r.get("load_s") for r in results], "words": words}


# ---------------------------------------------------------------- filho
def child(args: Any) -> None:
    """(filho) Carrega o que a tarefa pede, imprime `ready`, espera `go` no stdin, mede e imprime uma linha JSON."""
    import sys

    from .common import emit_child, job_config, open_real, prepare_environment, read_token, real_db_dir
    from .models import import_torch

    store = open_real(real_db_dir(args.db))
    threads = args.threads or (args.tv + 2 * args.tw)
    config = job_config(store, threads)
    prepare_environment(config)
    token = read_token(store)
    if store is not None:
        store.close()
    torch, _ = import_torch(args.tv if args.mode == "threads" else args.threads)
    right, left = audio.load_npy(args.npy_r), audio.load_npy(args.npy_l)
    t_load = time.perf_counter()
    runners = _load_for(args, config, token)
    load_s = round(time.perf_counter() - t_load, 2)
    print("ready", flush=True)
    sys.stdin.readline()
    tasks, words = _execute(args, runners, right, left)
    emit_child(tasks=tasks, words=words, load_s=load_s, peak_rss_mb=rss_mb(peak=True), torch_threads=torch.get_num_threads())


def _load_for(args: Any, config: Any, token: str) -> dict[str, Any]:
    """Os modelos de cada tarefa: diarizador com as threads de V; Whisper com `num_workers` 2 no modo de threads."""
    from .models import diarizer, transcriber

    needs = TASKS if args.mode in ("serial", "threads") else (args.task,)
    out: dict[str, Any] = {}
    if "diar" in needs:
        out["diar"], _ = diarizer(token, args.tv if args.mode == "threads" else args.threads)
    if any(t in needs for t in ("wr", "wl")):
        w_threads = args.tw if args.mode == "threads" else args.threads
        if args.mode == "threads":                        # um modelo só, com 2 trabalhadores (R e L ao mesmo tempo)
            from faster_whisper import WhisperModel

            from listener.pipeline.models import whisper_dir
            from listener.pipeline.whisper import FasterWhisperTranscriber

            t = FasterWhisperTranscriber(whisper_dir(config), config.whisper_model, cpu_threads=w_threads)
            t._model = WhisperModel(str(whisper_dir(config)), device="cpu", compute_type="int8", cpu_threads=w_threads, num_workers=2)
        else:
            t, _ = transcriber(config, w_threads)
        out["whisper"] = t
    return out


def _task_fn(name: str, runners: dict[str, Any], right: np.ndarray, left: np.ndarray, language: str) -> Any:
    from .models import runner_prompt, window_words

    def fn() -> dict[str, Any]:
        if name == "diar":
            dw = runners["diar"].diarize(audio.audio_window(right, 0, "R"), min_speakers=None, max_speakers=None)
            return {"turns": len(dw.turns), "speakers": len({t.speaker for t in dw.turns}), "audio_s": round(len(right) / audio.SR, 1)}
        x, ch = (right, "R") if name == "wr" else (left, "L")
        tw = runners["whisper"].transcribe(audio.audio_window(x, 0, ch), language=language, initial_prompt=runner_prompt(True))
        words = [w[2].casefold().strip(".,!?;:") for w in window_words(tw)]
        return {"words_n": len(words), "speech_s": round(tw.speech_ms / 1000, 1), "audio_s": round(len(x) / audio.SR, 1),
                "_words": words}
    return fn


def _execute(args: Any, runners: dict[str, Any], right: np.ndarray, left: np.ndarray) -> tuple[dict[str, Any], dict[str, Any]]:
    names = TASKS if args.mode in ("serial", "threads") else (args.task,)
    results: dict[str, Any] = {}
    errors: list[BaseException] = []

    def timed(name: str) -> None:
        t0 = time.time()
        try:
            r = _task_fn(name, runners, right, left, args.language)()
        except BaseException as e:  # a sonda reporta qualquer falha da carga
            errors.append(e)
            return
        results[name] = r | {"t0": t0, "t1": time.time()}

    if args.mode == "threads":
        threads = [threading.Thread(target=timed, args=(n,), name=f"conc-{n}") for n in names]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    else:
        for n in names:
            timed(n)
    if errors:
        raise errors[0]
    words = {n: r.pop("_words") for n, r in results.items() if "_words" in r}
    for r in results.values():
        r["rtf"] = round((r["t1"] - r["t0"]) / max(0.1, r["audio_s"]), 4)
    return json.loads(json.dumps(results)), words
