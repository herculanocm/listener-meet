import { useCallback, useEffect, useRef, useState } from "react";
import { AlertTriangle, ChevronDown, Download, Film, FileText, Music, X } from "lucide-react";
import { api, authMediaUrl, subscribeEvents } from "../api/client";
import type { ExportOptions, ExportProgressState } from "../api/types";
import { classifyMeetingsChanged } from "../lib/meetingEvents";
import { checksPath, type Checks } from "./MinutesChecks";
import { MinutesExportReview } from "./MinutesExportReview";
import { plural } from "../lib/format";
import { Button, InlineError } from "./Primitives";

function triggerDownloadUrl(url: string, filename: string) {
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
}

function DocExportSection({ docxAvailable, onExportDoc }: {
  docxAvailable: boolean; onExportDoc: (format: "md" | "minutes_md" | "transcript_txt" | "docx") => void;
}) {
  const itemCls = "flex w-full items-center gap-2 rounded-[4px] px-2 py-1.5 hover:bg-[var(--bg-hover)] cursor-pointer";
  return (
    <div className="space-y-0.5">
      <div className="px-2 py-1 text-xs font-semibold uppercase tracking-wider text-[var(--text-muted)]">Documentos</div>
      <button type="button" onClick={() => onExportDoc("md")} className={itemCls}><FileText className="h-4 w-4" /> Reunião completa (.md)</button>
      <button type="button" disabled={!docxAvailable} onClick={() => onExportDoc("docx")} className={`${itemCls} disabled:opacity-40`}><FileText className="h-4 w-4" /> Word (.docx)</button>
      <button type="button" onClick={() => onExportDoc("minutes_md")} className={itemCls}><FileText className="h-4 w-4" /> Apenas ata (.md)</button>
      <button type="button" onClick={() => onExportDoc("transcript_txt")} className={itemCls}><FileText className="h-4 w-4" /> Transcrição (.txt)</button>
    </div>
  );
}

interface VideoSectionProps {
  opts: ExportOptions; running: boolean; preferLlm: boolean; withTrack: boolean; withScreen: boolean;
  onPreferLlmChange: (v: boolean) => void; onWithTrackChange: (v: boolean) => void; onWithScreenChange: (v: boolean) => void;
  onStartVideo: () => void; onOpenReview: () => void;
}

function VideoExportSection(p: VideoSectionProps) {
  return (
    <div className="space-y-1.5 border-t border-[var(--border)] px-2 pt-1.5 pb-1">
      <div className="py-0.5 text-xs font-semibold uppercase tracking-wider text-[var(--text-muted)]">Vídeo MP4</div>
      {p.opts.blocking_voices > 0 ? (
        <div className="space-y-1.5 rounded-[8px] bg-[var(--warning-bg)] p-2 text-[var(--warning)]">
          <div className="flex items-start gap-1.5">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
            <span>{plural(p.opts.blocking_voices, "voz sem nome", "vozes sem nome")} {p.opts.blocking_voices === 1 ? "fala" : "falam"} no vídeo. Revise antes de exportar.</span>
          </div>
          <Button size="sm" variant="primary" className="w-full justify-center" onClick={p.onOpenReview}>Revisar vozes</Button>
        </div>
      ) : (
        <div className="space-y-1">
          {p.opts.has_revised && (
            <label className="flex items-center gap-2 cursor-pointer">
              <input type="checkbox" checked={p.preferLlm} onChange={(e) => p.onPreferLlmChange(e.target.checked)} />
              <span>Usar legenda revisada pela IA</span>
            </label>
          )}
          <label className="flex items-center gap-2 cursor-pointer">
            <input type="checkbox" checked={p.withTrack} onChange={(e) => p.onWithTrackChange(e.target.checked)} />
            <span>Faixa de texto (mov_text)</span>
          </label>
          {p.opts.has_screen && (
            <label className="flex items-center gap-2 cursor-pointer">
              <input type="checkbox" checked={p.withScreen} onChange={(e) => p.onWithScreenChange(e.target.checked)} />
              <span>Incluir tela gravada (1920×1080)</span>
            </label>
          )}
          <Button size="sm" variant="primary" className="mt-1 w-full justify-center"
            disabled={!p.opts.video_available || !p.opts.has_audio || p.opts.reprocessing || p.running} onClick={p.onStartVideo}>
            <Film className="h-4 w-4" /> Gerar vídeo (.mp4)
          </Button>
        </div>
      )}
    </div>
  );
}

