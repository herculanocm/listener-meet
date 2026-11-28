import { useEffect, useRef, useState } from "react";
import {
  Flag,
  Headphones,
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
import type { DeviceSnapshot, RecordingState } from "../api/types";
import { LevelMeter } from "../components/Primitives";
import { formatSeconds } from "../lib/format";

function quantLevel(v?: number): number {
  return Math.round(Math.sqrt(Math.max(0, v || 0)) * 25);
}

export function RecordingIslandOverlay() {
  const [rec, setRec] = useState<RecordingState>({ state: "idle", active: false });
  const [devices, setDevices] = useState<DeviceSnapshot | null>(null);
  const [panel, setPanel] = useState<"none" | "mark" | "screen" | "devices" | "discard">("none");
  const [note, setNote] = useState("");
  const lastTickRef = useRef(0);
  const containerRef = useRef<HTMLDivElement | null>(null);
  const lastHRef = useRef(0);

  const refreshDevices = () => api.get<DeviceSnapshot>("/api/devices").then(setDevices).catch(() => {});

  useEffect(() => {
    document.documentElement.classList.add("overlay-transparent");
    document.body.classList.add("overlay-transparent");
    api.get<RecordingState>("/api/recording/state").then(setRec).catch(() => {});
    refreshDevices();
    let unsub: (() => void) | null = null;
    subscribeEvents((name, data) => {
      if (name === "recording.state") {
        lastTickRef.current = performance.now();
        setRec(data as unknown as RecordingState);
      } else if (name === "screen.state") {
        setRec((prev) => ({ ...prev, ...(data as Partial<RecordingState>) }));
      } else if (name === "recording.tick") {
        const patch = data as Partial<RecordingState>;
        const now = performance.now();
        setRec((prev) => {
          const statusChanged =
            !prev.active ||
            patch.paused !== prev.paused ||
            patch.muted !== prev.muted ||
            patch.markers !== prev.markers;
          if (!statusChanged && now - lastTickRef.current < 250) return prev;
          const nextSec = Math.floor(patch.elapsed_s ?? prev.elapsed_s ?? 0);
          const prevSec = Math.floor(prev.elapsed_s ?? 0);
          const levelChanged =
            quantLevel(patch.levels?.L) !== quantLevel(prev.levels?.L) ||
            quantLevel(patch.levels?.R) !== quantLevel(prev.levels?.R);
          if (!statusChanged && nextSec === prevSec && !levelChanged) return prev;
          lastTickRef.current = now;
          return { ...prev, ...patch, active: true };
        });
      }
    }).then((fn) => {
      unsub = fn;
    });
    return () => {
      document.documentElement.classList.remove("overlay-transparent");
      document.body.classList.remove("overlay-transparent");
      unsub?.();
    };
  }, []);

  useEffect(() => {
    const el = containerRef.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const syncSize = () => {
      const nextH = Math.ceil(el.getBoundingClientRect().height);
      if (nextH > 0 && Math.abs(nextH - lastHRef.current) >= 4) {
        lastHRef.current = nextH;
        void invokeTauri("resize_overlay", { label: "island", width: 364, height: nextH }).catch(() => {});
      }
    };
    syncSize();
    const ro = new ResizeObserver(syncSize);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const submitMarker = async () => {
    await api.post("/api/recording/mark", { note });
    setNote("");
    setPanel("none");
  };

  const togglePanel = (target: "mark" | "screen" | "devices" | "discard") => {
    if (target !== "mark" && target !== "discard") refreshDevices();
    setPanel((prev) => (prev === target ? "none" : target));
  };

  const screenActive = ["starting", "recording", "paused", "lost", "failing"].includes(rec.screen_state || "");
  const screenWarn = rec.screen_state === "lost" || rec.screen_state === "failing";

  return (
    <div ref={containerRef} className="p-1.5 select-none">
      <div className="w-full rounded-2xl border border-[var(--border-strong)] bg-[var(--bg-elevated)] p-3 shadow-[var(--shadow-float)]">
        <div data-tauri-drag-region className="flex cursor-grab items-center justify-between gap-2 active:cursor-grabbing">
          <div className="flex items-center gap-2.5">
            <span
              className={`h-2.5 w-2.5 rounded-full ${
                rec.paused ? "bg-[var(--warning)]" : rec.active ? "bg-[var(--danger)] ring-2 ring-[var(--danger)]/25" : "bg-[var(--text-muted)]"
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
            {(screenActive || rec.screen_label) && (
              <span className={`flex items-center gap-1 ${screenWarn ? "text-[var(--warning)]" : "text-[var(--info)]"}`}>
                <Monitor className="h-3 w-3" /> {rec.screen_label || "Tela"}
              </span>
            )}
            {(rec.markers || 0) > 0 && (
              <span className="flex items-center gap-1 tabular-nums">
                <Flag className="h-3 w-3 text-[var(--warning)]" /> {rec.markers}
              </span>
            )}
          </div>
        </div>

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

        <div className="mt-3 flex items-center gap-1">
          <button type="button" title={rec.paused ? "Retomar" : "Pausar"} onClick={() => api.post("/api/recording/pause")}
                  className="flex h-8 w-8 items-center justify-center rounded-lg text-[var(--text)] hover:bg-[var(--bg-hover)] cursor-pointer">
            {rec.paused ? <Play className="h-4 w-4" /> : <Pause className="h-4 w-4" />}
          </button>
          <button type="button" title="Marcador rápido" onClick={() => togglePanel("mark")}
                  className={`flex h-8 w-8 items-center justify-center rounded-lg cursor-pointer ${
                    panel === "mark" ? "bg-[var(--accent-soft)] text-[var(--accent)]" : "text-[var(--text)] hover:bg-[var(--bg-hover)]"
                  }`}>
            <Flag className="h-4 w-4" />
          </button>
          <button type="button" title={rec.muted ? "Desmutar microfone" : "Mudo global"} onClick={() => api.post("/api/recording/mute")}
                  className={`flex h-8 w-8 items-center justify-center rounded-lg cursor-pointer ${
                    rec.muted ? "bg-[var(--accent)] text-[var(--on-accent)]" : "text-[var(--text)] hover:bg-[var(--bg-hover)]"
                  }`}>
            {rec.muted ? <MicOff className="h-4 w-4" /> : <Mic className="h-4 w-4" />}
          </button>
          <button type="button" title="Dispositivos de áudio" onClick={() => togglePanel("devices")}
                  className={`flex h-8 w-8 items-center justify-center rounded-lg cursor-pointer ${
                    panel === "devices" ? "bg-[var(--accent-soft)] text-[var(--accent)]" : "text-[var(--text)] hover:bg-[var(--bg-hover)]"
                  }`}>
            <Headphones className="h-4 w-4" />
          </button>
          <button type="button" title="Gravar / trocar tela" onClick={() => togglePanel("screen")}
                  className={`flex h-8 w-8 items-center justify-center rounded-lg cursor-pointer ${
                    panel === "screen" || screenActive ? "bg-[var(--info-bg)] text-[var(--info)]" : "text-[var(--text)] hover:bg-[var(--bg-hover)]"
                  }`}>
            <Monitor className="h-4 w-4" />
          </button>
          <button type="button" title="Abrir / recolher Drawer de Legendas" onClick={() => void invokeTauri("toggle_overlay", { label: "drawer" }).catch(() => {})}
                  className="flex h-8 w-8 items-center justify-center rounded-lg text-[var(--text)] hover:bg-[var(--bg-hover)] cursor-pointer">
            <MessageSquareText className="h-4 w-4" />
          </button>
          <button type="button" title="Sugerir o que falar" onClick={() => void invokeTauri("toggle_overlay", { label: "drawer" }).catch(() => {})}
                  className="flex h-8 w-8 items-center justify-center rounded-lg text-[var(--accent)] hover:bg-[var(--accent-soft)] cursor-pointer">
            <Lightbulb className="h-4 w-4" />
          </button>

          <button type="button" title="Parar e salvar" onClick={() => api.post("/api/recording/stop")}
                  className="ml-0.5 flex h-8 items-center gap-1 rounded-lg bg-[var(--danger)] px-2 text-xs font-medium text-white hover:opacity-90 cursor-pointer">
            <Square className="h-3 w-3 fill-current" /> Parar
          </button>
          <div className="flex-1" />
          <button type="button" title="Descartar gravação" onClick={() => togglePanel("discard")}
                  className="flex h-8 w-8 items-center justify-center rounded-lg text-[var(--text-muted)] hover:bg-[var(--danger-bg)] hover:text-[var(--danger)] cursor-pointer">
            <Trash2 className="h-4 w-4" />
          </button>
        </div>

        {panel === "mark" && (
          <div className="mt-2.5 flex gap-1.5 border-t border-[var(--border)] pt-2.5">
            <input autoFocus value={note} onChange={(e) => setNote(e.target.value)} placeholder="Nota do marcador (Enter salva)…"
                   onKeyDown={(e) => { if (e.key === "Enter") submitMarker(); if (e.key === "Escape") setPanel("none"); }}
                   className="h-7 flex-1 rounded-md border border-[var(--border-strong)] bg-[var(--bg-app)] px-2 text-xs" />
          </div>
        )}

        {panel === "screen" && (
          <div className="mt-2.5 space-y-1.5 border-t border-[var(--border)] pt-2.5 text-xs">
            {(devices?.monitors || []).map((m) => (
              <button key={m.key} type="button"
                      onClick={() => api.post("/api/recording/screen", { monitor_key: m.key }).then(() => setPanel("none"))}
                      className={`block w-full truncate rounded-md px-2 py-1 text-left cursor-pointer ${
                        rec.screen_monitor === m.key ? "bg-[var(--bg-selected)] text-[var(--accent)]" : "hover:bg-[var(--bg-hover)] text-[var(--text)]"
                      }`}>
                {m.label}
              </button>
            ))}
            {screenActive && (
              <button type="button" onClick={() => api.post("/api/recording/screen", { action: "stop" }).then(() => setPanel("none"))}
                      className="block w-full rounded-md bg-[var(--bg-subtle)] px-2 py-1 text-left text-[var(--danger)] hover:bg-[var(--danger-bg)] cursor-pointer">
                Parar só a tela
              </button>
            )}
          </div>
        )}

        {panel === "devices" && (
          <div className="mt-2.5 space-y-1.5 border-t border-[var(--border)] pt-2.5 text-xs">
            <select defaultValue="" onChange={(e) => e.target.value && api.post("/api/recording/devices", { mic_device_id: e.target.value })}
                    className="h-7 w-full rounded-md border border-[var(--border-strong)] bg-[var(--bg-app)] px-2 text-xs">
              <option value="" disabled>Trocar microfone…</option>
              <option value="follow">Padrão do sistema</option>
              {(devices?.mics || []).map((m) => <option key={m.id} value={m.id}>{m.name}</option>)}
            </select>
            <select defaultValue="" onChange={(e) => {
              const v = e.target.value;
              if (v === "system") api.post("/api/recording/devices", { source_kind: "system", output_id: "", source_label: "Sistema inteiro" });
              else if (v.startsWith("app:")) {
                const app = devices?.apps.find((a) => a.pid === Number(v.slice(4)));
                if (app) api.post("/api/recording/devices", { source_kind: "app", source_pid: app.pid, source_exe: app.exe, source_label: app.title || app.exe });
              }
            }} className="h-7 w-full rounded-md border border-[var(--border-strong)] bg-[var(--bg-app)] px-2 text-xs">
              <option value="" disabled>Saída: {rec.source_label || "manter"}</option>
              <option value="system">Sistema inteiro</option>
              {(devices?.apps || []).map((a) => <option key={a.pid} value={`app:${a.pid}`}>{a.exe}</option>)}
            </select>
          </div>
        )}

        {panel === "discard" && (
          <div className="mt-2.5 flex items-center justify-between gap-2 rounded-lg bg-[var(--danger-bg)] px-2.5 py-2 text-xs">
            <span className="font-medium text-[var(--danger)]">Descartar esta gravação?</span>
            <div className="flex gap-1.5">
              <button type="button" onClick={() => setPanel("none")}
                      className="rounded bg-[var(--bg-surface)] px-2 py-0.5 font-medium text-[var(--text)] cursor-pointer">Continuar</button>
              <button type="button" onClick={async () => { await api.post("/api/recording/cancel"); setPanel("none"); }}
                      className="rounded bg-[var(--danger)] px-2 py-0.5 font-medium text-white cursor-pointer">Descartar</button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
