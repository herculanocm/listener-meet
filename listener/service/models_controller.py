"""Teste do token Hugging Face (`--hf-check`) e preparo de modelos (`--live --prepare`) no serviço (Lote W1.4, sem Qt)."""
from __future__ import annotations

import json
import threading
from contextlib import suppress
from typing import TYPE_CHECKING, Any

from ..log import get_logger
from ..model import AppState

if TYPE_CHECKING:
    from ..platform.base import ChildProcess
    from .runtime import ServiceRuntime

log = get_logger("service.models")

LIVE, RAG = "live", "rag"
LIVE_SIZES_MB = {"small": 486, "base": 148}
HF_DEADLINE_S = 20.0
EXIT_WAIT_S = 10.0
USER_CANCELED = "download cancelado"
PREPARE_INTERRUPTED = "interrompido pela gravação: prepare de novo depois dela (continua de onde parou)"
HF_BADGES: dict[str, tuple[str, str]] = {
    "ok": ("Conectado", "success"),
    "gated": ("Falta aceitar os termos", "warning"),
    "invalid": ("Token inválido", "danger"),
    "network": ("Sem rede", "warning"),
    "offline": ("Sem rede", "warning"),
    "timeout": ("Sem resposta", "warning"),
    "unavailable": ("Teste indisponível", "neutral"),
    "error": ("Falhou", "danger"),
}


def _kill_proc(proc: ChildProcess | None) -> None:
    if proc is not None:
        with suppress(OSError):
            proc.kill()


