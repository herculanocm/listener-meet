import { useState } from "react";
import { Headphones, Mic, Monitor, Square } from "lucide-react";
import { api, NO_TIMEOUT } from "../api/client";
import type { DeviceSnapshot, RecordingState } from "../api/types";
import { Badge, Button, Card, InlineError, LevelMeter, type Tone } from "../components/Primitives";
import { formatSeconds } from "../lib/format";

interface ActionError {
  message: string;
  retry?: () => void;
}

function healthTone(health: string | undefined, muted?: boolean): Tone {
  if (muted) return "warning";
  const norm = (health || "ok").toLowerCase();
  if (norm === "ok") return "success";
  if (norm.includes("err") || norm.includes("fail") || norm.includes("clip")) return "danger";
  if (norm.includes("warn") || norm.includes("low") || norm.includes("silent")) return "warning";
  return "neutral";
}

function ChannelMeters({ recording }: { recording: RecordingState }) {
  return (
    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
      <div className="rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-app)] p-3">
        <div className="mb-1.5 flex items-center justify-between gap-2 text-xs leading-4">
          <span className="font-medium text-[var(--text)]">Microfone (você)</span>
          <Badge tone={healthTone(recording.health?.L, recording.muted)}>
            {recording.muted ? "Mudo" : recording.health?.L || "ok"}
          </Badge>
        </div>
        <LevelMeter value={recording.levels?.L || 0} height={8} />
      </div>
      <div className="rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-app)] p-3">
        <div className="mb-1.5 flex items-center justify-between gap-2 text-xs leading-4">
          <span className="truncate font-medium text-[var(--text)]">
            Saída ({recording.source_label || "Sistema inteiro"})
          </span>
          <Badge tone={healthTone(recording.health?.R)}>{recording.health?.R || "ok"}</Badge>
        </div>
        <LevelMeter value={recording.levels?.R || 0} height={8} />
      </div>
    </div>
  );
}

interface DeviceSwitchersProps {
  recording: RecordingState;
  devices: DeviceSnapshot;
  onSwitchMic: (id: string) => void;
  onSwitchSource: (val: string) => void;
}

function DeviceSwitchers({ recording, devices, onSwitchMic, onSwitchSource }: DeviceSwitchersProps) {
  return (
    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
      <label className="block min-w-0 text-xs leading-4">
        <span className="mb-1 flex items-center gap-1 font-medium text-[var(--text-secondary)]">
          <Mic className="h-3.5 w-3.5" /> Trocar microfone agora
        </span>
        <select
          defaultValue=""
          onChange={(e) => e.target.value && onSwitchMic(e.target.value)}
          className="h-8 w-full min-w-0 rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-app)] px-2.5 text-xs text-[var(--text)]"
        >
          <option value="" disabled>Manter atual</option>
          <option value="follow">Padrão do sistema (acompanhar)</option>
          {devices.mics.map((m) => (
            <option key={m.id} value={m.id}>{m.name}</option>
          ))}
        </select>
      </label>

      <label className="block min-w-0 text-xs leading-4">
        <span className="mb-1 flex items-center gap-1 font-medium text-[var(--text-secondary)]">
          <Headphones className="h-3.5 w-3.5" /> Trocar saída / app
        </span>
        <select
          defaultValue=""
          onChange={(e) => e.target.value && onSwitchSource(e.target.value)}
          className="h-8 w-full min-w-0 rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-app)] px-2.5 text-xs text-[var(--text)]"
        >
          <option value="" disabled>{recording.source_label || "Manter atual"}</option>
          <option value="system:">Sistema inteiro (padrão)</option>
          {devices.outputs.map((o) => (
            <option key={o.id} value={`out:${o.id}`}>Saída: {o.name}</option>
          ))}
          {devices.apps.map((a) => (
            <option key={`${a.pid}-${a.exe}`} value={`app:${a.pid}`}>App: {a.exe}</option>
          ))}
        </select>
      </label>
    </div>
  );
}

function ScreenControlBar({
  recording,
  monitors,
  selectedMonitor,
  onSelectMonitor,
  onControlScreen,
}: {
  recording: RecordingState;
  monitors: DeviceSnapshot["monitors"];
  selectedMonitor: string;
  onSelectMonitor: (key: string) => void;
  onControlScreen: (action: "switch" | "stop", monitorKey?: string) => void;
}) {
  if (monitors.length === 0) return null;
  const screenActive = ["starting", "recording", "paused", "lost", "failing"].includes(recording.screen_state || "");

  return (
    <div className="flex flex-wrap items-center gap-2 rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-app)] px-3 py-2 text-xs leading-4">
      <Monitor className="h-3.5 w-3.5 shrink-0 text-[var(--accent)]" />
      <span className="font-medium text-[var(--text)]">
        Tela: {recording.screen_label || (screenActive ? "ativa" : "desligada")}
      </span>
      <select
        value={selectedMonitor}
        onChange={(e) => onSelectMonitor(e.target.value)}
        className="h-8 min-w-0 rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-surface)] px-2 text-xs text-[var(--text)]"
      >
        {monitors.map((m) => (
          <option key={m.key} value={m.key}>{m.label}</option>
        ))}
      </select>
      <Button size="sm" onClick={() => onControlScreen("switch", selectedMonitor)}>
        {screenActive ? "Trocar monitor" : "Gravar monitor"}
      </Button>
      {screenActive && (
        <Button size="sm" variant="ghost" onClick={() => onControlScreen("stop")}>Parar só a tela</Button>
      )}
    </div>
  );
}

