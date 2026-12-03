import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ChevronDown, Pause, Play, RotateCcw, RotateCw } from "lucide-react";
import { ApiError, api, authMediaUrl, subscribeEvents } from "../api/client";
import { useAudioOutputSync } from "../lib/audioOutput";
import { formatDuration } from "../lib/format";
import { isAbortError, pushErrorToast } from "../lib/actionError";
import { isInteractiveControl, isTypingTarget } from "../lib/keyboard";
import { playerTimeStore, type PlayerTimeStore } from "../pages/meeting/playerTimeStore";
import { AudioOutputMenu } from "./AudioOutputMenu";

const RATES = [1, 1.25, 1.5, 2];

function clearAudioElement(el: HTMLAudioElement | null): void {
  if (!el) return;
  el.pause();
  el.removeAttribute("src");
  el.src = "";
  el.load();
}

// Constrói um único path SVG com todas as barras para evitar N nós no DOM (F6.3, 1F.4)
function buildWaveformPath(peaks: number[]): string {
  if (peaks.length === 0) return "";
  const w = 140;
  const h = 32;
  const step = w / peaks.length;
  const barW = Math.max(0.45, step * 0.62);
  let d = "";
  for (let i = 0; i < peaks.length; i++) {
    const barH = Math.max(4, Math.round(Math.min(1, Math.max(0, peaks[i])) * (h - 4)));
    const x = (i * step).toFixed(2);
    const y = ((h - barH) / 2).toFixed(2);
    d += `M${x} ${y}h${barW.toFixed(2)}v${barH}h-${barW.toFixed(2)}Z`;
  }
  return d;
}

