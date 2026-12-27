"""Exportações (.md, .docx, MP3/FLAC/WAV e MP4 com legendas/tela gravada) no serviço local (Lote W1.4, sem Qt)."""
from __future__ import annotations

import base64
import shutil
import tempfile
import threading
import uuid
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..log import get_logger
from ..model import AppState, MeetingStatus

if TYPE_CHECKING:
    from .runtime import ServiceRuntime

log = get_logger("service.exports")

AUDIO, VIDEO = "audio", "video"
PEAK_SHARE = {AUDIO: 0.30, VIDEO: 0.05}
MIMES = {
    "mp3": "audio/mpeg", "flac": "audio/flac", "wav": "audio/wav", "mp4": "video/mp4",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}
NO_AUDIO = "Esta reunião não tem áudio gravado."
RECORDING_MSG = "A reunião ainda está gravando: exporte depois de parar."
NO_SPEECH = "Esta reunião ainda não tem transcrição: o vídeo sai depois do processamento."


@dataclass(slots=True)
class _ExportJob:
    export_id: str
    meeting_id: int
    kind: str
    fmt: str
    filename: str
    mime: str
    target: Path
    managed_dir: Path | None
    cancel_ev: threading.Event
    state: str = "running"
    stage: str = "peak"
    percent: int = 0
    message: str = ""

    def snapshot(self) -> dict[str, Any]:
        return {
            "export_id": self.export_id, "meeting_id": self.meeting_id, "kind": self.kind,
            "format": self.fmt, "state": self.state, "stage": self.stage, "percent": self.percent,
            "filename": self.filename, "download_url": f"/api/exports/{self.export_id}/download",
            "message": self.message,
        }