function useExportState(meetingId: number, onFlash: (msg: string) => void) {
  const [opts, setOpts] = useState<ExportOptions | null>(null);
  const [optsErr, setOptsErr] = useState("");
  const [job, setJob] = useState<ExportProgressState | null>(null);
  const onFlashRef = useRef(onFlash);
  onFlashRef.current = onFlash;

  const loadOptions = useCallback(() => {
    setOptsErr("");
    api.get<ExportOptions>(`/api/meetings/${meetingId}/export-options`).then((res) => {
      setOpts(res);
      setJob(res.active_export?.meeting_id === meetingId ? res.active_export : null);
    }).catch((e) => setOptsErr(e instanceof Error ? e.message : "Falha ao carregar opções"));
  }, [meetingId]);

  useEffect(() => {
    loadOptions();
    let unsub: (() => void) | null = null;
    void subscribeEvents((name, data) => {
      if (name === "meetings.changed") {
        if (classifyMeetingsChanged(meetingId, data) === "changed") loadOptions();
        return;
      }
      if (name === "people.changed" || name === "resync") {
        loadOptions();
        return;
      }
      if (name !== "export.progress") return;
      const ev = data as unknown as ExportProgressState;
      if (ev.meeting_id !== meetingId) return;
      setJob(ev);
      if (ev.state === "done") {
        authMediaUrl(ev.download_url).then((url) => triggerDownloadUrl(url, ev.filename))
          .catch((e) => onFlashRef.current(e instanceof Error ? e.message : "Falha ao baixar exportação"));
        onFlashRef.current(`Exportado: ${ev.filename}`);
      } else if (ev.state === "error" || ev.state === "cancelled") {
        onFlashRef.current(ev.message || "Exportação encerrada");
      }
    }).then((fn) => { unsub = fn; });
    return () => unsub?.();
  }, [loadOptions, meetingId]);

  return { opts, optsErr, job, setJob, loadOptions };
}

function ExportRunningPill({ job, onCancel }: { job: ExportProgressState; onCancel: () => void }) {
  return (
    <div className="flex items-center gap-2 rounded-[4px] border border-[var(--stroke-card)] bg-[var(--bg-app)] px-2.5 py-1 text-xs">
      <span className="tabular-nums text-[var(--text)]">{job.stage === "wait" ? "Aguardando gravação…" : `${job.kind === "video" ? "Vídeo" : "Áudio"} · ${job.percent}%`}</span>
      <button type="button" title="Cancelar exportação" className="text-[var(--text-muted)] hover:text-[var(--danger-text)] cursor-pointer" onClick={onCancel}>
        <X className="h-4 w-4" />
      </button>
    </div>
  );
}

type DocFormat = "md" | "minutes_md" | "transcript_txt" | "docx";

async function runDocExport(meetingId: number, format: DocFormat, version?: string): Promise<string> {
  const res = await api.post<{ filename: string; mime: string; content?: string; content_b64?: string }>(`/api/meetings/${meetingId}/export`, { format, review_version: version });
  const bytes = res.content_b64 ? Uint8Array.from(atob(res.content_b64), (c) => c.charCodeAt(0)) : (res.content ?? "");
  const url = URL.createObjectURL(new Blob([bytes], { type: res.mime }));
  triggerDownloadUrl(url, res.filename);
  URL.revokeObjectURL(url);
  return `Exportado: ${res.filename}`;
}

interface MeetingExportMenuProps {
  editing: boolean;
  onReviewMinutes: () => void;
  meetingId: number;
  onOpenReview: () => void;
  onFlash: (msg: string) => void;
}

