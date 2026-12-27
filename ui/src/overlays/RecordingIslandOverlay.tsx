import { useCallback, useEffect, useRef, useState, type RefObject } from "react";
import { AlertTriangle, Flag, Headphones, Mic, MicOff, Monitor, Pause, Play, RotateCcw, Square, Trash2, X } from "lucide-react";
import { api, getConnectionState, invokeTauri, onEvent } from "../api/client";
import type { DeviceSnapshot, RecordingState } from "../api/types";
import { LevelMeter } from "../components/Primitives";
import { ReconnectingBanner } from "../components/ReconnectingBanner";
import { formatActionError, isAbortError } from "../lib/actionError";
import { formatSeconds } from "../lib/format";
import { deviceLostMessage, recordingStore, setIslandVisible, startRecordingFeed, useRecording } from "../state/recording";
import { IslandSubPanel, type IslandViewState, type PanelKind } from "./IslandPanels";
import { useOverlayTheme } from "./overlayTheme";

const EMPTY_LOST: readonly string[] = [];

function sameLostChannels(a: readonly string[], b: readonly string[]): boolean {
  return a.length === b.length && a.every((v, i) => v === b[i]);
}

function selectIslandState(s: RecordingState): IslandViewState {
  return {
    state: s.state,
    active: s.active,
    paused: Boolean(s.paused),
    muted: Boolean(s.muted),
    retry_unmute: Boolean(s.retry_unmute),
    capture_failed: Boolean(s.capture_failed),
    capture_warning: s.capture_warning || "",
    mute_warning: s.mute_warning || "",
    markers: s.markers || 0,
    screen_state: s.screen_state || "",
    screen_label: s.screen_label || "",
    screen_monitor: s.screen_monitor ?? null,
    mic_device_id: s.mic_device_id || "follow",
    mic_label: s.mic_label || "",
    source_kind: s.source_kind || "system",
    source_pid: s.source_pid ?? null,
    output_id: s.output_id || "",
    source_label: s.source_label || "",
    lost_channels: s.lost_channels && s.lost_channels.length > 0 ? s.lost_channels : EMPTY_LOST,
  };
}

function sameIslandState(a: IslandViewState, b: IslandViewState): boolean {
  return (
    a.state === b.state && a.active === b.active && a.paused === b.paused && a.muted === b.muted &&
    a.capture_failed === b.capture_failed && a.capture_warning === b.capture_warning &&
    a.retry_unmute === b.retry_unmute && a.mute_warning === b.mute_warning &&
    a.markers === b.markers && a.screen_state === b.screen_state && a.screen_label === b.screen_label &&
    a.screen_monitor === b.screen_monitor && a.mic_device_id === b.mic_device_id && a.mic_label === b.mic_label &&
    a.source_kind === b.source_kind && a.source_pid === b.source_pid && a.output_id === b.output_id &&
    a.source_label === b.source_label && sameLostChannels(a.lost_channels, b.lost_channels)
  );
}

// Atualiza largura e cor semântica do medidor via DOM sem re-renderizar a ilha (F6.3, 1H.2, U-211)
function applyMeterRef(el: HTMLDivElement | null, value: number | undefined): void {
  if (!el) return;
  const pct = Math.min(100, Math.max(0, Math.round(Math.sqrt(Math.max(0, value || 0)) * 100)));
  const color = pct > 97 ? "var(--meter-clip)" : pct >= 85 ? "var(--meter-hot)" : "var(--meter-ok)";
  el.style.setProperty("--level", String(pct / 100));
  el.style.background = color;
  el.parentElement?.setAttribute("aria-valuenow", String(pct));
}

