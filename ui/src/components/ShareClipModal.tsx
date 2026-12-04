import { useEffect, useId, useRef, useState } from "react";
import { Camera, Copy, Download, Film, Music, Play, Share2, X } from "lucide-react";
import { api, authMediaUrl } from "../api/client";
import type { MeetingDetail } from "../api/types";
import { formatActionError } from "../lib/actionError";
import { playAudioClip } from "../lib/audioOutput";
import { copyImageBlob, copyTextWithHtml, downloadBlob, fetchAuthBlob } from "../lib/clipboard";
import { formatStamp } from "../lib/format";
import { useDialogA11y } from "../lib/keyboard";
import { Button, InlineError } from "./Primitives";

const FIELD_CLS = "mt-1 h-8 w-full rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-app)] px-2.5 text-xs text-[var(--text)] tabular-nums";

interface ClipQuote {
  text: string;
  html: string;
  segments_count: number;
  has_screen_frame: boolean;
  frame_t_ms: number | null;
}

export interface ShareClipModalProps {
  meetingId: number;
  detail: MeetingDetail;
  initialStartSec: number;
  initialEndSec: number;
  onClose: () => void;
  onFlash: (msg: string) => void;
}

function isAbortError(err: unknown): boolean {
  return (err instanceof Error || err instanceof DOMException) && err.name === "AbortError";
}

function parseSecondsToMs(raw: string): number {
  if (raw.trim() === "") return Number.NaN;
  const val = Number(raw);
  return Number.isFinite(val) ? Math.round(val * 1000) : Number.NaN;
}

function validateRangeMs(t0Ms: number, t1Ms: number): string {
  if (!Number.isFinite(t0Ms) || !Number.isFinite(t1Ms) || t0Ms < 0) return "Informe tempos válidos em segundos.";
  const span = t1Ms - t0Ms;
  if (span < 500) return "O recorte precisa ter ao menos 0,5 s.";
  if (span > 600_000) return "O recorte síncrono aceita no máximo 10 minutos.";
  return "";
}

function useClipQuote(meetingId: number, t0Ms: number, t1Ms: number, rangeError: string) {
  const [quote, setQuote] = useState<ClipQuote | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (rangeError) { setQuote(null); setError(""); setLoading(false); return; }
    const ctrl = new AbortController();
    setLoading(true);
    setError("");
    const timer = window.setTimeout(() => {
      void api.get<ClipQuote>(`/api/meetings/${meetingId}/clip/quote?t0_ms=${t0Ms}&t1_ms=${t1Ms}`, { signal: ctrl.signal })
        .then((res) => { if (!ctrl.signal.aborted) { setQuote(res); setLoading(false); } })
        .catch((err) => {
          if (ctrl.signal.aborted || isAbortError(err)) return;
          setQuote(null); setLoading(false);
          setError(formatActionError("carregar a prévia do trecho", err));
        });
    }, 150);
    return () => { window.clearTimeout(timer); ctrl.abort(); };
  }, [meetingId, t0Ms, t1Ms, rangeError]);

  return { quote, loading, error };
}

function useFramePreviewUrl(meetingId: number, frameTms: number | null): string {
  const [url, setUrl] = useState("");
  useEffect(() => {
    if (frameTms == null) { setUrl(""); return; }
    let cancelled = false;
    void authMediaUrl(`/api/meetings/${meetingId}/screen/frame?t_ms=${frameTms}&format=jpeg`)
      .then((resolved) => { if (!cancelled) setUrl(resolved); })
      .catch(() => { if (!cancelled) setUrl(""); });
    return () => { cancelled = true; };
  }, [meetingId, frameTms]);
  return url;
}

