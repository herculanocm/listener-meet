import { useEffect, useRef, useState } from "react";
import { Pause, Play, RotateCcw, RotateCw, Volume2 } from "lucide-react";
import { api, authMediaUrl } from "../api/client";
import { formatDuration } from "../lib/format";
import { isInteractiveControl, isTypingTarget } from "../lib/keyboard";

const RATES = [1, 1.25, 1.5, 2];

export function PlayerDock({
  meetingId,
  durationMs,
  seekToMs,
  seekNonce,
  playbackRate,
  onChangeRate,
  onTimeUpdate,
  shortcutsEnabled = true,
}: {
  meetingId: number;
  durationMs: number;
  seekToMs: number | null;
  seekNonce: number;
  playbackRate: number;
  onChangeRate: (rate: number) => void;
  onTimeUpdate: (tMs: number) => void;
  shortcutsEnabled?: boolean;
}) {
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const [src, setSrc] = useState("");
  const [peaks, setPeaks] = useState<number[]>([]);
  const [playing, setPlaying] = useState(false);
  const [currentMs, setCurrentMs] = useState(0);
  const [totalMs, setTotalMs] = useState(durationMs || 0);

  useEffect(() => {
    let alive = true;
    setPlaying(false);
    setCurrentMs(0);
    setTotalMs(durationMs || 0);
    authMediaUrl(`/api/meetings/${meetingId}/audio`).then((url) => {
      if (alive) setSrc(url);
    });
    api
      .get<{ duration_ms: number; peaks: number[] }>(`/api/meetings/${meetingId}/waveform?bars=140`)
      .then((wf) => {
        if (!alive) return;
        setPeaks(wf.peaks || []);
        if (wf.duration_ms > 0) setTotalMs(wf.duration_ms);
      })
      .catch(() => {
        if (alive) setPeaks([]);
      });
    return () => {
      alive = false;
    };
  }, [durationMs, meetingId]);

  useEffect(() => {
    if (audioRef.current) {
      audioRef.current.playbackRate = playbackRate;
    }
  }, [playbackRate, src]);

  useEffect(() => {
    if (seekToMs == null || !audioRef.current) return;
    audioRef.current.currentTime = Math.max(0, seekToMs / 1000);
    setCurrentMs(seekToMs);
    onTimeUpdate(seekToMs);
    audioRef.current.play().catch(() => {});
  }, [seekNonce, seekToMs]);

  const togglePlay = () => {
    const el = audioRef.current;
    if (!el) return;
    if (el.paused) {
      el.play().catch(() => {});
    } else {
      el.pause();
    }
  };

  const jump = (deltaSec: number) => {
    const el = audioRef.current;
    if (!el) return;
    const next = Math.max(0, Math.min((el.duration || totalMs / 1000), el.currentTime + deltaSec));
    el.currentTime = next;
    const ms = Math.round(next * 1000);
    setCurrentMs(ms);
    onTimeUpdate(ms);
  };

  useEffect(() => {
    if (!shortcutsEnabled) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      if (isTypingTarget(e.target)) return;
      if (e.key === "ArrowLeft") {
        e.preventDefault();
        jump(-10);
      } else if (e.key === "ArrowRight") {
        e.preventDefault();
        jump(10);
      } else if (e.key === " " && !isInteractiveControl(e.target)) {
        e.preventDefault();
        togglePlay();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [shortcutsEnabled, totalMs]);

  const pct = totalMs > 0 ? Math.min(100, (currentMs / totalMs) * 100) : 0;

  return (
    <div className="flex items-center gap-3 border-t border-[var(--border)] bg-[var(--bg-surface)]/95 px-4 py-2.5 backdrop-blur-md">
      <audio
        ref={audioRef}
        src={src || undefined}
        preload="metadata"
        onPlay={() => setPlaying(true)}
        onPause={() => setPlaying(false)}
        onEnded={() => setPlaying(false)}
        onLoadedMetadata={(e) => {
          const d = e.currentTarget.duration;
          if (Number.isFinite(d) && d > 0) setTotalMs(Math.round(d * 1000));
        }}
        onTimeUpdate={(e) => {
          const ms = Math.round(e.currentTarget.currentTime * 1000);
          setCurrentMs(ms);
          onTimeUpdate(ms);
        }}
      />

      {/* Controles */}
      <div className="flex items-center gap-1">
        <button
          type="button"
          onClick={() => jump(-10)}
          title="Voltar 10 s (←)"
          className="flex h-8 w-8 items-center justify-center rounded-lg text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text)] cursor-pointer"
        >
          <RotateCcw className="h-4 w-4" />
        </button>
        <button
          type="button"
          onClick={togglePlay}
          title={playing ? "Pausar (Espaço)" : "Tocar (Espaço)"}
          className="flex h-9 w-9 items-center justify-center rounded-full bg-[var(--accent)] text-[var(--on-accent)] hover:bg-[var(--accent-hover)] shadow-xs cursor-pointer"
        >
          {playing ? <Pause className="h-4 w-4 fill-current" /> : <Play className="h-4 w-4 translate-x-0.5 fill-current" />}
        </button>
        <button
          type="button"
          onClick={() => jump(10)}
          title="Avançar 10 s (→)"
          className="flex h-8 w-8 items-center justify-center rounded-lg text-[var(--text-secondary)] hover:bg-[var(--bg-hover)] hover:text-[var(--text)] cursor-pointer"
        >
          <RotateCw className="h-4 w-4" />
        </button>
      </div>

      {/* Tempo */}
      <span className="w-24 text-xs text-[var(--text-muted)] tabular-nums">
        <strong className="font-medium text-[var(--text)]">{formatDuration(currentMs)}</strong> / {formatDuration(totalMs)}
      </span>

      {/* Waveform / Scrubber */}
      <div
        role="slider"
        tabIndex={0}
        aria-label="Posição da reprodução"
        aria-valuemin={0}
        aria-valuemax={totalMs}
        aria-valuenow={currentMs}
        onClick={(e) => {
          if (!totalMs || !audioRef.current) return;
          const rect = e.currentTarget.getBoundingClientRect();
          const ratio = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
          const ms = Math.round(ratio * totalMs);
          audioRef.current.currentTime = ms / 1000;
          setCurrentMs(ms);
          onTimeUpdate(ms);
        }}
        className="relative flex h-9 flex-1 cursor-pointer items-center gap-[2px] rounded-lg px-1 hover:bg-[var(--bg-hover)]"
      >
        {peaks.length > 0 ? (
          peaks.map((p, i) => {
            const barPct = (i / peaks.length) * 100;
            const passed = barPct <= pct;
            return (
              <span
                key={i}
                className="flex-1 rounded-full transition-colors"
                style={{
                  height: `${Math.max(18, Math.round(p * 100))}%`,
                  background: passed ? "var(--accent)" : "var(--border-strong)",
                }}
              />
            );
          })
        ) : (
          <div className="h-1.5 w-full overflow-hidden rounded-full bg-[var(--bg-subtle)]">
            <div className="h-full rounded-full bg-[var(--accent)]" style={{ width: `${pct}%` }} />
          </div>
        )}
      </div>

      {/* Velocidade (U-200) */}
      <div className="flex items-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--bg-app)] p-0.5">
        {RATES.map((r) => (
          <button
            key={r}
            type="button"
            onClick={() => onChangeRate(r)}
            className={`rounded-md px-2 py-1 text-xs font-medium tabular-nums transition-colors cursor-pointer ${
              Math.abs(playbackRate - r) < 0.01
                ? "bg-[var(--accent)] text-[var(--on-accent)]"
                : "text-[var(--text-secondary)] hover:text-[var(--text)]"
            }`}
          >
            {String(r).replace(".", ",")}×
          </button>
        ))}
      </div>

      <Volume2 className="hidden h-4 w-4 text-[var(--text-muted)] sm:block" />
    </div>
  );
}