function IslandHeader({ rec, clockRef, screenActive }: {
  rec: IslandViewState;
  clockRef: RefObject<HTMLSpanElement | null>;
  screenActive: boolean;
}) {
  const screenWarn = rec.screen_state === "lost" || rec.screen_state === "failing";
  const dotClass = rec.paused ? "bg-[var(--status-paused)]" : rec.active ? "bg-[var(--status-recording)]" : "bg-[var(--status-done)]";
  const statusLabel = rec.state === "saving" ? "salvando…" : rec.capture_failed ? "interrompida" : rec.paused ? "pausado" : rec.active ? "gravando" : "pronto";

  return (
    <div data-tauri-drag-region className="flex cursor-grab items-center justify-between gap-2 active:cursor-grabbing">
      <div className="flex items-center gap-2">
        <span className={`h-2.5 w-2.5 shrink-0 rounded-full ${dotClass}`} />
        <span
          ref={clockRef}
          data-testid="island-clock"
          className="font-[var(--font-display)] text-xl leading-7 font-semibold tracking-tight text-[var(--text)] tabular-nums"
        >
          {formatSeconds(recordingStore.get().elapsed_s)}
        </span>
        <span className="text-xs leading-4 font-medium text-[var(--text-secondary)]">{statusLabel}</span>
      </div>
      <div className="flex items-center gap-2 text-xs leading-4 text-[var(--text-muted)]">
        {(screenActive || rec.screen_label) && (
          <span className={`flex items-center gap-1 ${screenWarn ? "text-[var(--warning)]" : "text-[var(--info)]"}`}>
            <Monitor className="h-3.5 w-3.5" /> {rec.screen_label || "Tela"}
          </span>
        )}
        {rec.markers > 0 && (
          <span className="flex items-center gap-1 tabular-nums">
            <Flag className="h-3.5 w-3.5 text-[var(--warning)]" /> {rec.markers}
          </span>
        )}
      </div>
    </div>
  );
}

function IslandMeters({ micBarRef, meetBarRef, muted }: {
  micBarRef: RefObject<HTMLDivElement | null>;
  meetBarRef: RefObject<HTMLDivElement | null>;
  muted: boolean;
}) {
  return (
    <div className="mt-2.5 grid grid-cols-2 gap-3">
      <div className="flex items-center gap-1.5">
        <Mic className={`h-3.5 w-3.5 shrink-0 ${muted ? "text-[var(--warning)]" : "text-[var(--channel-mic)]"}`} aria-hidden="true" />
        <span className="shrink-0 text-xs leading-4 font-medium text-[var(--text-secondary)]">Você</span>
        <LevelMeter value={0} height={6} barRef={micBarRef} />
      </div>
      <div className="flex items-center gap-1.5">
        <Headphones className="h-3.5 w-3.5 shrink-0 text-[var(--channel-meeting)]" aria-hidden="true" />
        <span className="shrink-0 text-xs leading-4 font-medium text-[var(--text-secondary)]">Reunião</span>
        <LevelMeter value={0} height={6} barRef={meetBarRef} />
      </div>
    </div>
  );
}

const ICON_BTN_CLS = "flex h-8 w-8 shrink-0 items-center justify-center rounded-[4px] transition-colors cursor-pointer";
const IDLE_CLS = "text-[var(--text)] hover:bg-[var(--bg-hover)]";
const ACTIVE_CLS = "bg-[var(--accent-soft)] text-[var(--accent)]";