class ModelsController:
    """Gerencia teste do token Hugging Face em filho e preparo de modelos com progresso SSE."""

    def __init__(self, runtime: ServiceRuntime, *, hf_deadline_s: float = HF_DEADLINE_S) -> None:
        self._rt = runtime
        self.hf_deadline_s = hf_deadline_s
        self._lock = threading.RLock()
        self._prep_proc: ChildProcess | None = None
        self._hf_proc: ChildProcess | None = None
        self._closed = False
        self._what = LIVE
        self._state: dict[str, Any] = {"state": "idle", "what": LIVE, "model": "", "status": "", "fraction": 0.0, "message": ""}
        self._error = ""
        self._done = False

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._prep_proc is not None

    def status(self) -> dict[str, Any]:
        from ..config.defaults import SPECS
        from ..live.client import is_fake, live_models_dir, required_models, whisper_model_dir
        from ..llm import local_embed
        from ..pipeline.hf_check import pyannote_ready

        mdir_raw = self._rt.store.get_setting("pipeline.models_dir")
        req = required_models(self._rt.store.get(SPECS["live.model"]))
        mdir = live_models_dir(mdir_raw)
        missing = [] if is_fake() else [m for m in req if not (whisper_model_dir(mdir, m) / "model.bin").exists()]
        loc_ok, loc_reason = local_embed.status(mdir_raw)
        py_ok = True if is_fake() else pyannote_ready(mdir)
        with self._lock:
            prep = dict(self._state)
        return {
            "live": {
                "ready": not missing, "missing": missing,
                "missing_size_mb": sum(LIVE_SIZES_MB.get(m, 0) for m in missing), "required": list(req),
                "status_text": ("faltam: " + ", ".join(missing)) if missing else ("prontos (" + " e ".join(req) + ")"),
            },
            "rag": {
                "ready": bool(loc_ok),
                "status_text": ("pronta (e5-small na pasta de modelos; sem custo e sem rede)" if loc_ok
                                else ("não baixada" if loc_reason == local_embed.NOT_DOWNLOADED else loc_reason)),
            },
            "pyannote": {"ready": bool(py_ok)},
            "prepare": prep,
        }

    def test_huggingface(self, token: str | None = None) -> dict[str, Any]:
        from ..config.defaults import HF_PROVIDER_ID
        from ..pipeline import hf_check
        from ..platform.common import process

        raw = token if token is not None else self._rt.store.settings.provider_key(HF_PROVIDER_ID)
        tok = str(raw or "").strip()
        if not tok:
            return self._hf_reply(hf_check.result(hf_check.Status.INVALID, hf_check.MISSING_TEXT))
        try:
            proc = self._rt.platform.spawn_child(process.hf_check_command(self._rt.store.base_dir), process.worker_env(1))
        except Exception as e:
            log.warning("teste HF: filho não iniciou (%s)", type(e).__name__)
            return self._hf_reply(hf_check.result(hf_check.Status.ERROR, f"não consegui iniciar o teste: {e}"))
        stdin, stdout = proc.stdin, proc.stdout
        if stdin is None or stdout is None:
            _kill_proc(proc)
            return self._hf_reply(hf_check.result(hf_check.Status.ERROR, "o teste não começou; tente de novo"))
        try:
            stdin.write((tok + "\n").encode("utf-8"))
            stdin.flush()
            stdin.close()
        except OSError as e:
            _kill_proc(proc)
            return self._hf_reply(hf_check.result(hf_check.Status.ERROR, f"o teste falhou ({type(e).__name__})"))

        with self._lock:
            self._hf_proc = proc
        box: list[dict[str, Any] | None] = []
        reader = threading.Thread(target=lambda: self._read_hf_line(proc, box), name="service-hf-check", daemon=True)
        reader.start()
        reader.join(timeout=self.hf_deadline_s)
        _kill_proc(proc)
        with self._lock:
            if self._hf_proc is proc:
                self._hf_proc = None
        if not box or box[0] is None:
            found = hf_check.result(hf_check.Status.TIMEOUT,
                                    "o teste passou de 20 s sem resposta do Hugging Face; tente de novo")
        else:
            found = box[0]
        log.info("teste HF concluído: %s (pid %s)", found.get("status"), proc.pid)
        return self._hf_reply(found)

    @staticmethod
    def _read_hf_line(proc: ChildProcess, box: list[dict[str, Any] | None]) -> None:
        stdout = proc.stdout
        msg: Any = None
        try:
            raw = stdout.readline() if stdout is not None else b""
            msg = json.loads(raw.decode("utf-8")) if raw.strip() else None
        except (OSError, ValueError):
            msg = None
        if not isinstance(msg, dict):
            code: int | None
            try:
                code = proc.wait(timeout=5.0)
            except Exception:
                _kill_proc(proc)
                code = None
            from ..pipeline import hf_check

            msg = hf_check.result(hf_check.Status.ERROR, f"o teste saiu sem resposta (código {code})")
        box.append(msg)

    @staticmethod
    def _hf_reply(found: dict[str, Any]) -> dict[str, Any]:
        from ..pipeline.hf_check import Status, describe

        st = str(found.get("status") or Status.ERROR)
        badge, tone = HF_BADGES.get(st, HF_BADGES[Status.ERROR])
        return {"ok": st == Status.OK, "status": st, "badge": badge, "tone": tone,
                "message": describe(found), "repo": str(found.get("repo") or "")}

    # ---------------------------------------------------------------- preparo (--live --prepare)
    def start_prepare(self, what: str = LIVE) -> dict[str, Any]:
        from ..platform.common import process

        target_what = str(what or LIVE).strip().lower()
        if target_what not in (LIVE, RAG):
            raise ValueError("informe 'live' ou 'rag'")
        with self._lock:
            if self._prep_proc is not None:
                return {"ok": False, "blocked": "running", **dict(self._state)}
            if self._rt.state != AppState.IDLE:
                return {"ok": False, "blocked": "recording", "message": "Pare a gravação antes de baixar modelos."}
            self._what, self._error, self._done = target_what, "", False
            try:
                proc = self._rt.platform.spawn_child(process.live_prepare_command(self._rt.store.base_dir, target_what),
                                                     process.live_env(1))
            except Exception as e:
                state = self._set_state_locked({"state": "error", "message": f"não consegui iniciar: {e}"})
                return {"ok": False, **state}
            if proc.stdout is None:
                _kill_proc(proc)
                state = self._set_state_locked({"state": "error", "message": "o processo de preparo nasceu sem saída"})
                return {"ok": False, **state}
            if proc.stdin is not None:
                with suppress(Exception):
                    proc.stdin.close()
            self._prep_proc = proc
            state = self._set_state_locked({"state": "running", "model": "", "status": "iniciando…", "fraction": 0.0, "message": ""})
        self._rt.bus.publish("models.prepare", state)
        threading.Thread(target=self._read_prepare, args=(proc,), name="service-models-prepare", daemon=True).start()
        return {"ok": True, **state}

    def _read_prepare(self, proc: ChildProcess) -> None:
        from ..live.protocol import decode_line

        stdout = proc.stdout
        try:
            while stdout is not None:
                raw = stdout.readline()
                if not raw:
                    break
                try:
                    msg = decode_line(raw)
                except ValueError:
                    continue
                self._apply_prepare_msg(proc, msg)
        except (OSError, ValueError):
            pass
        code: int | None
        try:
            code = proc.wait(timeout=EXIT_WAIT_S)
        except Exception:
            _kill_proc(proc)
            code = None
        self._finish_prepare(proc, code)

    def _apply_prepare_msg(self, proc: ChildProcess, msg: dict[str, Any]) -> None:
        snap: dict[str, Any] | None = None
        with self._lock:
            if self._closed or self._prep_proc is not proc:
                return
            kind = msg.get("type")
            if kind == "progress":
                snap = self._set_state_locked({
                    "state": "running", "model": str(msg.get("model") or ""),
                    "status": str(msg.get("status") or ""), "fraction": float(msg.get("fraction") or 0.0), "message": "",
                })
            elif kind == "error":
                self._error = f"{msg.get('model') or ''}: {msg.get('message') or 'falhou'}".strip(": ")
            elif kind == "done":
                self._done = True
        if snap is not None:
            self._rt.bus.publish("models.prepare", snap)

    def _finish_prepare(self, proc: ChildProcess, code: int | None) -> None:
        toast: dict[str, Any] | None = None
        with self._lock:
            if self._closed or self._prep_proc is not proc:
                return
            self._prep_proc = None
            if code == 0 and self._done:
                snap = self._set_state_locked({"state": "done", "model": "", "status": "concluído", "fraction": 1.0, "message": ""})
                toast = {"kind": "ready", "text": "Modelos preparados com sucesso."}
            else:
                msg = self._error or f"o preparo saiu com código {code}"
                snap = self._set_state_locked({"state": "error", "message": msg})
                toast = {"kind": "error", "text": msg}
        self._rt.bus.publish("models.prepare", snap)
        if toast is not None:
            self._rt.bus.publish("toast", toast)

    def cancel_prepare(self, reason: str = USER_CANCELED) -> dict[str, Any]:
        with self._lock:
            proc, self._prep_proc = self._prep_proc, None
            if proc is None:
                return {"ok": False, **dict(self._state)}
            _kill_proc(proc)
            snap = self._set_state_locked({"state": "error", "message": reason})
        self._rt.bus.publish("models.prepare", snap)
        return {"ok": True, **snap}

    def _set_state_locked(self, fields: dict[str, Any]) -> dict[str, Any]:
        self._state = {**fields, "what": self._what}
        return dict(self._state)

    def shutdown(self) -> None:
        with self._lock:
            self._closed = True
            prep, self._prep_proc = self._prep_proc, None
            hf, self._hf_proc = self._hf_proc, None
        _kill_proc(prep)
        _kill_proc(hf)