function useClipAudioPreview(meetingId: number, onError: (msg: string) => void) {
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const aliveRef = useRef(true);
  const genRef = useRef(0);
  useEffect(() => {
    aliveRef.current = true;
    return () => {
      aliveRef.current = false;
      genRef.current += 1;
      if (audioRef.current) { audioRef.current.pause(); audioRef.current.removeAttribute("src"); }
    };
  }, [meetingId]);
  return async (t0Ms: number, t1Ms: number) => {
    const gen = ++genRef.current;
    onError("");
    try {
      const url = await authMediaUrl(`/api/meetings/${meetingId}/audio?t0_ms=${t0Ms}&t1_ms=${t1Ms}`);
      if (!aliveRef.current || gen !== genRef.current) return;
      await playAudioClip(audioRef, url);
      if (!aliveRef.current || gen !== genRef.current) {
        audioRef.current?.pause(); audioRef.current?.removeAttribute("src");
      }
    } catch (err) {
      if (aliveRef.current && gen === genRef.current) onError(formatActionError("reproduzir o trecho", err));
    }
  };
}

function ClipRangeInputs({
  startText, endText, onStartChange, onEndChange,
}: {
  startText: string; endText: string; onStartChange: (v: string) => void; onEndChange: (v: string) => void;
}) {
  return (
    <div className="grid grid-cols-2 gap-3 text-xs">
      <label className="block">
        <span className="font-medium text-[var(--text-secondary)]">Início (s)</span>
        <input
          type="number" min={0} step={1} data-testid="share-clip-start" value={startText}
          onChange={(e) => onStartChange(e.target.value)} className={FIELD_CLS}
        />
      </label>
      <label className="block">
        <span className="font-medium text-[var(--text-secondary)]">Fim (s)</span>
        <input
          type="number" min={1} step={1} data-testid="share-clip-end" value={endText}
          onChange={(e) => onEndChange(e.target.value)} className={FIELD_CLS}
        />
      </label>
    </div>
  );
}

function ClipPreviewBox({ quote, loading, frameUrl }: { quote: ClipQuote | null; loading: boolean; frameUrl: string }) {
  return (
    <div className="space-y-3">
      <div className="rounded-[6px] border border-[var(--border)] bg-[var(--bg-app)] p-3">
        <div className="mb-1.5 flex items-center justify-between text-[11px] leading-4 text-[var(--text-muted)]">
          <span className="font-medium uppercase tracking-wide">Transcrição citada</span>
          {quote && <span className="tabular-nums">{quote.segments_count} {quote.segments_count === 1 ? "fala" : "falas"}</span>}
        </div>
        <pre
          data-testid="share-clip-quote"
          className="m-0 max-h-36 overflow-y-auto whitespace-pre-wrap font-sans text-xs leading-5 text-[var(--text)]"
        >
          {loading && !quote ? "Carregando prévia…" : quote?.text || "Nenhuma fala transcrita neste intervalo."}
        </pre>
      </div>
      {quote?.has_screen_frame && quote.frame_t_ms != null && (
        <div data-testid="share-clip-screen-box" className="rounded-[6px] border border-[var(--border)] bg-[var(--bg-app)] p-2.5">
          <div className="mb-1.5 flex items-center justify-between text-[11px] leading-4 text-[var(--text-muted)]">
            <span className="font-medium uppercase tracking-wide">Print da tela</span>
            <span className="font-mono tabular-nums">{formatStamp(quote.frame_t_ms)}</span>
          </div>
          {frameUrl && (
            <img
              data-testid="share-clip-preview-img" src={frameUrl} alt={`Print da tela em ${formatStamp(quote.frame_t_ms)}`}
              className="max-h-36 w-full rounded-[4px] bg-[var(--bg-layer-alt)] object-contain"
            />
          )}
        </div>
      )}
    </div>
  );
}