function IslandControls({ rec, panel, screenActive, onTogglePanel, onRunAction }: {
  rec: IslandViewState; panel: PanelKind; screenActive: boolean;
  onTogglePanel: (target: Exclude<PanelKind, "none">) => void;
  onRunAction: (label: string, fn: () => Promise<void>) => void;
}) {
  const mutedCls = rec.muted ? "bg-[var(--warning-bg)] text-[var(--warning)]" : IDLE_CLS;
  const screenCls = panel === "screen" || screenActive ? "bg-[var(--info-bg)] text-[var(--info)]" : IDLE_CLS;
  return (
    <div className="mt-3 flex items-center gap-1">
      <button type="button" title={rec.paused ? "Retomar" : "Pausar"} className={`${ICON_BTN_CLS} ${IDLE_CLS}`}
        onClick={() => onRunAction(rec.paused ? "retomar a gravação" : "pausar a gravação", async () => { await api.post("/api/recording/pause"); })}>
        {rec.paused ? <Play className="h-4 w-4" /> : <Pause className="h-4 w-4" />}
      </button>
      <button type="button" title="Marcador rápido" onClick={() => onTogglePanel("mark")} className={`${ICON_BTN_CLS} ${panel === "mark" ? ACTIVE_CLS : IDLE_CLS}`}>
        <Flag className="h-4 w-4" />
      </button>
      <button type="button" title={rec.retry_unmute ? "Tentar reativar o microfone" : rec.muted ? "Desmutar microfone" : "Mudo global"} className={`${ICON_BTN_CLS} ${mutedCls}`}
        onClick={() => onRunAction(rec.muted || rec.retry_unmute ? "desmutar o microfone" : "silenciar o microfone", async () => { await api.post("/api/recording/mute"); })}>
        {rec.muted ? <MicOff className="h-4 w-4" /> : <Mic className="h-4 w-4" />}
      </button>
      <button type="button" title="Dispositivos de áudio" onClick={() => onTogglePanel("devices")} className={`${ICON_BTN_CLS} ${panel === "devices" ? ACTIVE_CLS : IDLE_CLS}`}>
        <Headphones className="h-4 w-4" />
      </button>
      <button type="button" title="Gravar / trocar tela" onClick={() => onTogglePanel("screen")} className={`${ICON_BTN_CLS} ${screenCls}`}>
        <Monitor className="h-4 w-4" />
      </button>
      <button type="button" title="Parar e salvar"
        onClick={() => onRunAction("parar a gravação", async () => { await api.post("/api/recording/stop"); })}
        className="ml-0.5 flex h-8 shrink-0 items-center gap-1 rounded-[4px] bg-[var(--danger-fill)] px-2.5 text-xs leading-4 font-medium text-[var(--on-danger)] hover:opacity-90 cursor-pointer">
        <Square className="h-3 w-3 fill-current" /> Parar
      </button>
      <div className="flex-1" />
      <button type="button" title="Descartar gravação" onClick={() => onTogglePanel("discard")} className={`${ICON_BTN_CLS} text-[var(--text-muted)] hover:bg-[var(--danger-bg)] hover:text-[var(--danger-text)]`}>
        <Trash2 className="h-4 w-4" />
      </button>
    </div>
  );
}

function useIslandRefsSync(
  clockRef: RefObject<HTMLSpanElement | null>,
  micBarRef: RefObject<HTMLDivElement | null>,
  meetBarRef: RefObject<HTMLDivElement | null>,
) {
  useEffect(() => {
    document.documentElement.classList.add("overlay-transparent");
    document.body.classList.add("overlay-transparent");
    const stopFeed = startRecordingFeed();

    // Atualiza relógio e medidores diretamente no DOM a cada tick (F6.3, 1H.2)
    const syncLiveRefs = () => {
      const s = recordingStore.get();
      if (clockRef.current) {
        const nextClock = formatSeconds(s.elapsed_s);
        if (clockRef.current.textContent !== nextClock) clockRef.current.textContent = nextClock;
      }
      applyMeterRef(micBarRef.current, s.levels?.L);
      applyMeterRef(meetBarRef.current, s.levels?.R);
    };
    syncLiveRefs();
    const unsubStore = recordingStore.subscribe(syncLiveRefs);
    return () => {
      document.documentElement.classList.remove("overlay-transparent");
      document.body.classList.remove("overlay-transparent");
      unsubStore();
      stopFeed();
    };
  }, [clockRef, micBarRef, meetBarRef]);
}

function useIslandResize(containerRef: RefObject<HTMLDivElement | null>) {
  const lastHRef = useRef(0);
  useEffect(() => {
    const el = containerRef.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const syncSize = () => {
      const nextH = Math.ceil(el.getBoundingClientRect().height);
      if (nextH > 0 && Math.abs(nextH - lastHRef.current) >= 4) {
        lastHRef.current = nextH;
        void invokeTauri("resize_overlay", { label: "island", width: 384, height: nextH }).catch(() => {});
      }
    };
    syncSize();
    const ro = new ResizeObserver(syncSize);
    ro.observe(el);
    return () => ro.disconnect();
  }, [containerRef]);
}