function RecordingActions({
  recording,
  onAction,
}: {
  recording: RecordingState;
  onAction: (fallbackMsg: string, req: () => Promise<unknown>) => void;
}) {
  return (
    <div className="flex flex-wrap items-center gap-2">
      <Button onClick={() => onAction("Falha ao pausar ou retomar", () => api.post("/api/recording/pause"))}>
        {recording.paused ? "Retomar" : "Pausar"}
      </Button>
      <Button onClick={() => onAction("Falha ao alternar microfone", () => api.post("/api/recording/mute"))}>
        {recording.muted ? "Desmutar microfone" : "Silenciar microfone"}
      </Button>
      <Button onClick={() => onAction("Falha ao criar marcador", () => api.post("/api/recording/mark", { note: "Marcador rápido" }))}>
        Criar marcador ({recording.markers || 0})
      </Button>
      <div className="flex-1" />
      <Button variant="danger" onClick={() => onAction("Falha ao parar a gravação", () => api.post("/api/recording/stop", undefined, NO_TIMEOUT))}>
        <Square className="h-3.5 w-3.5 fill-current" /> Parar e salvar
      </Button>
    </div>
  );
}

function buildSourcePayload(value: string, devices: DeviceSnapshot): Record<string, unknown> | null {
  if (value === "system:") {
    return { source_kind: "system", output_id: "", source_label: "Sistema inteiro" };
  }
  if (value.startsWith("out:")) {
    const outId = value.slice(4);
    const out = devices.outputs.find((o) => o.id === outId);
    return { source_kind: "system", output_id: outId, source_label: out ? `Sistema: ${out.name}` : "Sistema inteiro" };
  }
  if (value.startsWith("app:")) {
    const pid = Number(value.slice(4));
    const app = devices.apps.find((a) => a.pid === pid);
    if (!app) return null;
    return { source_kind: "app", source_pid: app.pid, source_exe: app.exe, source_label: app.title || app.exe };
  }
  return null;
}

function useRecordingControls(recording: RecordingState, devices: DeviceSnapshot, onRecordingChange: () => void) {
  const [errorState, setErrorState] = useState<ActionError | null>(null);
  const [selectedMonitor, setSelectedMonitor] = useState(
    recording.screen_monitor || devices.monitors.find((m) => m.primary)?.key || devices.monitors[0]?.key || "",
  );

  const runAction = async (fallbackMsg: string, req: () => Promise<unknown>) => {
    setErrorState(null);
    try {
      await req();
      onRecordingChange();
    } catch (e) {
      setErrorState({ message: e instanceof Error ? e.message : fallbackMsg, retry: () => void runAction(fallbackMsg, req) });
    }
  };

  const switchSource = (value: string) => {
    const payload = buildSourcePayload(value, devices);
    if (payload) void runAction("Falha ao trocar fonte de áudio", () => api.post("/api/recording/devices", payload));
  };

  const controlScreen = (action: "switch" | "stop", monitorKey?: string) => {
    const payload = action === "stop" ? { action: "stop" } : { monitor_key: monitorKey || selectedMonitor };
    void runAction("Falha no controle da tela", () => api.post("/api/recording/screen", payload));
  };

  return { errorState, selectedMonitor, setSelectedMonitor, runAction, switchSource, controlScreen };
}

interface ActiveRecordingViewProps {
  recording: RecordingState;
  devices: DeviceSnapshot;
  onRecordingChange: () => void;
}

// F6.3 (1I.3, U-211, U-213, U-214): controles de gravação ativa com InlineError e sem jargão
export function ActiveRecordingView({ recording, devices, onRecordingChange }: ActiveRecordingViewProps) {
  const { errorState, selectedMonitor, setSelectedMonitor, runAction, switchSource, controlScreen } =
    useRecordingControls(recording, devices, onRecordingChange);

  return (
    <div className="w-full max-w-5xl space-y-4 p-4 sm:p-6">
      <Card
        title="Gravação em andamento"
        subtitle={recording.title || `Reunião #${recording.meeting_id}`}
        action={<Badge tone="danger" className="tabular-nums">Ao vivo · {formatSeconds(recording.elapsed_s)}</Badge>}
      >
        <div className="space-y-4">
          {errorState && <InlineError message={errorState.message} onRetry={errorState.retry} />}
          {recording.screen_alert && (
            <div className="rounded-[8px] border border-[var(--stroke-card)] bg-[var(--warning-bg)] px-3 py-2 text-xs leading-4 text-[var(--warning)]">
              {recording.screen_alert}
            </div>
          )}
          <ChannelMeters recording={recording} />
          <DeviceSwitchers
            recording={recording}
            devices={devices}
            onSwitchMic={(id) => void runAction("Falha ao trocar microfone", () => api.post("/api/recording/devices", { mic_device_id: id }))}
            onSwitchSource={switchSource}
          />
          <ScreenControlBar
            recording={recording}
            monitors={devices.monitors}
            selectedMonitor={selectedMonitor}
            onSelectMonitor={setSelectedMonitor}
            onControlScreen={controlScreen}
          />
          <RecordingActions recording={recording} onAction={(msg, req) => void runAction(msg, req)} />
        </div>
      </Card>
    </div>
  );
}
