import { useRef, useState } from "react";
import { Headphones, Mic, Monitor, RefreshCw, Square } from "lucide-react";
import { api } from "../api/client";
import type { DeviceSnapshot, DeviceSwitchResult, RecordingState } from "../api/types";
import { Badge, Button, Card, InlineError, LevelMeter, type Tone } from "../components/Primitives";
import { formatActionError } from "../lib/actionError";
import { formatSeconds } from "../lib/format";
import { recordingStore } from "../state/recording";

const REFRESH_THROTTLE_MS = 1500;
const SELECT_CLS = "h-8 w-full min-w-0 rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-app)] px-2.5 text-xs text-[var(--text)] disabled:opacity-50";

interface ActionError { message: string; retry?: () => void; }

function healthTone(health: string | undefined, muted?: boolean): Tone {
  if (muted) return "warning";
  const norm = (health || "ok").toLowerCase();
  if (norm === "ok") return "success";
  if (norm.includes("err") || norm.includes("fail") || norm.includes("clip")) return "danger";
  if (norm.includes("warn") || norm.includes("low") || norm.includes("silent")) return "warning";
  return "neutral";
}

function resolveCurrentSourceValue(recording: RecordingState): string {
  if (recording.source_kind === "app" && recording.source_pid) return `app:${recording.source_pid}`;
  if (recording.output_id) return `out:${recording.output_id}`;
  return "system:";
}

function hasSourceOption(value: string, devices: DeviceSnapshot): boolean {
  if (value === "system:") return true;
  if (value.startsWith("out:")) return devices.outputs.some((o) => `out:${o.id}` === value);
  if (value.startsWith("app:")) return devices.apps.some((a) => `app:${a.pid}` === value);
  return false;
}

function assertDeviceSwitchOk(res: DeviceSwitchResult, fallback: string): void {
  if (res.ok === false || res.mic?.ok === false || res.source_switched === false) {
    throw new Error(res.error || res.mic?.message || fallback);
  }
}

function ChannelProgress({ recording, channel }: { recording: RecordingState; channel: "L" | "R" }) {
  const processed = recording.processed_ms?.[channel];
  const saved = recording.persisted_ms?.[channel];
  if (processed == null || saved == null) return null;
  return (
    <div className="mt-1 text-xs tabular-nums text-[var(--text-muted)]">
      Processado até {formatSeconds(processed / 1000)} · Salvo até {formatSeconds(saved / 1000)}
    </div>
  );
}

function ChannelMeters({ recording }: { recording: RecordingState }) {
  return (
    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
      <div className="rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-app)] p-3">
        <div className="mb-1.5 flex items-center justify-between gap-2 text-xs leading-4">
          <span className="truncate font-medium text-[var(--text)]">Microfone ({recording.mic_label || "você"})</span>
          <Badge tone={healthTone(recording.health?.L, recording.muted)}>
            {recording.mute_warning ? "Verificar mudo" : recording.muted ? "Mudo" : recording.health?.L || "ok"}
          </Badge>
        </div>
        <LevelMeter value={recording.levels?.L || 0} height={8} />
        <ChannelProgress recording={recording} channel="L" />
      </div>
      <div className="rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-app)] p-3">
        <div className="mb-1.5 flex items-center justify-between gap-2 text-xs leading-4">
          <span className="truncate font-medium text-[var(--text)]">Saída ({recording.source_label || "Sistema inteiro"})</span>
          <Badge tone={healthTone(recording.health?.R)}>{recording.health?.R || "ok"}</Badge>
        </div>
        <LevelMeter value={recording.levels?.R || 0} height={8} />
        <ChannelProgress recording={recording} channel="R" />
      </div>
    </div>
  );
}

