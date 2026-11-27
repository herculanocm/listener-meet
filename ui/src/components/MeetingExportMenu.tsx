import { useEffect, useState } from "react";
import { AlertTriangle, ChevronDown, Download, Film, FileText, Music, X } from "lucide-react";
import { api, authMediaUrl, subscribeEvents } from "../api/client";
import type { ExportOptions, ExportProgressState } from "../api/types";
import { Button } from "./Primitives";

function triggerDownloadUrl(url: string, filename: string) {
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
}

export function MeetingExportMenu({
  meetingId,
  onOpenReview,
  onFlash,
}: {
  meetingId: number;
  onOpenReview: () => void;
  onFlash: (msg: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [opts, setOpts] = useState<ExportOptions | null>(null);
  const [job, setJob] = useState<ExportProgressState | null>(null);
  const [preferLlm, setPreferLlm] = useState(true);
  const [withTrack, setWithTrack] = useState(true);
  const [withScreen, setWithScreen] = useState(true);

  const loadOptions = () => {
    api.get<ExportOptions>(`/api/meetings/${meetingId}/export-options`).then((res) => {
      setOpts(res);
      setJob(res.active_export?.meeting_id === meetingId ? res.active_export : null);
    }).catch(() => {});
  };

  useEffect(() => {
    loadOptions();
    let unsub: (() => void) | null = null;
    subscribeEvents((name, data) => {
      if (name !== "export.progress") return;
      const ev = data as unknown as ExportProgressState;
      if (ev.meeting_id !== meetingId) return;
      setJob(ev);
      if (ev.state === "done") {
        authMediaUrl(ev.download_url).then((url) => triggerDownloadUrl(url, ev.filename)).catch(() => {});
        onFlash(`Exportado: ${ev.filename}`);
      } else if (ev.state === "error" || ev.state === "cancelled") {
        onFlash(ev.message || "Exportação encerrada");
      }
    }).then((fn) => {
      unsub = fn;
    });
    return () => unsub?.();
  }, [meetingId]);

  const exportDoc = async (format: "md" | "minutes_md" | "transcript_txt" | "docx") => {
    setOpen(false);
    try {
      const res = await api.post<{ filename: string; mime: string; content?: string; content_b64?: string }>(
        `/api/meetings/${meetingId}/export`,
        { format },
      );
      const bytes = res.content_b64
        ? Uint8Array.from(atob(res.content_b64), (c) => c.charCodeAt(0))
        : (res.content ?? "");
      const blob = new Blob([bytes], { type: res.mime });
      const url = URL.createObjectURL(blob);
      triggerDownloadUrl(url, res.filename);
      URL.revokeObjectURL(url);
      onFlash(`Exportado: ${res.filename}`);
    } catch (e) {
      onFlash(e instanceof Error ? e.message : "Falha ao exportar");
    }
  };

  const startMedia = async (kind: "audio" | "video", format?: string) => {
    setOpen(false);
    try {
      const res = await api.post<{ ok: boolean; blocked?: string; message?: string } & Partial<ExportProgressState>>(
        `/api/meetings/${meetingId}/export-media`,
        kind === "audio"
          ? { kind, format }
          : { kind, format: "mp4", prefer_llm: preferLlm, with_text_track: withTrack, with_screen: withScreen },
      );
      if (!res.ok) {
        onFlash(res.message || "Exportação bloqueada");
        if (res.blocked === "pending_voices") onOpenReview();
        return;
      }
      if (res.export_id) setJob(res as ExportProgressState);
    } catch (e) {
      onFlash(e instanceof Error ? e.message : "Falha ao iniciar exportação");
    }
  };

  const running = job?.state === "running";

  return (
    <div className="relative flex items-center gap-2">
      {running && job && (
        <div className="flex items-center gap-2 rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] px-2.5 py-1 text-xs">
          <span className="tabular-nums text-[var(--text)]">
            {job.stage === "wait" ? "Aguardando gravação…" : `${job.kind === "video" ? "Vídeo" : "Áudio"} · ${job.percent}%`}
          </span>
          <button
            type="button"
            onClick={() => api.post(`/api/exports/${job.export_id}/cancel`).catch(() => {})}
            className="text-[var(--text-muted)] hover:text-[var(--danger)] cursor-pointer"
            title="Cancelar exportação"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      <Button size="sm" onClick={() => { if (!open) loadOptions(); setOpen((v) => !v); }}>
        <Download className="h-3.5 w-3.5" /> Exportar <ChevronDown className="h-3.5 w-3.5" />
      </Button>

      {open && (
        <div className="absolute right-0 top-10 z-40 w-72 rounded-xl border border-[var(--border-strong)] bg-[var(--bg-elevated)] p-2 shadow-[var(--shadow-md)] text-xs space-y-2">
          <div className="space-y-0.5">
            <div className="px-2 py-1 text-[10px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">Documentos</div>
            <button type="button" onClick={() => exportDoc("md")}
                    className="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 hover:bg-[var(--bg-hover)] cursor-pointer">
              <FileText className="h-3.5 w-3.5" /> Reunião completa (.md)
            </button>
            <button type="button" disabled={opts ? !opts.docx_available : false} onClick={() => exportDoc("docx")}
                    className="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 hover:bg-[var(--bg-hover)] disabled:opacity-40 cursor-pointer">
              <FileText className="h-3.5 w-3.5" /> Word (.docx)
            </button>
            <button type="button" onClick={() => exportDoc("minutes_md")}
                    className="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 hover:bg-[var(--bg-hover)] cursor-pointer">
              <FileText className="h-3.5 w-3.5" /> Apenas ata (.md)
            </button>
            <button type="button" onClick={() => exportDoc("transcript_txt")}
                    className="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 hover:bg-[var(--bg-hover)] cursor-pointer">
              <FileText className="h-3.5 w-3.5" /> Transcrição (.txt)
            </button>
          </div>

          {opts && (
            <div className="border-t border-[var(--border)] pt-1.5 space-y-1">
              <div className="px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">Áudio</div>
              <div className="flex flex-wrap gap-1 px-2">
                {opts.audio_formats.map((f) => (
                  <Button key={f.key} size="sm" disabled={!opts.has_audio || running} onClick={() => startMedia("audio", f.key)}>
                    <Music className="h-3 w-3" /> {f.key.toUpperCase()}
                  </Button>
                ))}
              </div>
            </div>
          )}

          {opts && (
            <div className="border-t border-[var(--border)] pt-1.5 space-y-1.5 px-2 pb-1">
              <div className="py-0.5 text-[10px] font-semibold uppercase tracking-wider text-[var(--text-muted)]">Vídeo MP4</div>
              {opts.blocking_voices > 0 ? (
                <div className="rounded-lg bg-[var(--warning-bg)] p-2 text-[var(--warning)] space-y-1.5">
                  <div className="flex items-start gap-1.5">
                    <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                    <span>{opts.blocking_voices} voz(es) sem nome falam no vídeo. Revise antes de exportar.</span>
                  </div>
                  <Button size="sm" variant="primary" className="w-full justify-center" onClick={() => { setOpen(false); onOpenReview(); }}>
                    Revisar vozes
                  </Button>
                </div>
              ) : (
                <div className="space-y-1">
                  {opts.has_revised && (
                    <label className="flex items-center gap-2 cursor-pointer">
                      <input type="checkbox" checked={preferLlm} onChange={(e) => setPreferLlm(e.target.checked)} />
                      <span>Usar legenda revisada pela IA</span>
                    </label>
                  )}
                  <label className="flex items-center gap-2 cursor-pointer">
                    <input type="checkbox" checked={withTrack} onChange={(e) => setWithTrack(e.target.checked)} />
                    <span>Faixa de texto (mov_text)</span>
                  </label>
                  {opts.has_screen && (
                    <label className="flex items-center gap-2 cursor-pointer">
                      <input type="checkbox" checked={withScreen} onChange={(e) => setWithScreen(e.target.checked)} />
                      <span>Incluir tela gravada (1920×1080)</span>
                    </label>
                  )}
                  <Button
                    size="sm"
                    variant="primary"
                    className="mt-1 w-full justify-center"
                    disabled={!opts.video_available || !opts.has_audio || opts.reprocessing || running}
                    onClick={() => startMedia("video", "mp4")}
                  >
                    <Film className="h-3.5 w-3.5" /> Gerar vídeo (.mp4)
                  </Button>
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
