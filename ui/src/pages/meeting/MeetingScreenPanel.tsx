import type React from "react";
import { useEffect, useRef, useState } from "react";
import { AlertTriangle, Camera, Maximize2, Minimize2, MonitorOff, RotateCw, SkipBack, SkipForward } from "lucide-react";
import type { ScreenChunkMeta } from "../../api/types";
import { Button, EmptyState, InlineError, Skeleton } from "../../components/Primitives";
import { formatActionError } from "../../lib/actionError";
import { copyImageBlob, fetchAuthBlob } from "../../lib/clipboard";
import { formatStamp } from "../../lib/format";
import { playerTimeStore, type PlayerTimeStore } from "./playerTimeStore";
import { ScreenChaptersStrip } from "./ScreenChaptersStrip";
import { findAdjacentChunks, findScreenChunk, useFullscreen, useScreenChunks, useScreenVideoSync } from "./useScreenPlayback";

export { findAdjacentChunks, findScreenChunk };

export interface MeetingScreenPanelProps {
  meetingId: number;
  playbackRate: number;
  onSeek: (tMs: number) => void;
  onFlash?: (msg: string) => void;
  timeStore?: PlayerTimeStore;
}

function ScreenHeader({
  activeChunk, activeIndex, totalChunks, isFullscreen, copyingFrame, onCopyFrame, onToggleFullscreen,
}: {
  activeChunk: ScreenChunkMeta | null; activeIndex: number; totalChunks: number;
  isFullscreen: boolean; copyingFrame: boolean; onCopyFrame: () => void; onToggleFullscreen: () => void;
}) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border)] bg-[var(--bg-surface)] px-3 py-2 text-xs leading-4 text-[var(--text-secondary)]">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 tabular-nums">
        {activeChunk ? (
          <>
            <span className="font-medium text-[var(--text)]">{activeChunk.width} × {activeChunk.height}</span>
            <span className="text-[var(--text-muted)]">·</span>
            <span className="font-mono">{formatStamp(activeChunk.t_start_ms)} – {formatStamp(activeChunk.t_end_ms)}</span>
            <span className="text-[var(--text-muted)]">·</span>
            <span>Trecho {activeIndex + 1} de {totalChunks}</span>
          </>
        ) : <span>Tela desligada · {totalChunks} {totalChunks === 1 ? "trecho" : "trechos"}</span>}
      </div>
      <div className="flex items-center gap-1.5">
        <Button size="sm" variant="secondary" data-testid="screen-copy-frame" disabled={!activeChunk || copyingFrame} onClick={onCopyFrame}>
          <Camera className="h-3.5 w-3.5" />
          {copyingFrame ? "Copiando…" : "Copiar print"}
        </Button>
        <Button size="sm" variant="secondary" data-testid="screen-fullscreen-btn" onClick={onToggleFullscreen}>
          {isFullscreen ? <Minimize2 className="h-3.5 w-3.5" /> : <Maximize2 className="h-3.5 w-3.5" />}
          {isFullscreen ? "Sair da tela cheia" : "Tela cheia"}
        </Button>
      </div>
    </div>
  );
}

function ScreenNotice({ testId, toneClass, title, body, action }: {
  testId: string; toneClass: string; title: string; body: string; action?: React.ReactNode;
}) {
  return (
    <div data-testid={testId} className="absolute inset-0 flex flex-col items-center justify-center gap-2.5 bg-[var(--bg-layer-alt)] p-6 text-center">
      <AlertTriangle className={`h-6 w-6 ${toneClass}`} />
      <p className="m-0 text-sm leading-5 font-medium text-[var(--text)]">{title}</p>
      <p className="m-0 max-w-md text-xs leading-4 text-[var(--text-muted)]">{body}</p>
      {action}
    </div>
  );
}

function ScreenOverlay({
  activeChunk, prev, next, decodeError, onSeek, onRetry,
}: {
  activeChunk: ScreenChunkMeta | null; prev: ScreenChunkMeta | null; next: ScreenChunkMeta | null;
  decodeError: boolean; onSeek: (tMs: number) => void; onRetry: () => void;
}) {
  if (!activeChunk) {
    return (
      <div data-testid="screen-gap-state" className="absolute inset-0 flex flex-col items-center justify-center gap-3 bg-[var(--bg-layer-alt)] p-6 text-center">
        <div className="flex h-10 w-10 items-center justify-center rounded-[8px] bg-[var(--bg-subtle)] text-[var(--text-muted)]">
          <MonitorOff className="h-5 w-5" />
        </div>
        <p className="m-0 text-sm leading-5 font-medium text-[var(--text)]">Tela desligada neste trecho</p>
        <div className="flex flex-wrap items-center justify-center gap-2">
          {prev && (
            <Button size="sm" variant="secondary" onClick={() => onSeek(prev.t_start_ms)}>
              <SkipBack className="h-3.5 w-3.5" /> Trecho anterior ({formatStamp(prev.t_start_ms)})
            </Button>
          )}
          {next && (
            <Button size="sm" variant="primary" onClick={() => onSeek(next.t_start_ms)}>
              Próximo trecho ({formatStamp(next.t_start_ms)}) <SkipForward className="h-3.5 w-3.5" />
            </Button>
          )}
        </div>
      </div>
    );
  }
  if (activeChunk.codec === "mpeg4") {
    return (
      <ScreenNotice
        testId="screen-codec-warning" toneClass="text-[var(--warning)]" title="Formato de vídeo legado (MPEG-4)"
        body="Este trecho não pode ser decodificado direto na interface. Use Exportar → Vídeo MP4 para assistir."
      />
    );
  }
  if (!decodeError) return null;
  return (
    <ScreenNotice
      testId="screen-decode-error" toneClass="text-[var(--danger-text)]" title="Não foi possível reproduzir este trecho de tela"
      body="Tente novamente ou use Exportar → Vídeo MP4 para assistir no reprodutor do sistema."
      action={<Button size="sm" variant="secondary" onClick={onRetry}><RotateCw className="h-3.5 w-3.5" /> Tentar novamente</Button>}
    />
  );
}