function MicSwitcherField({
  recording, devices, switching, onFocusRefresh, onSwitchMic,
}: {
  recording: RecordingState; devices: DeviceSnapshot; switching: boolean;
  onFocusRefresh: () => void; onSwitchMic: (id: string) => void;
}) {
  const currentMic = recording.mic_device_id || "follow";
  const hasCurrent = currentMic === "follow" || devices.mics.some((m) => m.id === currentMic);
  const defMic = devices.mics.find((m) => m.is_default);
  const followLabel = defMic ? `Padrão do sistema (acompanhar — ${defMic.name})` : "Padrão do sistema (acompanhar)";

  return (
    <label className="block min-w-0 text-xs leading-4">
      <span className="mb-1 flex items-center gap-1 font-medium text-[var(--text-secondary)]">
        <Mic className="h-3.5 w-3.5" /> Trocar microfone agora
      </span>
      <select
        data-testid="active-mic-select" value={currentMic} disabled={switching}
        onFocus={onFocusRefresh} onMouseDown={onFocusRefresh} className={SELECT_CLS}
        onChange={(e) => { if (e.target.value && e.target.value !== currentMic) onSwitchMic(e.target.value); }}
      >
        <option value="follow">{followLabel}</option>
        {!hasCurrent && <option value={currentMic}>{recording.mic_label || "Microfone atual"}</option>}
        {devices.mics.map((m) => <option key={m.id} value={m.id}>{m.name}</option>)}
      </select>
    </label>
  );
}

function SourceSwitcherField({
  recording, devices, switching, onFocusRefresh, onSwitchSource,
}: {
  recording: RecordingState; devices: DeviceSnapshot; switching: boolean;
  onFocusRefresh: () => void; onSwitchSource: (val: string) => void;
}) {
  const currentSource = resolveCurrentSourceValue(recording);
  const hasCurrent = hasSourceOption(currentSource, devices);
  const defOut = devices.outputs.find((o) => o.is_default);
  const systemLabel = defOut ? `Sistema inteiro (padrão — ${defOut.name})` : "Sistema inteiro (padrão)";

  return (
    <label className="block min-w-0 text-xs leading-4">
      <span className="mb-1 flex items-center gap-1 font-medium text-[var(--text-secondary)]">
        <Headphones className="h-3.5 w-3.5" /> Trocar saída / app
      </span>
      <select
        data-testid="active-output-select" value={currentSource} disabled={switching}
        onFocus={onFocusRefresh} onMouseDown={onFocusRefresh} className={SELECT_CLS}
        onChange={(e) => { if (e.target.value && e.target.value !== currentSource) onSwitchSource(e.target.value); }}
      >
        <option value="system:">{systemLabel}</option>
        {!hasCurrent && <option value={currentSource}>{recording.source_label || "Saída atual"}</option>}
        {devices.outputs.map((o) => <option key={o.id} value={`out:${o.id}`}>Saída: {o.name}</option>)}
        {devices.apps.map((a) => <option key={`${a.pid}-${a.exe}`} value={`app:${a.pid}`}>App: {a.exe}</option>)}
      </select>
    </label>
  );
}

function DeviceSwitchers({
  recording, devices, switching, onRefreshDevices, onSwitchMic, onSwitchSource,
}: {
  recording: RecordingState; devices: DeviceSnapshot; switching: boolean;
  onRefreshDevices?: () => void; onSwitchMic: (id: string) => void; onSwitchSource: (val: string) => void;
}) {
  const lastRefreshRef = useRef(0);
  const refreshThrottled = () => {
    if (!onRefreshDevices) return;
    const now = Date.now();
    if (now - lastRefreshRef.current < REFRESH_THROTTLE_MS) return;
    lastRefreshRef.current = now;
    onRefreshDevices();
  };
  const refreshNow = () => {
    if (!onRefreshDevices) return;
    lastRefreshRef.current = Date.now();
    onRefreshDevices();
  };

  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs leading-4 font-medium text-[var(--text-secondary)]">
          Dispositivos da gravação{switching ? " · trocando…" : ""}
        </span>
        {onRefreshDevices && (
          <Button size="sm" variant="ghost" data-testid="active-refresh-devices" disabled={switching} onClick={refreshNow}>
            <RefreshCw className="h-3.5 w-3.5" /> Atualizar
          </Button>
        )}
      </div>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <MicSwitcherField recording={recording} devices={devices} switching={switching} onFocusRefresh={refreshThrottled} onSwitchMic={onSwitchMic} />
        <SourceSwitcherField recording={recording} devices={devices} switching={switching} onFocusRefresh={refreshThrottled} onSwitchSource={onSwitchSource} />
      </div>
    </div>
  );
}