function useIslandReconnecting(): boolean {
  const [reconnecting, setReconnecting] = useState<boolean>(() => !getConnectionState().connected);
  useEffect(() => {
    const offConn = onEvent("connection.state", (d) => setReconnecting(d.connected === false));
    const offResync = onEvent("resync", () => setReconnecting(false));
    return () => { offConn(); offResync(); };
  }, []);
  return reconnecting;
}

// Linha de alerta de canal desconectado na ilha (F6.6, U-219)
function IslandDeviceAlert({ lostChannels }: { lostChannels: readonly string[] }) {
  const msgs = lostChannels.map(deviceLostMessage).filter((m): m is string => Boolean(m));
  if (msgs.length === 0) return null;

  return (
    <div
      role="alert"
      data-testid="island-device-alert"
      className="mt-2.5 space-y-1 rounded-[6px] border border-[var(--stroke-card)] bg-[var(--warning-bg)] px-2.5 py-1.5 text-xs leading-4 font-medium text-[var(--warning)]"
    >
      {msgs.map((msg) => (
        <div key={msg} className="flex items-start gap-1.5">
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
          <span>{msg}</span>
        </div>
      ))}
    </div>
  );
}

// Compartilha visibilidade da ilha entre janelas para o toast só disparar com a ilha recolhida (F6.6, D-144)
function useIslandVisibilityFlag(): void {
  useEffect(() => {
    const sync = () => setIslandVisible(document.visibilityState !== "hidden");
    const markHidden = () => setIslandVisible(false);
    sync();
    document.addEventListener("visibilitychange", sync);
    window.addEventListener("pagehide", markHidden);
    window.addEventListener("beforeunload", markHidden);
    return () => {
      document.removeEventListener("visibilitychange", sync);
      window.removeEventListener("pagehide", markHidden);
      window.removeEventListener("beforeunload", markHidden);
      markHidden();
    };
  }, []);
}

function IslandActionError({
  error, onDismiss,
}: {
  error: { message: string; retry?: () => void } | null;
  onDismiss: () => void;
}) {
  if (!error) return null;
  return (
    <div
      role="alert"
      data-testid="island-action-error"
      className="mt-2.5 flex items-start justify-between gap-2 rounded-[6px] border border-[var(--stroke-card)] bg-[var(--danger-bg)] px-2.5 py-1.5 text-xs leading-4 text-[var(--danger-text)]"
    >
      <div className="flex min-w-0 items-start gap-1.5">
        <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" />
        <span className="break-words">{error.message}</span>
      </div>
      <div className="flex shrink-0 items-center gap-1">
        {error.retry && (
          <button
            type="button"
            onClick={error.retry}
            title="Tentar de novo"
            className="flex items-center gap-1 rounded-[4px] bg-[var(--bg-surface)] px-1.5 py-0.5 font-medium text-[var(--text)] hover:bg-[var(--bg-hover)] cursor-pointer"
          >
            <RotateCcw className="h-3 w-3" /> Tentar de novo
          </button>
        )}
        <button type="button" onClick={onDismiss} title="Fechar aviso" className="rounded-[4px] p-0.5 hover:bg-[var(--bg-hover)] cursor-pointer">
          <X className="h-3 w-3" />
        </button>
      </div>
    </div>
  );
}