function useCopyScreenFrame(
  meetingId: number, activeChunk: ScreenChunkMeta | null, timeStore: PlayerTimeStore, onFlash?: (msg: string) => void,
) {
  const [copying, setCopying] = useState(false);
  const [copyError, setCopyError] = useState("");
  const acRef = useRef<AbortController | null>(null);
  useEffect(() => {
    setCopyError("");
    return () => { acRef.current?.abort(); };
  }, [meetingId]);
  const copyFrame = async () => {
    if (!activeChunk || copying) return;
    acRef.current?.abort();
    const ac = new AbortController();
    acRef.current = ac;
    setCopying(true); setCopyError("");
    const cur = Math.round(timeStore.get().currentMs);
    const maxT = Math.max(activeChunk.t_start_ms, activeChunk.t_end_ms - 1);
    const tMs = Math.max(activeChunk.t_start_ms, Math.min(cur, maxT));
    try {
      const { blob, filename } = await fetchAuthBlob(`/api/meetings/${meetingId}/screen/frame?t_ms=${tMs}&format=png`, { signal: ac.signal });
      if (ac.signal.aborted) return;
      const res = await copyImageBlob(blob, filename || `print-${meetingId}-${Math.floor(tMs / 1000)}s.png`);
      if (!ac.signal.aborted) onFlash?.(res === "copied" ? "Print copiado para a área de transferência" : "Print salvo como PNG");
    } catch (err) {
      if (!ac.signal.aborted && !((err instanceof Error || err instanceof DOMException) && err.name === "AbortError")) {
        setCopyError(formatActionError("copiar o print da tela", err));
      }
    } finally { if (acRef.current === ac) setCopying(false); }
  };
  return { copying, copyError, copyFrame };
}

// Reprodutor de tela sincronizado com o PlayerDock via playerTimeStore (F6.8, F6.13)
export function MeetingScreenPanel({ meetingId, playbackRate, onSeek, onFlash, timeStore = playerTimeStore }: MeetingScreenPanelProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const { chunks, loading, error, urlNonce, reload, bumpUrlNonce } = useScreenChunks(meetingId);
  const { isFullscreen, toggle } = useFullscreen(containerRef);
  const { view, decodeError, setDecodeError, onVideoRef, onLoadedMetadata, onError } = useScreenVideoSync(
    meetingId, chunks, playbackRate, urlNonce, timeStore,
  );
  const { copying, copyError, copyFrame } = useCopyScreenFrame(meetingId, view.activeChunk, timeStore, onFlash);

  if (loading && chunks.length === 0) return <div className="p-4"><Skeleton lines={6} /></div>;
  if (error && chunks.length === 0) return <div className="p-4"><InlineError message={error} onRetry={reload} /></div>;
  if (chunks.length === 0) {
    return (
      <div className="p-4">
        <EmptyState icon={<MonitorOff className="h-5 w-5" />} title="Nenhum trecho de tela disponível" description="Esta reunião não possui pedaços de tela gravados." />
      </div>
    );
  }

  return (
    <div ref={containerRef} className="flex h-full min-h-0 flex-1 flex-col bg-[var(--bg-layer)]">
      <ScreenHeader
        activeChunk={view.activeChunk} activeIndex={view.activeIndex} totalChunks={chunks.length}
        isFullscreen={isFullscreen} copyingFrame={copying} onCopyFrame={() => void copyFrame()} onToggleFullscreen={toggle}
      />
      {copyError && <div className="border-b border-[var(--border)] px-3 py-2"><InlineError message={copyError} onRetry={() => void copyFrame()} /></div>}
      <div className="relative flex min-h-48 flex-1 items-center justify-center overflow-hidden bg-[var(--bg-app)]">
        <video
          ref={onVideoRef} muted playsInline preload="metadata" data-testid="screen-video"
          onLoadedMetadata={onLoadedMetadata} onError={onError}
          className="h-full w-full object-contain"
        />
        <ScreenOverlay
          activeChunk={view.activeChunk} prev={view.prev} next={view.next}
          decodeError={decodeError} onSeek={onSeek} onRetry={() => { setDecodeError(false); bumpUrlNonce(); }}
        />
      </div>
      <ScreenChaptersStrip meetingId={meetingId} urlNonce={urlNonce} timeStore={timeStore} onSeek={onSeek} />
    </div>
  );
}
