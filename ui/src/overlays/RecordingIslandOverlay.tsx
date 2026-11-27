import { useEffect, useState } from "react";
import {
  Flag,
  Lightbulb,
  MessageSquareText,
  Mic,
  MicOff,
  Monitor,
  Pause,
  Play,
  Square,
  Trash2,
} from "lucide-react";
import { api, invokeTauri, subscribeEvents } from "../api/client";
import type { RecordingState } from "../api/types";
import { LevelMeter } from "../components/Primitives";
import { formatSeconds } from "../lib/format";

export function RecordingIslandOverlay() {
  const [rec, setRec] = useState<RecordingState>({ state: "idle", active: false });
  const [marking, setMarking] = useState(false);
  const [note, setNote] = useState("");
  const [confirmDiscard, setConfirmDiscard] = useState(false);

  useEffect(() => {
    document.body.classList.add("overlay-transparent");
    api.get<RecordingState>("/api/recording/state").then(setRec).catch(() => {});
    let unsub: (() => void) | null = null;
    subscribeEvents((name, data) => {
      if (name === "recording.state") setRec(data as unknown as RecordingState);
      if (name === "recording.tick") {
        setRec((prev) => ({ ...prev, ...(data as Partial<RecordingState>), active: true }));
      }
    }).then((fn) => {
      unsub = fn;
    });
    return () => {
      document.body.classList.remove("overlay-transparent");
      unsub?.();
    };
  }, []);

  const submitMarker = async () => {
    await api.post("/api/recording/mark", { note });
    setNote("");
    setMarking(false);
  };

  return (
    <div className="p-2 select-none">
      <div className="w-[356px] rounded-2xl border border-[var(--border-strong)] bg-[var(--bg-elevated)]/95 p-3 shadow-[var(--shadow-float)] backdrop-blur-xl">
        {/* Linha 1: relógio + estado + marcadores/tela (arrastável) */}
        <div data-tauri-drag-region className="flex cursor-grab items-center justify-between gap-2 active:cursor-grabbing">
          <div className="flex items-center gap-2.5">
            <span
              className={`h-2.5 w-2.5 rounded-full ${
                rec.paused ? "bg-[var(--warning)]" : rec.active ? "rec-dot bg-[var(--danger)]" : "bg-[var(--text-muted)]"
              }`}
            />
            <span className="font-mono text-xl font-semibold tracking-tight text-[var(--text)] tabular-nums">
              {formatSeconds(rec.elapsed_s)}
            </span>
            <span className="text-xs font-medium text-[var(--text-secondary)]">
              {rec.state === "saving" ? "salvando…" : rec.paused ? "pausado" : rec.active ? "gravando" : "pronto"}
            </span>
          </div>

          <div className="flex items-center gap-2 text-[11px] text-[var(--text-muted)]">
            {rec.screen_monitor && (
              <span className="flex items-center gap-1 text-[var(--info)]">
                <Monitor className="h-3 w-3" /> Tela
              </span>
            )}
            {(rec.markers || 0) > 0 && (
              <span className="flex items-center gap-1 tabular-nums">
                <Flag className="h-3 w-3 text-[var(--warning)]" /> {rec.markers}
              </span>
            )}
          </div>
        </div>

        {/* Linha 2: medidores L/R */}
        <div className="mt-2.5 grid grid-cols-2 gap-3">
          <div className="flex items-center gap-1.5">
            <span className="text-[10px] font-semibold text-[var(--text-muted)]">L</span>
            <LevelMeter value={rec.levels?.L || 0} height={6} />
          </div>
          <div className="flex items-center gap-1.5">
            <span className="text-[10px] font-semibold text-[var(--text-muted)]">R</span>
            <LevelMeter value={rec.levels?.R || 0} height={6} />
          </div>
        </div>

        {/* Linha 3: controles compactos */}
        <div className="mt-3 flex items-center gap-1">
          <button
            type="button"
            title={rec.paused ? "Retomar" : "Pausar"}
            onClick={() => api.post("/api/recording/pause")}
            className="flex h-8 w-8 items-center justify-center rounded-lg text-[var(--text)] hover:bg-[var(--bg-hover)] cursor-pointer"
          >
            {rec.paused ? <Play className="h-4 w-4" /> : <Pause className="h-4 w-4" />}
          </button>
          <button
            type="button"
            title="Marcador rápido"
            onClick={() => setMarking((v) => !v)}
            className={`flex h-8 w-8 items-center justify-center rounded-lg cursor-pointer ${
              marking ? "bg-[var(--accent-soft)] text-[var(--accent)]" : "text-[var(--text)] hover:bg-[var(--bg-hover)]"
            }`}
          >
            <Flag className="h-4 w-4" />
          </button>
          <button
            type="button"
            title={rec.muted ? "Desmutar microfone" : "Mudo global"}
            onClick={() => api.post("/api/recording/mute")}
            className={`flex h-8 w-8 items-center justify-center rounded-lg cursor-pointer ${
              rec.muted ? "bg-[var(--accent)] text-[var(--on-accent)]" : "text-[var(--text)] hover:bg-[var(--bg-hover)]"
            }`}
          >
            {rec.muted ? <MicOff className="h-4 w-4" /> : <Mic className="h-4 w-4" />}
          </button>
          <button
            type="button"
            title="Abrir / recolher Drawer de Legendas"
            onClick={() => invokeTauri("toggle_overlay", { label: "drawer" })}
            className="flex h-8 w-8 items-center justify-center rounded-lg text-[var(--text)] hover:bg-[var(--bg-hover)] cursor-pointer"
          >
            <MessageSquareText className="h-4 w-4" />
          </button>
          <button
            type="button"
            title="Sugerir o que falar"
            onClick={() => invokeTauri("toggle_overlay", { label: "drawer" })}
            className="flex h-8 w-8 items-center justify-center rounded-lg text-[var(--accent)] hover:bg-[var(--accent-soft)] cursor-pointer"
          >
            <Lightbulb className="h-4 w-4" />
          </button>

          <button
            type="button"
            title="Parar e salvar"
            onClick={() => api.post("/api/recording/stop")}
            className="ml-1 flex h-8 items-center gap-1 rounded-lg bg-[var(--danger)] px-2.5 text-xs font-medium text-white hover:opacity-90 cursor-pointer"
          >
            <Square className="h-3 w-3 fill-current" /> Parar
          </button>

          <div className="flex-1" />

          <button
            type="button"
            title="Descartar gravação"
            onClick={() => setConfirmDiscard((v) => !v)}
            className="flex h-8 w-8 items-center justify-center rounded-lg text-[var(--text-muted)] hover:bg-[var(--danger-bg)] hover:text-[var(--danger)] cursor-pointer"
          >
            <Trash2 className="h-4 w-4" />
          </button>
        </div>

        {/* Marcador inline */}
        {marking && (
          <div className="mt-2.5 flex gap-1.5 border-t border-[var(--border)] pt-2.5">
            <input
              autoFocus
              value={note}
              onChange={(e) => setNote(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") submitMarker();
                if (e.key === "Escape") setMarking(false);
              }}
              placeholder="Nota do marcador (Enter salva)…"
              className="h-7 flex-1 rounded-md border border-[var(--border-strong)] bg-[var(--bg-app)] px-2 text-xs"
            />
          </div>
        )}

        {/* Confirmação de descarte inline (U-107) */}
        {confirmDiscard && (
          <div className="mt-2.5 flex items-center justify-between gap-2 rounded-lg bg-[var(--danger-bg)] px-2.5 py-2 text-xs">
            <span className="font-medium text-[var(--danger)]">Descartar esta gravação?</span>
            <div className="flex gap-1.5">
              <button
                type="button"
                onClick={() => setConfirmDiscard(false)}
                className="rounded bg-[var(--bg-surface)] px-2 py-0.5 font-medium text-[var(--text)] cursor-pointer"
              >
                Continuar
              </button>
              <button
                type="button"
                onClick={async () => {
                  await api.post("/api/recording/cancel");
                  setConfirmDiscard(false);
                }}
                className="rounded bg-[var(--danger)] px-2 py-0.5 font-medium text-white cursor-pointer"
              >
                Descartar
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