function ShareClipActions(p: {
  disabled: boolean; loading: boolean; busy: string; hasQuoteText: boolean; hasScreenFrame: boolean; canExportMp4: boolean;
  onPlay: () => void; onCopyText: () => void; onCopyFrame: () => void; onExport: (fmt: "mp3" | "mp4") => void;
}) {
  const quoteLocked = p.disabled || p.loading || Boolean(p.busy);
  return (
    <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
      <Button size="sm" variant="secondary" data-testid="share-clip-play" disabled={p.disabled} onClick={p.onPlay}>
        <Play className="h-3.5 w-3.5" /> Ouvir trecho
      </Button>
      <div className="flex flex-wrap items-center gap-1.5">
        <Button size="sm" variant="secondary" data-testid="share-clip-copy-text" disabled={quoteLocked || !p.hasQuoteText} onClick={p.onCopyText}>
          <Copy className="h-3.5 w-3.5" /> Copiar texto
        </Button>
        {p.hasScreenFrame && (
          <Button size="sm" variant="secondary" data-testid="share-clip-copy-frame" disabled={quoteLocked} onClick={p.onCopyFrame}>
            <Camera className="h-3.5 w-3.5" /> {p.busy === "frame" ? "Copiando…" : "Copiar print"}
          </Button>
        )}
        <Button size="sm" variant="primary" data-testid="share-clip-export-mp3" disabled={p.disabled || Boolean(p.busy)} onClick={() => p.onExport("mp3")}>
          {p.busy === "mp3" ? <Download className="h-3.5 w-3.5 animate-pulse" /> : <Music className="h-3.5 w-3.5" />}
          {p.busy === "mp3" ? "Exportando…" : "Exportar MP3"}
        </Button>
        {p.canExportMp4 && (
          <Button size="sm" variant="secondary" data-testid="share-clip-export-mp4" disabled={p.disabled || Boolean(p.busy)} onClick={() => p.onExport("mp4")}>
            {p.busy === "mp4" ? <Download className="h-3.5 w-3.5 animate-pulse" /> : <Film className="h-3.5 w-3.5" />}
            {p.busy === "mp4" ? "Exportando…" : "Exportar MP4"}
          </Button>
        )}
      </div>
    </div>
  );
}

function ShareClipHeader({ titleId, onClose }: { titleId: string; onClose: () => void }) {
  return (
    <div className="flex items-start justify-between gap-3">
      <div>
        <h2 id={titleId} className="m-0 flex items-center gap-2 text-base leading-[22px] font-semibold text-[var(--text)]">
          <Share2 className="h-4 w-4 text-[var(--accent)]" /> Compartilhar trecho
        </h2>
        <p className="mt-0.5 mb-0 text-xs text-[var(--text-muted)]">Ajuste o intervalo para copiar texto citado, print da tela ou exportar o recorte (até 10 min).</p>
      </div>
      <Button size="icon" variant="ghost" onClick={onClose} title="Fechar" aria-label="Fechar"><X className="h-4 w-4" /></Button>
    </div>
  );
}