function SpeedMenu({ playbackRate, onChangeRate }: { playbackRate: number; onChangeRate: (rate: number) => void }) {
  const [open, setOpen] = useState(false);
  const boxRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!open) return;
    const onDocClick = (e: MouseEvent) => {
      if (boxRef.current && !boxRef.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", onDocClick);
    window.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDocClick);
      window.removeEventListener("keydown", onKey);
    };
  }, [open]);

  return (
    <div ref={boxRef} className="relative shrink-0">
      <button
        type="button" aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen((v) => !v)}
        className="inline-flex h-8 items-center gap-1 rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-surface)] px-2 text-xs leading-4 font-medium text-[var(--text)] tabular-nums hover:bg-[var(--bg-hover)] cursor-pointer"
      >
        {String(playbackRate).replace(".", ",")}× <ChevronDown className="h-3.5 w-3.5 text-[var(--text-muted)]" />
      </button>
      {open && (
        <div role="menu" className="absolute right-0 bottom-10 z-30 w-24 rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-elevated)] p-1 shadow-[var(--shadow-md)]">
          {RATES.map((r) => (
            <button
              key={r} type="button" role="menuitemradio" aria-checked={Math.abs(playbackRate - r) < 0.01}
              onClick={() => { onChangeRate(r); setOpen(false); }}
              className={`flex w-full items-center rounded-[4px] px-2 py-1.5 text-xs leading-4 font-medium tabular-nums cursor-pointer ${
                Math.abs(playbackRate - r) < 0.01 ? "bg-[var(--bg-selected)] text-[var(--accent)]" : "text-[var(--text-secondary)] hover:bg-[var(--bg-hover)]"
              }`}
            >
              {String(r).replace(".", ",")}×
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

function SpeedSelector({ compact, playbackRate, onChangeRate }: { compact: boolean; playbackRate: number; onChangeRate: (rate: number) => void }) {
  if (compact) return <SpeedMenu playbackRate={playbackRate} onChangeRate={onChangeRate} />;
  return (
    <div className="flex shrink-0 items-center gap-1 rounded-[4px] border border-[var(--border)] bg-[var(--bg-app)] p-0.5">
      {RATES.map((r) => (
        <button
          key={r} type="button" onClick={() => onChangeRate(r)}
          className={`h-6 rounded-[4px] px-2 text-xs leading-4 font-medium tabular-nums transition-colors cursor-pointer ${
            Math.abs(playbackRate - r) < 0.01 ? "bg-[var(--accent)] text-[var(--on-accent)]" : "text-[var(--text-secondary)] hover:text-[var(--text)]"
          }`}
        >
          {String(r).replace(".", ",")}×
        </button>
      ))}
    </div>
  );
}

function PlayerTransport({ playing, onJump, onToggle }: { playing: boolean; onJump: (deltaSec: number) => void; onToggle: () => void }) {
  return (
    <div className="flex shrink-0 items-center gap-1">
      <button type="button" onClick={() => onJump(-10)} title="Voltar 10 s (←)" className="flex h-8 w-8 items-center justify-center rounded-[4px] text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text)] cursor-pointer">
        <RotateCcw className="h-4 w-4" />
      </button>
      <button type="button" onClick={onToggle} title={playing ? "Pausar (Espaço)" : "Tocar (Espaço)"} className="flex h-8 w-8 items-center justify-center rounded-full bg-[var(--accent)] text-[var(--on-accent)] hover:bg-[var(--accent-hover)] shadow-[var(--shadow-sm)] cursor-pointer">
        {playing ? <Pause className="h-4 w-4 fill-current" /> : <Play className="h-4 w-4 translate-x-0.5 fill-current" />}
      </button>
      <button type="button" onClick={() => onJump(10)} title="Avançar 10 s (→)" className="flex h-8 w-8 items-center justify-center rounded-[4px] text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text)] cursor-pointer">
        <RotateCw className="h-4 w-4" />
      </button>
    </div>
  );
}

function WaveformScrubber({
  peaks, pending, totalMs, onSeekTo, onJump, progressPathRef, fallbackBarRef, sliderRef,
}: {
  peaks: number[]; pending: boolean; totalMs: number; onSeekTo: (ms: number) => void; onJump: (deltaSec: number) => void;
  progressPathRef: React.RefObject<SVGPathElement | null>; fallbackBarRef: React.RefObject<HTMLDivElement | null>;
  sliderRef: React.RefObject<HTMLDivElement | null>;
}) {
  const wavePath = useMemo(() => buildWaveformPath(peaks), [peaks]);
  const handleClick = (e: React.MouseEvent<HTMLDivElement>) => {
    if (!totalMs) return;
    const rect = e.currentTarget.getBoundingClientRect();
    if (rect.width > 0) onSeekTo(Math.round(Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width)) * totalMs));
  };
  const handleKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (!totalMs) return;
    const step = e.shiftKey ? 30 : 5;
    if (e.key === "ArrowLeft" || e.key === "ArrowDown") { e.preventDefault(); e.stopPropagation(); onJump(-step); }
    else if (e.key === "ArrowRight" || e.key === "ArrowUp") { e.preventDefault(); e.stopPropagation(); onJump(step); }
    else if (e.key === "PageDown") { e.preventDefault(); e.stopPropagation(); onJump(-30); }
    else if (e.key === "PageUp") { e.preventDefault(); e.stopPropagation(); onJump(30); }
    else if (e.key === "Home") { e.preventDefault(); e.stopPropagation(); onSeekTo(0); }
    else if (e.key === "End") { e.preventDefault(); e.stopPropagation(); onSeekTo(totalMs); }
  };
  return (
    <div
      ref={sliderRef} role="slider" tabIndex={0} aria-label="Posição da reprodução"
      aria-valuemin={0} aria-valuemax={totalMs} aria-valuenow={0}
      title={pending ? "Forma de onda disponível após encerrar a gravação" : undefined}
      onClick={handleClick} onKeyDown={handleKeyDown}
      className="relative flex h-8 min-w-16 flex-1 cursor-pointer items-center rounded-[4px] px-1 hover:bg-[var(--bg-hover)]"
    >
      {wavePath ? (
        <svg viewBox="0 0 140 32" preserveAspectRatio="none" className="h-7 w-full overflow-visible">
          <path d={wavePath} fill="var(--meter-track)" />
          <path ref={progressPathRef} d={wavePath} fill="var(--accent)" style={{ clipPath: "inset(0 100% 0 0)" }} />
        </svg>
      ) : (
        <div className="h-1.5 w-full overflow-hidden rounded-full bg-[var(--meter-track)]">
          <div ref={fallbackBarRef} className="h-full w-full origin-left rounded-full bg-[var(--accent)]" style={{ transform: "scaleX(0)" }} />
        </div>
      )}
    </div>
  );
}

function usePlayerMediaLoader(
  meetingId: number, durationMs: number, audioRef: React.RefObject<HTMLAudioElement | null>,
  paintTime: (ms: number) => void, onMeetingDeleted?: () => void,
) {
  const [src, setSrc] = useState("");
  const [wf, setWf] = useState<{ peaks: number[]; pending: boolean }>({ peaks: [], pending: false });
  const [totalMs, setTotalMs] = useState(durationMs || 0);
  const [deletedError, setDeletedError] = useState(false);

  useEffect(() => {
    const ac = new AbortController();
    let alive = true;
    setDeletedError(false); setSrc(""); setWf({ peaks: [], pending: false });
    setTotalMs(durationMs || 0);
    paintTime(0);

    const fetchWaveform = () => {
      api.get<{ duration_ms: number; peaks: number[]; pending?: boolean }>(`/api/meetings/${meetingId}/waveform?bars=140`, { signal: ac.signal })
        .then((res) => {
          if (!alive || ac.signal.aborted) return;
          setWf({ peaks: res.peaks || [], pending: Boolean(res.pending) });
          if (res.duration_ms > 0) setTotalMs(res.duration_ms);
        })
        .catch(() => { if (alive && !ac.signal.aborted) setWf({ peaks: [], pending: false }); });
    };

    const refreshMediaUrl = () => {
      void authMediaUrl(`/api/meetings/${meetingId}/audio`).then((u) => { if (alive && !ac.signal.aborted) setSrc(u); }).catch(() => {});
    };
    refreshMediaUrl(); fetchWaveform();

    let unsub: (() => void) | null = null;
    void subscribeEvents((name, data) => {
      if (!alive) return;
      if (name === "recording.stopped") fetchWaveform();
      if (name === "resync") { refreshMediaUrl(); fetchWaveform(); }
      if (name === "meetings.changed" && Number(data.deleted_id) === meetingId) {
        setDeletedError(true); clearAudioElement(audioRef.current); onMeetingDeleted?.();
      }
    }).then((fn) => (alive ? (unsub = fn) : fn()));

    return () => { alive = false; ac.abort(); unsub?.(); clearAudioElement(audioRef.current); };
  }, [audioRef, durationMs, meetingId, onMeetingDeleted, paintTime]);

  return { src, wf, totalMs, setTotalMs, deletedError, setDeletedError };
}

function usePlayerShortcuts(enabled: boolean, jump: (deltaSec: number) => void, togglePlay: () => void): void {
  useEffect(() => {
    if (!enabled) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.ctrlKey || e.metaKey || e.altKey || isTypingTarget(e.target)) return;
      if (e.target instanceof HTMLElement && e.target.closest("[role='slider']")) return;
      if (e.key === "ArrowLeft") { e.preventDefault(); jump(-10); }
      else if (e.key === "ArrowRight") { e.preventDefault(); jump(10); }
      else if (e.key === " " && !isInteractiveControl(e.target)) { e.preventDefault(); togglePlay(); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [enabled, jump, togglePlay]);
}

function useCompactWidth(el: HTMLDivElement | null, thresholdPx: number): boolean {
  const [compact, setCompact] = useState(false);
  useEffect(() => {
    if (!el) return;
    const sync = (w: number) => { if (w > 0) setCompact(w < thresholdPx); };
    sync(el.getBoundingClientRect().width);
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver((entries) => sync(entries[0]?.contentRect.width ?? el.getBoundingClientRect().width));
    ro.observe(el);
    return () => ro.disconnect();
  }, [el, thresholdPx]);
  return compact;
}

function usePaintTime(totalMsRef: React.RefObject<number>, timeStore: PlayerTimeStore, onTimeUpdate?: (ms: number) => void) {
  const timeTextRef = useRef<HTMLElement | null>(null);
  const progressPathRef = useRef<SVGPathElement | null>(null);
  const fallbackBarRef = useRef<HTMLDivElement | null>(null);
  const sliderRef = useRef<HTMLDivElement | null>(null);

  const paintTime = useCallback((ms: number) => {
    const clamped = Math.max(0, ms);
    const ratio = totalMsRef.current > 0 ? Math.min(1, clamped / totalMsRef.current) : 0;
    if (timeTextRef.current) timeTextRef.current.textContent = formatDuration(clamped);
    if (sliderRef.current) sliderRef.current.setAttribute("aria-valuenow", String(clamped));
    if (progressPathRef.current) progressPathRef.current.style.clipPath = `inset(0 ${((1 - ratio) * 100).toFixed(2)}% 0 0)`;
    if (fallbackBarRef.current) fallbackBarRef.current.style.transform = `scaleX(${ratio.toFixed(4)})`;
    timeStore.setTime(clamped);
    onTimeUpdate?.(clamped);
  }, [onTimeUpdate, timeStore, totalMsRef]);

  return useMemo(() => ({ timeTextRef, progressPathRef, fallbackBarRef, sliderRef, paintTime }), [paintTime]);
}

function useInitialSeekSync(
  audioRef: React.RefObject<HTMLAudioElement | null>,
  deletedError: boolean,
  src: string,
  seekToMs: number | null,
  seekNonce: number,
  paintTime: (ms: number) => void,
) {
  const pendingSeekRef = useRef<number | null>(null);
  const srcRef = useRef(src);
  srcRef.current = src;

  useEffect(() => {
    if (seekToMs == null || !audioRef.current || deletedError) return;
    paintTime(seekToMs);
    if (!srcRef.current || audioRef.current.readyState === 0) {
      pendingSeekRef.current = seekToMs;
      return;
    }
    pendingSeekRef.current = null;
    audioRef.current.currentTime = Math.max(0, seekToMs / 1000);
    audioRef.current.play().catch(() => {});
  }, [audioRef, deletedError, paintTime, seekNonce, seekToMs]);

  return useCallback(() => {
    const target = pendingSeekRef.current;
    if (target == null || !audioRef.current || deletedError) return;
    pendingSeekRef.current = null;
    audioRef.current.currentTime = Math.max(0, target / 1000);
    paintTime(target);
    audioRef.current.play().catch(() => {});
  }, [audioRef, deletedError, paintTime]);
}

function usePlayerPlayback(
  audioRef: React.RefObject<HTMLAudioElement | null>, totalMsRef: React.RefObject<number>,
  deletedError: boolean, playbackRate: number, src: string, seekToMs: number | null,
  seekNonce: number, paintTime: (ms: number) => void, timeStore: PlayerTimeStore,
) {
  useEffect(() => { if (audioRef.current) audioRef.current.playbackRate = playbackRate; }, [audioRef, playbackRate, src]);
  const flushPendingSeek = useInitialSeekSync(audioRef, deletedError, src, seekToMs, seekNonce, paintTime);

  const seekAndApply = useCallback((ms: number) => {
    if (!audioRef.current || deletedError) return;
    audioRef.current.currentTime = Math.max(0, ms / 1000);
    paintTime(ms);
  }, [audioRef, deletedError, paintTime]);

  const togglePlay = useCallback(() => {
    const el = audioRef.current;
    if (!el || deletedError) return;
    if (el.paused) el.play().catch((err) => { if (!isAbortError(err)) pushErrorToast("reproduzir o áudio", err); });
    else el.pause();
  }, [audioRef, deletedError]);

  const jump = useCallback((deltaSec: number) => {
    const el = audioRef.current;
    if (!el || deletedError) return;
    const limit = el.duration && Number.isFinite(el.duration) ? el.duration : totalMsRef.current / 1000;
    const baseSec = el.readyState > 0 ? el.currentTime : timeStore.get().currentMs / 1000;
    seekAndApply(Math.round(Math.max(0, Math.min(limit, baseSec + deltaSec)) * 1000));
  }, [audioRef, deletedError, seekAndApply, timeStore, totalMsRef]);

  return { seekAndApply, togglePlay, jump, flushPendingSeek };
}

function PlayerAudioElement({
  audioRef, src, meetingId, onPlayingChange, onDeleted, onDuration, onPaintTime, onReadySeek,
}: {
  audioRef: React.RefObject<HTMLAudioElement | null>; src: string; meetingId: number;
  onPlayingChange: (p: boolean) => void; onDeleted: () => void; onDuration: (ms: number) => void;
  onPaintTime: (ms: number) => void; onReadySeek: () => void;
}) {
  return (
    <audio
      ref={audioRef} src={src || undefined} preload="metadata"
      onPlay={() => onPlayingChange(true)} onPause={() => onPlayingChange(false)} onEnded={() => onPlayingChange(false)}
      onError={() => {
        if (!src) return;
        api.get(`/api/meetings/${meetingId}`).catch((err) => {
          if (err instanceof ApiError && err.status === 404) { clearAudioElement(audioRef.current); onDeleted(); }
        });
      }}
      onLoadedMetadata={(e) => {
        const d = e.currentTarget.duration;
        if (Number.isFinite(d) && d > 0) onDuration(Math.round(d * 1000));
        onReadySeek();
      }}
      onTimeUpdate={(e) => onPaintTime(Math.round(e.currentTarget.currentTime * 1000))}
    />
  );
}

// Player inferior com preload="metadata", waveform numa camada e limpeza de src (F6.3, 1F.4, U-209)
export function PlayerDock({
  meetingId, durationMs, seekToMs, seekNonce, playbackRate, onChangeRate, onTimeUpdate,
  shortcutsEnabled = true, timeStore = playerTimeStore, onMeetingDeleted,
}: {
  meetingId: number; durationMs: number; seekToMs: number | null; seekNonce: number;
  playbackRate: number; onChangeRate: (rate: number) => void; onTimeUpdate?: (tMs: number) => void;
  shortcutsEnabled?: boolean; timeStore?: PlayerTimeStore; onMeetingDeleted?: () => void;
}) {
  const [dockEl, setDockEl] = useState<HTMLDivElement | null>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const totalMsRef = useRef(durationMs || 0);
  const [playing, setPlaying] = useState(false);
  const compact = useCompactWidth(dockEl, 760);
  const refs = usePaintTime(totalMsRef, timeStore, onTimeUpdate);
  const { src, wf, totalMs, setTotalMs, deletedError, setDeletedError } = usePlayerMediaLoader(meetingId, durationMs, audioRef, refs.paintTime, onMeetingDeleted);
  totalMsRef.current = totalMs;
  useEffect(() => setPlaying(false), [meetingId]);
  const { seekAndApply, togglePlay, jump, flushPendingSeek } = usePlayerPlayback(audioRef, totalMsRef, deletedError, playbackRate, src, seekToMs, seekNonce, refs.paintTime, timeStore);
  const { sinkId, selectSink, rebindNow } = useAudioOutputSync(audioRef);
  usePlayerShortcuts(shortcutsEnabled, jump, togglePlay);

  if (deletedError) {
    return (
      <div ref={setDockEl} data-player-compact={compact ? "true" : "false"} className="flex items-center border-t border-[var(--border)] bg-[var(--bg-surface)] px-4 py-2.5 text-xs leading-4 text-[var(--danger-text)]">
        Reunião apagada — reprodução indisponível.
      </div>
    );
  }
  return (
    <div ref={setDockEl} data-player-compact={compact ? "true" : "false"} className="flex min-w-0 items-center gap-2 border-t border-[var(--border)] bg-[var(--bg-surface)] px-4 py-2">
      <PlayerAudioElement
        audioRef={audioRef} src={src} meetingId={meetingId} onPlayingChange={setPlaying}
        onDeleted={() => { setDeletedError(true); onMeetingDeleted?.(); }} onDuration={setTotalMs}
        onPaintTime={refs.paintTime} onReadySeek={flushPendingSeek}
      />
      <PlayerTransport playing={playing} onJump={jump} onToggle={togglePlay} />
      <span className="shrink-0 whitespace-nowrap text-xs leading-4 text-[var(--text-muted)] tabular-nums">
        <strong ref={refs.timeTextRef} className="font-medium text-[var(--text)]">0:00</strong> / {formatDuration(totalMs)}
      </span>
      <WaveformScrubber
        peaks={wf.peaks} pending={wf.pending} totalMs={totalMs} onSeekTo={seekAndApply} onJump={jump}
        progressPathRef={refs.progressPathRef} fallbackBarRef={refs.fallbackBarRef} sliderRef={refs.sliderRef}
      />
      <SpeedSelector compact={compact} playbackRate={playbackRate} onChangeRate={onChangeRate} />
      <AudioOutputMenu sinkId={sinkId} onSelectSink={selectSink} onRebind={rebindNow} />
    </div>
  );
}