function ScreenControlBar({
  recording, monitors, selectedMonitor, onSelectMonitor, onControlScreen,
}: {
  recording: RecordingState; monitors: DeviceSnapshot["monitors"]; selectedMonitor: string;
  onSelectMonitor: (key: string) => void; onControlScreen: (action: "switch" | "stop", monitorKey?: string) => void;
}) {
  if (monitors.length === 0) return null;
  const screenActive = ["starting", "recording", "paused", "lost", "failing"].includes(recording.screen_state || "");

  return (
    <div className="flex flex-wrap items-center gap-2 rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-app)] px-3 py-2 text-xs leading-4">
      <Monitor className="h-3.5 w-3.5 shrink-0 text-[var(--accent)]" />
      <span className="font-medium text-[var(--text)]">Tela: {recording.screen_label || (screenActive ? "ativa" : "desligada")}</span>
      <select
        value={selectedMonitor} onChange={(e) => onSelectMonitor(e.target.value)}
        className="h-8 min-w-0 rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-surface)] px-2 text-xs text-[var(--text)]"
      >
        {monitors.map((m) => <option key={m.key} value={m.key}>{m.label}</option>)}
      </select>
      <Button size="sm" onClick={() => onControlScreen("switch", selectedMonitor)}>
        {screenActive ? "Trocar monitor" : "Gravar monitor"}
      </Button>
      {screenActive && <Button size="sm" variant="ghost" onClick={() => onControlScreen("stop")}>Parar só a tela</Button>}
    </div>
  );
}

function RecordingActions({
  recording, onAction,
}: {
  recording: RecordingState; onAction: (fallbackMsg: string, req: () => Promise<unknown>) => void;
}) {
  return (
    <div className="flex flex-wrap items-center gap-2">
      <Button onClick={() => onAction("pausar ou retomar a gravação", () => api.post("/api/recording/pause"))}>
        {recording.paused ? "Retomar" : "Pausar"}
      </Button>
      <Button onClick={() => onAction("alternar o microfone", () => api.post("/api/recording/mute"))}>
        {recording.retry_unmute ? "Tentar reativar o microfone" : recording.muted ? "Desmutar microfone" : "Silenciar microfone"}
      </Button>
      <Button onClick={() => onAction("criar o marcador", () => api.post("/api/recording/mark", { note: "Marcador rápido" }))}>
        Criar marcador ({recording.markers || 0})
      </Button>
      <div className="flex-1" />
      <Button variant="danger" onClick={() => onAction("parar a gravação", () => api.post("/api/recording/stop"))}>
        <Square className="h-3.5 w-3.5 fill-current" /> Parar e salvar
      </Button>
    </div>
  );
}

function buildSourcePayload(value: string, devices: DeviceSnapshot): Record<string, unknown> | null {
  if (value === "system:") return { source_kind: "system", output_id: "", source_label: "Sistema inteiro" };
  if (value.startsWith("out:")) {
    const outId = value.slice(4);
    const out = devices.outputs.find((o) => o.id === outId);
    return { source_kind: "system", output_id: outId, source_label: out ? `Sistema: ${out.name}` : "Sistema inteiro" };
  }
  if (value.startsWith("app:")) {
    const app = devices.apps.find((a) => a.pid === Number(value.slice(4)));
    return app ? { source_kind: "app", source_pid: app.pid, source_exe: app.exe, source_label: app.title || app.exe } : null;
  }
  return null;
}