class ExportController:
    """Exportações síncronas (.md/.docx/.txt) e assíncronas com progresso SSE (áudio e vídeo MP4)."""

    def __init__(self, runtime: ServiceRuntime) -> None:
        self._rt = runtime
        self._lock = threading.RLock()
        self._active: _ExportJob | None = None
        self._jobs: dict[str, _ExportJob] = {}
        self._thread: threading.Thread | None = None

    def options(self, meeting_id: int) -> dict[str, Any]:
        from ..media.audio import available_formats, plan_audio
        from ..media.guards import blocking_voices, missing_audio, reprocessing
        from ..media.video import video_available
        from ..pipeline import review
        from ..rag import docx_export

        m = self._rt.store.get_meeting(meeting_id)
        if m is None:
            raise KeyError(f"reunião {meeting_id} não encontrada")
        plan = plan_audio(self._rt.store, meeting_id)
        rows = review.transcript_rows(self._rt.store, meeting_id)
        return {
            "meeting_id": meeting_id,
            "docx_available": bool(docx_export.docx_available()),
            "video_available": bool(video_available()),
            "audio_formats": [{"key": f.key, "label": f.label, "ext": f.ext} for f in available_formats()],
            "has_audio": plan is not None and plan.frames > 0 and missing_audio(self._rt.store, meeting_id) is None,
            "has_screen": bool(m.get("screen_file")) and bool(self._rt.store.screen.list_chunks(meeting_id)),
            "has_revised": any(r.text_llm for r in rows),
            "blocking_voices": blocking_voices(self._rt.store, meeting_id),
            "reprocessing": reprocessing(self._rt.store, meeting_id),
            "active_export": self.active_snapshot(),
        }

    def export_document(self, meeting_id: int, body: dict[str, Any]) -> dict[str, Any]:
        from ..rag import docx_export
        from ..rag import export as rag_export
        from ..store import minutes_checks

        fmt = str(body.get("format") or "md").lower()
        with self._rt.store.core.snapshot():
            guarded = fmt in ("md", "minutes_md", "docx") and "review_version" in body
            if guarded and minutes_checks.inspect_minutes(self._rt.store, meeting_id)["version"] != body["review_version"]:
                raise ValueError(minutes_checks.CONFLICT)
            data = rag_export.gather(self._rt.store, meeting_id)
        if data is None:
            raise KeyError(f"reunião {meeting_id} não encontrada")
        if fmt == "md":
            return {"filename": rag_export.default_filename(data, ".md"), "mime": "text/markdown; charset=utf-8",
                    "content": rag_export.meeting_markdown(data)}
        if fmt == "minutes_md":
            return {"filename": rag_export.default_filename(data, ".md"), "mime": "text/markdown; charset=utf-8",
                    "content": data.minutes_md}
        if fmt == "transcript_txt":
            lines = [f"[{r.t_ms // 60000:02d}:{(r.t_ms // 1000) % 60:02d}] {r.speaker}: {r.text}" for r in data.transcript]
            return {"filename": rag_export.default_filename(data, ".txt"), "mime": "text/plain; charset=utf-8",
                    "content": "\n".join(lines)}
        if fmt == "docx":
            if not docx_export.docx_available():
                raise ValueError("Exportação .docx indisponível: instale python-docx.")
            raw = docx_export.meeting_docx(data)
            return {"filename": rag_export.default_filename(data, ".docx"), "mime": MIMES["docx"],
                    "content_b64": base64.b64encode(raw).decode("ascii")}
        raise ValueError(f"formato de exportação não suportado: {fmt}")

    def active_snapshot(self) -> dict[str, Any] | None:
        with self._lock:
            return self._active.snapshot() if self._active is not None else None

    def start_media_export(self, meeting_id: int, body: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            if self._active is not None and self._active.state == "running":
                return {"ok": False, "blocked": "busy", "message": "Outra exportação de mídia já está em andamento."}
            prepared = self._prepare_media(meeting_id, body)
            if isinstance(prepared, dict):
                return prepared
            job, plan, make = prepared
            self._cleanup_old_locked(keep=job.export_id)
            self._active, self._jobs[job.export_id] = job, job
            self._thread = threading.Thread(target=self._run_worker, args=(job, plan, make),
                                            name=f"service-export-{job.export_id}", daemon=True)
            self._thread.start()
            snap = job.snapshot()
        self._rt.bus.publish("export.progress", snap)
        return {"ok": True, **snap}

    def _prepare_media(self, meeting_id: int, body: dict[str, Any]) -> dict[str, Any] | tuple[_ExportJob, Any, Any]:
        from ..media.audio import available_formats, plan_audio, write_audio
        from ..media.guards import missing_audio

        kind = str(body.get("kind") or AUDIO).lower()
        fmt_key = str(body.get("format") or ("mp4" if kind == VIDEO else "mp3")).lower()
        if kind not in (AUDIO, VIDEO):
            raise ValueError(f"tipo de exportação inválido: {kind}")
        m = self._rt.store.get_meeting(meeting_id)
        if m is None:
            raise KeyError(f"reunião {meeting_id} não encontrada")
        if m.get("status") in (MeetingStatus.RECORDING, MeetingStatus.PAUSED):
            return {"ok": False, "blocked": "recording", "message": RECORDING_MSG}
        if (prob := missing_audio(self._rt.store, meeting_id)) is not None:
            return {"ok": False, "blocked": "missing_audio", "message": prob}
        plan = plan_audio(self._rt.store, meeting_id)
        if plan is None or plan.frames <= 0:
            return {"ok": False, "blocked": "no_audio", "message": NO_AUDIO}
        if kind == AUDIO:
            chosen = next((f for f in available_formats() if f.key == fmt_key), None)
            if chosen is None:
                raise ValueError(f"formato de áudio indisponível: {fmt_key}")
            ext, extra = chosen.ext, 0
            make_fn = lambda tgt: (lambda tick: (write_audio(self._rt.store, plan, tgt, chosen, tick), 0, 0))  # noqa: E731
        else:
            spec = self._prepare_video_spec(meeting_id, m, plan, body)
            if "blocked" in spec:
                return spec
            ext, fmt_key, extra, make_fn = ".mp4", "mp4", int(spec["extra_bytes"]), spec["make_fn"]
        return self._alloc_job(meeting_id, m, plan, kind, fmt_key, ext, extra, body, make_fn)

    def _alloc_job(self, meeting_id: int, m: Mapping[str, Any], plan: Any, kind: str, fmt_key: str, ext: str, extra: int,
                   body: dict[str, Any], make_fn: Any) -> dict[str, Any] | tuple[_ExportJob, Any, Any]:
        from ..media.job import estimate_bytes, held_by_another, space_problem
        from ..rag import export as rag_export

        exp_data = rag_export.ExportMeeting(meeting_id, str(m.get("title") or m.get("title_llm") or ""),
                                            str(m.get("started_at") or ""), m.get("duration_ms"))
        filename = rag_export.default_filename(exp_data, ext)
        export_id = uuid.uuid4().hex[:12]
        raw_target = str(body.get("target_path") or "").strip()
        managed = None if raw_target else Path(tempfile.mkdtemp(prefix=f"listener-exp-{export_id}-"))
        target = Path(raw_target) if raw_target else (managed / filename)  # type: ignore[operator]
        if held_by_another(target):
            self._remove_dir(managed)
            return {"ok": False, "blocked": "target", "message": "O arquivo de destino está aberto em outro programa."}
        if (sp := space_problem(target, estimate_bytes(kind == VIDEO, fmt_key, plan) + extra)) is not None:
            self._remove_dir(managed)
            return {"ok": False, "blocked": "target", "message": sp}
        job = _ExportJob(export_id, meeting_id, kind, fmt_key, filename, MIMES.get(fmt_key, "application/octet-stream"),
                         target, managed, threading.Event())
        return job, plan, make_fn(target)

    def _prepare_video_spec(self, meeting_id: int, m: Mapping[str, Any], plan: Any, body: dict[str, Any]) -> dict[str, Any]:
        from ..media.cues import build_cues, screens, text_track
        from ..media.guards import blocked_text, blocking_voices, reprocessing, speeches_for
        from ..media.pil_frames import PilFrameRenderer, PilScreenVideoJob
        from ..media.video import video_available, write_video
        from ..rag import export as rag_export

        if not video_available():
            return {"ok": False, "blocked": "unavailable", "message": "Exportação de vídeo indisponível (PyAV ausente)."}
        if reprocessing(self._rt.store, meeting_id):
            return {"ok": False, "blocked": "reprocessing", "message": "A reunião está sendo reprocessada."}
        if (n := blocking_voices(self._rt.store, meeting_id)) > 0:
            return {"ok": False, "blocked": "pending_voices", "pending_voices": n, "message": blocked_text(n)}
        speeches = speeches_for(self._rt.store, meeting_id, bool(body.get("prefer_llm", True)))
        if not speeches:
            return {"ok": False, "blocked": "no_speech", "message": NO_SPEECH}
        cues = build_cues(speeches, plan.pauses, plan.duration_ms)
        timeline = screens(cues, plan.duration_ms)
        heading = str(m.get("title") or m.get("title_llm") or f"Reunião {meeting_id}")
        date_str = rag_export.fmt_date(m.get("started_at"))
        captions = text_track(cues, plan.duration_ms) if bool(body.get("with_text_track", True)) else ()
        screen_chunks = self._rt.store.screen.list_chunks(meeting_id) if bool(body.get("with_screen", True)) else []
        store = self._rt.store
        if screen_chunks:
            scr_job = PilScreenVideoJob(store, plan, heading, date_str, cues)

            def make_screen(tgt: Path) -> Any:
                def run(tick: Any) -> tuple[Path, int, int]:
                    out, frames = scr_job.write(tgt, tick, timeline, captions)
                    return out, len(cues), frames
                return run

            return {"extra_bytes": sum(int(c["bytes"]) for c in screen_chunks) * 2, "make_fn": make_screen}

        renderer = PilFrameRenderer(heading, date_str, cues)

        def make_plain(tgt: Path) -> Any:
            def run(tick: Any) -> tuple[Path, int, int]:
                out, frames = write_video(store, plan, timeline, renderer.render, tgt, tick,
                                          (renderer.width, renderer.height), captions)
                return out, len(cues), frames
            return run

        return {"extra_bytes": 0, "make_fn": make_plain}

    def _run_worker(self, job: _ExportJob, plan: Any, make: Any) -> None:
        from ..media.audio import PEAK
        from ..media.guards import missing_audio
        from ..media.job import CANCELLED, JobFailure, progress_tick, run_job

        try:
            def on_progress(step_info: Any) -> None:
                stage, raw_pct = step_info if isinstance(step_info, tuple) else ("", 0)
                share = PEAK_SHARE.get(job.kind, 0.1)
                pct = int(raw_pct * share) if stage == PEAK else int(share * 100 + raw_pct * (1 - share))
                with self._lock:
                    if job.cancel_ev.is_set() or job.state != "running":
                        return
                    job.stage, job.percent = str(stage), pct
                    snap = job.snapshot()
                self._rt.bus.publish("export.progress", snap)

            tick = progress_tick(job.cancel_ev.is_set, on_progress, lambda: self._rt.state != AppState.IDLE)
            log.info("reunião %s: iniciando exportação %s (%s)", job.meeting_id, job.kind, job.fmt)
            res = run_job(job.kind, job.fmt, job.meeting_id, job.target, make,
                          lambda: missing_audio(self._rt.store, job.meeting_id), tick, plan.duration_ms / 1000)
            self._finish_job(job, res, CANCELLED, JobFailure)
        finally:
            self._rt.store.close_thread()

    def _finish_job(self, job: _ExportJob, res: Any, cancelled_sentinel: Any, failure_cls: type[Any]) -> None:
        toast: dict[str, Any] | None = None
        with self._lock:
            if isinstance(res, Path):
                job.state, job.percent, job.stage = "done", 100, "done"
                toast = {"kind": "ready", "text": f"Exportação pronta ({job.fmt.upper()})."}
            elif res == cancelled_sentinel:
                job.state, job.message = "cancelled", str(res.notice)
                self._remove_dir(job.managed_dir)
            elif isinstance(res, failure_cls):
                job.state = "error"
                job.message = str(res.dialog or res.notice or "Falha ao exportar.")
                self._remove_dir(job.managed_dir)
                toast = {"kind": "error", "text": f"Exportação {job.fmt.upper()} falhou."}
            snap = job.snapshot()
        self._rt.bus.publish("export.progress", snap)
        if toast is not None:
            self._rt.bus.publish("toast", toast)

    def cancel(self, export_id: str) -> dict[str, Any]:
        with self._lock:
            job = self._jobs.get(export_id)
            if job is None:
                raise KeyError("exportação não encontrada")
            job.cancel_ev.set()
            return job.snapshot()

    def download(self, export_id: str) -> tuple[str, bytes, str]:
        with self._lock:
            job = self._jobs.get(export_id)
            if job is None:
                raise KeyError("exportação não encontrada")
            if job.state != "done" or not job.target.is_file():
                raise ValueError("o arquivo exportado ainda não está pronto")
            return job.mime, job.target.read_bytes(), job.filename

    def _cleanup_old_locked(self, keep: str = "") -> None:
        for eid, old in list(self._jobs.items()):
            if eid != keep and old.state != "running":
                self._remove_dir(old.managed_dir)
                self._jobs.pop(eid, None)

    @staticmethod
    def _remove_dir(folder: Path | None) -> None:
        if folder is not None:
            with suppress(OSError):
                shutil.rmtree(folder, ignore_errors=True)

    def shutdown(self) -> None:
        with self._lock:
            t, active = self._thread, self._active
            if active is not None:
                active.cancel_ev.set()
        if t is not None and t.is_alive():
            t.join(timeout=2.0)
        with self._lock:
            self._cleanup_old_locked()
            self._active = None