function useShareClipActions(
  meetingId: number, t0Ms: number, t1Ms: number, quote: ClipQuote | null, onFlash: (msg: string) => void,
) {
  const [busy, setBusy] = useState("");
  const [actionError, setActionError] = useState("");
  const acRef = useRef<AbortController | null>(null);
  useEffect(() => () => { acRef.current?.abort(); }, [meetingId]);
  useEffect(() => { setActionError(""); }, [meetingId, t0Ms, t1Ms]);

  const run = async (key: string, actionLabel: string, task: (signal: AbortSignal) => Promise<void>) => {
    acRef.current?.abort();
    const ac = new AbortController();
    acRef.current = ac;
    setBusy(key); setActionError("");
    try { await task(ac.signal); }
    catch (err) { if (!ac.signal.aborted && !isAbortError(err)) setActionError(formatActionError(actionLabel, err)); }
    finally { if (acRef.current === ac) setBusy(""); }
  };
  const copyText = () => void run("text", "copiar o texto", async (signal) => {
    if (!quote?.text || signal.aborted) return;
    await copyTextWithHtml(quote.text, quote.html);
    if (!signal.aborted) onFlash("Trecho copiado com citação");
  });
  const copyFrame = () => void run("frame", "obter o print da tela", async (signal) => {
    if (quote?.frame_t_ms == null) return;
    const { blob, filename } = await fetchAuthBlob(`/api/meetings/${meetingId}/screen/frame?t_ms=${quote.frame_t_ms}&format=png`, { signal });
    if (signal.aborted) return;
    const res = await copyImageBlob(blob, filename || `print-${meetingId}-${Math.floor(quote.frame_t_ms / 1000)}s.png`);
    if (!signal.aborted) onFlash(res === "copied" ? "Print copiado para a área de transferência" : "Print salvo como PNG");
  });
  const exportClip = (fmt: "mp3" | "mp4") => void run(fmt, `exportar o recorte ${fmt.toUpperCase()}`, async (signal) => {
    const { blob, filename } = await fetchAuthBlob(`/api/meetings/${meetingId}/clip/export`, {
      method: "POST", body: { t0_ms: t0Ms, t1_ms: t1Ms, format: fmt }, signal,
    });
    if (signal.aborted) return;
    downloadBlob(blob, filename || `recorte-${meetingId}.${fmt}`);
    onFlash(`Recorte ${fmt.toUpperCase()} exportado`);
  });
  return { busy, actionError, setActionError, copyText, copyFrame, exportClip };
}

// Modal de compartilhamento e recorte de trecho `[início, fim]` com citação U-029, print PNG e exportação MP3/MP4 (F6.13, U-228)
export function ShareClipModal({ meetingId, detail, initialStartSec, initialEndSec, onClose, onFlash }: ShareClipModalProps) {
  const [startText, setStartText] = useState(String(Math.max(0, initialStartSec)));
  const [endText, setEndText] = useState(String(Math.max(initialEndSec, initialStartSec + 1)));
  const titleId = useId();
  const dialogRef = useRef<HTMLDivElement | null>(null);
  useDialogA11y(dialogRef, onClose);

  const t0Ms = parseSecondsToMs(startText);
  const t1Ms = parseSecondsToMs(endText);
  const rangeError = validateRangeMs(t0Ms, t1Ms);
  const { quote, loading, error: quoteError } = useClipQuote(meetingId, t0Ms, t1Ms, rangeError);
  const frameUrl = useFramePreviewUrl(meetingId, quote?.has_screen_frame ? quote.frame_t_ms : null);
  const actions = useShareClipActions(meetingId, t0Ms, t1Ms, quote, onFlash);
  const playPreview = useClipAudioPreview(meetingId, actions.setActionError);
  const canExportMp4 = Boolean(quote ? (quote.has_screen_frame || quote.segments_count > 0) : detail.has_screen);

  const shownError = rangeError || actions.actionError || quoteError;
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-[var(--scrim)] p-4 backdrop-blur-xs">
      <div
        ref={dialogRef} role="dialog" aria-modal="true" aria-labelledby={titleId} tabIndex={-1} data-testid="share-clip-modal"
        className="w-full max-w-lg space-y-4 rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-surface)] p-5 shadow-[var(--shadow-float)]"
      >
        <ShareClipHeader titleId={titleId} onClose={onClose} />
        {shownError && <InlineError message={shownError} />}
        <ClipRangeInputs startText={startText} endText={endText} onStartChange={setStartText} onEndChange={setEndText} />
        <ClipPreviewBox quote={quote} loading={loading} frameUrl={frameUrl} />
        <ShareClipActions
          disabled={Boolean(rangeError)} loading={loading} busy={actions.busy} hasQuoteText={Boolean(quote?.text)}
          hasScreenFrame={Boolean(quote?.has_screen_frame && quote.frame_t_ms != null)}
          canExportMp4={canExportMp4}
          onPlay={() => void playPreview(t0Ms, t1Ms)} onCopyText={actions.copyText}
          onCopyFrame={actions.copyFrame} onExport={actions.exportClip}
        />
      </div>
    </div>
  );
}