function useRecordingControls(
  recording: RecordingState, devices: DeviceSnapshot, onRecordingChange: () => void, onRefreshDevices?: () => void,
) {
  const [errorState, setErrorState] = useState<ActionError | null>(null);
  const [switching, setSwitching] = useState(false);
  const [selectedMonitor, setSelectedMonitor] = useState(
    recording.screen_monitor || devices.monitors.find((m) => m.primary)?.key || devices.monitors[0]?.key || "",
  );

  const runAction = async (actionLabel: string, req: () => Promise<unknown>) => {
    setErrorState(null);
    try { await req(); onRecordingChange(); }
    catch (e) { setErrorState({ message: formatActionError(actionLabel, e), retry: () => void runAction(actionLabel, req) }); }
  };

  const runDeviceSwitch = async (actionLabel: string, payload: Record<string, unknown>) => {
    setErrorState(null);
    setSwitching(true);
    try {
      const res = await api.post<DeviceSwitchResult>("/api/recording/devices", payload);
      assertDeviceSwitchOk(res, `não foi possível ${actionLabel}`);
      if (res.recording && typeof res.recording.active === "boolean") recordingStore.set(res.recording);
      onRecordingChange();
      onRefreshDevices?.();
    } catch (e) {
      setErrorState({ message: formatActionError(actionLabel, e), retry: () => void runDeviceSwitch(actionLabel, payload) });
    } finally { setSwitching(false); }
  };

  const switchMic = (id: string) => void runDeviceSwitch("trocar o microfone", { mic_device_id: id });
  const switchSource = (value: string) => {
    const payload = buildSourcePayload(value, devices);
    if (payload) void runDeviceSwitch("trocar a saída de áudio", payload);
  };
  const controlScreen = (action: "switch" | "stop", monitorKey?: string) => {
    const payload = action === "stop" ? { action: "stop" } : { monitor_key: monitorKey || selectedMonitor };
    void runAction("controlar a gravação da tela", () => api.post("/api/recording/screen", payload));
  };

  return { errorState, switching, selectedMonitor, setSelectedMonitor, runAction, switchMic, switchSource, controlScreen };
}

interface ActiveRecordingViewProps {
  recording: RecordingState; devices: DeviceSnapshot; onRecordingChange: () => void; onRefreshDevices?: () => void;
}

// F6.3 (1I.3, U-211, U-213, U-214): controles de gravação ativa com InlineError e sem jargão
export function ActiveRecordingView({ recording, devices, onRecordingChange, onRefreshDevices }: ActiveRecordingViewProps) {
  const { errorState, switching, selectedMonitor, setSelectedMonitor, runAction, switchMic, switchSource, controlScreen } =
    useRecordingControls(recording, devices, onRecordingChange, onRefreshDevices);

  return (
    <div className="w-full max-w-5xl space-y-4 p-4 sm:p-6">
      <Card
        title="Gravação em andamento"
        subtitle={recording.title || `Reunião #${recording.meeting_id}`}
        action={<Badge tone="danger" className="tabular-nums">{recording.capture_failed ? "Interrompida" : "Ao vivo"} · {formatSeconds(recording.elapsed_s)}</Badge>}
      >
        <div className="space-y-4">
          {errorState && <InlineError message={errorState.message} onRetry={errorState.retry} />}
          {recording.screen_alert && (
            <div className="rounded-[8px] border border-[var(--stroke-card)] bg-[var(--warning-bg)] px-3 py-2 text-xs leading-4 text-[var(--warning)]">
              {recording.screen_alert}
            </div>
          )}
          {recording.capture_warning && <p role="alert" className="text-sm text-[var(--danger-text)]">{recording.capture_warning}</p>}
          {recording.mute_warning && <p role="alert" className="text-sm text-[var(--danger-text)]">{recording.mute_warning}</p>}
          <ChannelMeters recording={recording} />
          <DeviceSwitchers
            recording={recording} devices={devices} switching={switching}
            onRefreshDevices={onRefreshDevices} onSwitchMic={switchMic} onSwitchSource={switchSource}
          />
          <ScreenControlBar
            recording={recording} monitors={devices.monitors} selectedMonitor={selectedMonitor}
            onSelectMonitor={setSelectedMonitor} onControlScreen={controlScreen}
          />
          <RecordingActions recording={recording} onAction={(msg, req) => void runAction(msg, req)} />
        </div>
      </Card>
    </div>
  );
}