function useIslandPanelDevices(
  panel: PanelKind,
  onError: (label: string, err: unknown, retry?: () => void) => void,
  clearError: () => void,
): DeviceSnapshot | null {
  const [devices, setDevices] = useState<DeviceSnapshot | null>(null);
  const [reloadNonce, setReloadNonce] = useState(0);
  useEffect(() => {
    if (panel !== "devices") return;
    return onEvent("devices.changed", () => setReloadNonce((n) => n + 1));
  }, [panel]);
  useEffect(() => {
    if (panel !== "devices" && panel !== "screen") return;
    const ctrl = new AbortController();
    clearError();
    // F6.6 (D): busca /api/devices sempre ao abrir o painel, inclusive durante a gravação.
    void api.get<DeviceSnapshot>("/api/devices", { signal: ctrl.signal })
      .then((snap) => { if (!ctrl.signal.aborted) setDevices(snap); })
      .catch((err) => {
        if (!ctrl.signal.aborted && !isAbortError(err)) {
          onError("listar os dispositivos", err, () => setReloadNonce((n) => n + 1));
        }
      });
    return () => ctrl.abort();
  }, [clearError, onError, panel, reloadNonce]);
  return devices;
}

function useIslandActionState() {
  const [actionError, setActionError] = useState<{ message: string; retry?: () => void } | null>(null);
  const clearError = useCallback(() => setActionError(null), []);
  const reportError = useCallback((label: string, err: unknown, retry?: () => void) => {
    setActionError({ message: formatActionError(label, err), retry });
  }, []);
  const runAction = useCallback((label: string, fn: () => Promise<void>) => {
    setActionError(null);
    void fn().catch((err) => reportError(label, err, () => runAction(label, fn)));
  }, [reportError]);
  return { actionError, clearError, reportError, runAction };
}

export function RecordingIslandOverlay() {
  useOverlayTheme();
  const rec = useRecording(selectIslandState, sameIslandState);
  const reconnecting = useIslandReconnecting();
  const [panel, setPanel] = useState<PanelKind>("none");
  const [note, setNote] = useState("");
  const act = useIslandActionState();
  const devices = useIslandPanelDevices(panel, act.reportError, act.clearError);
  const clockRef = useRef<HTMLSpanElement | null>(null);
  const micBarRef = useRef<HTMLDivElement | null>(null);
  const meetBarRef = useRef<HTMLDivElement | null>(null);
  const containerRef = useRef<HTMLDivElement | null>(null);

  useIslandRefsSync(clockRef, micBarRef, meetBarRef);
  useIslandResize(containerRef);
  useIslandVisibilityFlag();

  const togglePanel = (target: Exclude<PanelKind, "none">) => setPanel((prev) => (prev === target ? "none" : target));
  const submitMarker = () => {
    const currentNote = note;
    act.runAction("salvar o marcador", async () => {
      await api.post("/api/recording/mark", { note: currentNote });
      setNote(""); setPanel("none");
    });
  };
  const screenActive = ["starting", "recording", "paused", "lost", "failing"].includes(rec.screen_state);

  return (
    <div ref={containerRef} className="p-4 select-none">
      <div className="w-full rounded-[8px] border border-[var(--stroke-card)] bg-[var(--overlay-bg)] p-3 shadow-[var(--shadow-overlay)]">
        {reconnecting && <ReconnectingBanner compact />}
        <IslandHeader rec={rec} clockRef={clockRef} screenActive={screenActive} />
        <IslandMeters micBarRef={micBarRef} meetBarRef={meetBarRef} muted={rec.muted} />
        <IslandControls rec={rec} panel={panel} screenActive={screenActive} onTogglePanel={togglePanel} onRunAction={act.runAction} />
        <IslandActionError error={act.actionError} onDismiss={act.clearError} />
        {rec.capture_warning && <p role="alert" className="mt-2 text-xs text-[var(--danger-text)]">{rec.capture_warning}</p>}
        {rec.mute_warning && <p role="alert" className="mt-2 text-xs text-[var(--danger-text)]">{rec.mute_warning}</p>}
        <IslandDeviceAlert lostChannels={rec.lost_channels} />
        <IslandSubPanel
          panel={panel} rec={rec} devices={devices} screenActive={screenActive}
          note={note} onNoteChange={setNote} onSubmitMarker={submitMarker}
          onRunAction={act.runAction} onClose={() => setPanel("none")}
        />
      </div>
    </div>
  );
}