function useDocumentExport({ meetingId, editing, onFlash, onReviewMinutes }: MeetingExportMenuProps) {
  const [preview, setPreview] = useState<{ format: DocFormat; report: Checks | null }>();
  const [busy, setBusy] = useState(false);
  const ctrl = useRef<AbortController | null>(null);
  useEffect(() => () => ctrl.current?.abort(), []);
  const download = async (format: DocFormat, version?: string) => {
    setPreview(undefined);
    setBusy(true);
    try { onFlash(await runDocExport(meetingId, format, version)); }
    catch (e) { onFlash(e instanceof Error ? e.message : "Falha ao exportar"); }
    finally { setBusy(false); }
  };
  const prepare = async (format: DocFormat) => {
    if (format === "transcript_txt") return download(format);
    const request = new AbortController();
    ctrl.current = request;
    setBusy(true);
    try {
      const report = await api.get<Checks>(checksPath(meetingId), { signal: request.signal });
      if (request.signal.aborted) return;
      if (editing || report.pending_review || report.alerts.some((a) => !a.confirmed)) setPreview({ format, report });
      else await download(format, report.version);
    } catch {
      if (!request.signal.aborted) setPreview({ format, report: null });
    } finally { setBusy(false); }
  };
  const dialog = preview && (
    <MinutesExportReview report={preview.report} editing={editing} cancel={() => setPreview(undefined)}
      review={() => { setPreview(undefined); onReviewMinutes(); }}
      proceed={() => void download(preview.format, preview.report?.version)} />
  );
  return { prepare, dialog, busy };
}

// Menu de exportação de documentos, áudio e vídeo (F6.3, 1G, U-214)
export function MeetingExportMenu(props: MeetingExportMenuProps) {
  const { meetingId, onOpenReview, onFlash } = props;
  const docs = useDocumentExport(props);
  const [open, setOpen] = useState(false);
  const [preferLlm, setPreferLlm] = useState(true);
  const [withTrack, setWithTrack] = useState(true);
  const [withScreen, setWithScreen] = useState(true);
  const { opts, optsErr, job, setJob, loadOptions } = useExportState(meetingId, onFlash);
  const running = job?.state === "running";

  const startMedia = async (kind: "audio" | "video", format?: string) => {
    setOpen(false);
    try {
      const body = kind === "audio" ? { kind, format } : { kind, format: "mp4", prefer_llm: preferLlm, with_text_track: withTrack, with_screen: withScreen };
      const res = await api.post<{ ok: boolean; blocked?: string; message?: string } & Partial<ExportProgressState>>(`/api/meetings/${meetingId}/export-media`, body);
      if (!res.ok) { onFlash(res.message || "Exportação bloqueada"); if (res.blocked === "pending_voices") onOpenReview(); return; }
      if (res.export_id) setJob(res as ExportProgressState);
    } catch (e) { onFlash(e instanceof Error ? e.message : "Falha ao iniciar exportação"); }
  };

  return (
    <div className="relative flex items-center gap-2">
      {docs.dialog}
      {running && job && <ExportRunningPill job={job} onCancel={() => api.post(`/api/exports/${job.export_id}/cancel`).catch((e) => onFlash(e instanceof Error ? e.message : "Falha ao cancelar"))} />}
      <Button size="sm" disabled={docs.busy} onClick={() => { if (!open) loadOptions(); setOpen((v) => !v); }}>
        <Download className="h-4 w-4" /> Exportar <ChevronDown className="h-4 w-4" />
      </Button>
      {open && (
        <div className="absolute right-0 top-10 z-40 w-72 space-y-2 rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-elevated)] p-2 text-xs shadow-[var(--shadow-md)]">
          {optsErr && <InlineError message={optsErr} onRetry={loadOptions} />}
          <DocExportSection docxAvailable={opts ? opts.docx_available : true} onExportDoc={(format) => { setOpen(false); void docs.prepare(format); }} />
          {opts && (
            <div className="space-y-1 border-t border-[var(--border)] pt-1.5">
              <div className="px-2 py-0.5 text-xs font-semibold uppercase tracking-wider text-[var(--text-muted)]">Áudio</div>
              <div className="flex flex-wrap gap-1 px-2">
                {opts.audio_formats.map((f) => <Button key={f.key} size="sm" disabled={!opts.has_audio || running} onClick={() => void startMedia("audio", f.key)}><Music className="h-4 w-4" /> {f.key.toUpperCase()}</Button>)}
              </div>
            </div>
          )}
          {opts && <VideoExportSection opts={opts} running={running} preferLlm={preferLlm} withTrack={withTrack} withScreen={withScreen}
            onPreferLlmChange={setPreferLlm} onWithTrackChange={setWithTrack} onWithScreenChange={setWithScreen}
            onStartVideo={() => void startMedia("video", "mp4")} onOpenReview={() => { setOpen(false); onOpenReview(); }} />}
        </div>
      )}
    </div>
  );
}
