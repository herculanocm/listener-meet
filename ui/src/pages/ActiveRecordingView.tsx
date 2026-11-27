import { useState } from "react";
import { Headphones, Mic, Monitor, Square } from "lucide-react";
import { api } from "../api/client";
import type { DeviceSnapshot, RecordingState } from "../api/types";
import { Badge, Button, Card, LevelMeter } from "../components/Primitives";
import { formatSeconds } from "../lib/format";

export function ActiveRecordingView({
  recording,
  devices,
  onRecordingChange,
}: {
  recording: RecordingState;
  devices: DeviceSnapshot;
  onRecordingChange: () => void;
}) {
  const [err, setErr] = useState("");
  const [selectedMonitor, setSelectedMonitor] = useState(
    recording.screen_monitor || devices.monitors.find((m) => m.primary)?.key || devices.monitors[0]?.key || "",
  );

  const switchMic = async (micId: string) => {
    setErr("");
    try {
      await api.post("/api/recording/devices", { mic_device_id: micId });
      onRecordingChange();
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Falha ao trocar microfone");
    }
  };

  const switchSource = async (value: string) => {
    setErr("");
    try {
      if (value === "system:") {
        await api.post("/api/recording/devices", { source_kind: "system", output_id: "", source_label: "Sistema inteiro" });
      } else if (value.startsWith("out:")) {
        const outId = value.slice(4);
        const out = devices.outputs.find((o) => o.id === outId);
        await api.post("/api/recording/devices", { source_kind: "system", output_id: outId, source_label: out ? `Sistema: ${out.name}` : "Sistema inteiro" });
      } else if (value.startsWith("app:")) {
        const pid = Number(value.slice(4));
        const app = devices.apps.find((a) => a.pid === pid);
        if (app) {
          await api.post("/api/recording/devices", { source_kind: "app", source_pid: app.pid, source_exe: app.exe, source_label: app.title || app.exe });
        }
      }
      onRecordingChange();
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Falha ao trocar fonte de áudio");
    }
  };

  const controlScreen = async (action: "switch" | "stop", monitorKey?: string) => {
    setErr("");
    try {
      await api.post("/api/recording/screen", action === "stop" ? { action: "stop" } : { monitor_key: monitorKey || selectedMonitor });
      onRecordingChange();
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Falha no controle da tela");
    }
  };

  const screenActive = ["starting", "recording", "paused", "lost", "failing"].includes(recording.screen_state || "");

  return (
    <div className="mx-auto max-w-3xl space-y-4 p-6">
      <Card
        title="Gravação em andamento"
        subtitle={recording.title || `Reunião #${recording.meeting_id}`}
        action={<Badge tone="danger">Ao vivo · {formatSeconds(recording.elapsed_s)}</Badge>}
      >
        <div className="space-y-4">
          {err && <div className="rounded-lg bg-[var(--danger-bg)] px-3 py-2 text-xs text-[var(--danger)]">{err}</div>}
          {recording.screen_alert && (
            <div className="rounded-lg border border-[var(--warning)]/40 bg-[var(--warning-bg)] px-3 py-2 text-xs text-[var(--warning)]">
              {recording.screen_alert}
            </div>
          )}

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div className="rounded-lg border border-[var(--border)] bg-[var(--bg-app)] p-3">
              <div className="mb-1.5 flex items-center justify-between text-xs">
                <span className="font-medium text-[var(--text)]">Microfone (você)</span>
                <Badge tone={recording.muted ? "warning" : "success"}>{recording.muted ? "Mudo" : recording.health?.L || "ok"}</Badge>
              </div>
              <LevelMeter value={recording.levels?.L || 0} height={8} />
            </div>
            <div className="rounded-lg border border-[var(--border)] bg-[var(--bg-app)] p-3">
              <div className="mb-1.5 flex items-center justify-between text-xs">
                <span className="font-medium text-[var(--text)]">Saída ({recording.source_label || "R"})</span>
                <Badge tone="success">{recording.health?.R || "ok"}</Badge>
              </div>
              <LevelMeter value={recording.levels?.R || 0} height={8} />
            </div>
          </div>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <label className="block text-xs">
              <span className="mb-1 flex items-center gap-1 font-medium text-[var(--text-secondary)]">
                <Mic className="h-3.5 w-3.5" /> Trocar microfone agora
              </span>
              <select
                defaultValue=""
                onChange={(e) => e.target.value && switchMic(e.target.value)}
                className="h-8 w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] px-2.5 text-xs"
              >
                <option value="" disabled>Manter atual</option>
                <option value="follow">Padrão do sistema (acompanhar)</option>
                {devices.mics.map((m) => (
                  <option key={m.id} value={m.id}>{m.name}</option>
                ))}
              </select>
            </label>

            <label className="block text-xs">
              <span className="mb-1 flex items-center gap-1 font-medium text-[var(--text-secondary)]">
                <Headphones className="h-3.5 w-3.5" /> Trocar saída / app
              </span>
              <select
                defaultValue=""
                onChange={(e) => e.target.value && switchSource(e.target.value)}
                className="h-8 w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] px-2.5 text-xs"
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

          {devices.monitors.length > 0 && (
            <div className="flex flex-wrap items-center gap-2 rounded-lg border border-[var(--border)] bg-[var(--bg-app)] px-3 py-2 text-xs">
              <Monitor className="h-3.5 w-3.5 text-[var(--accent)]" />
              <span className="font-medium text-[var(--text)]">
                Tela: {recording.screen_label || (screenActive ? "ativa" : "desligada")}
              </span>
              <select
                value={selectedMonitor}
                onChange={(e) => setSelectedMonitor(e.target.value)}
                className="h-7 rounded-md border border-[var(--border-strong)] bg-[var(--bg-surface)] px-2 text-xs"
              >
                {devices.monitors.map((m) => (
                  <option key={m.key} value={m.key}>{m.label}</option>
                ))}
              </select>
              <Button size="sm" onClick={() => controlScreen("switch", selectedMonitor)}>
                {screenActive ? "Trocar monitor" : "Gravar monitor"}
              </Button>
              {screenActive && (
                <Button size="sm" variant="ghost" onClick={() => controlScreen("stop")}>Parar só a tela</Button>
              )}
            </div>
          )}

          <div className="flex flex-wrap gap-2">
            <Button onClick={() => api.post("/api/recording/pause").then(onRecordingChange)}>
              {recording.paused ? "Retomar" : "Pausar"}
            </Button>
            <Button onClick={() => api.post("/api/recording/mute").then(onRecordingChange)}>
              {recording.muted ? "Desmutar microfone" : "Mudo global"}
            </Button>
            <Button onClick={() => api.post("/api/recording/mark", { note: "Marcador rápido" }).then(onRecordingChange)}>
              Criar marcador ({recording.markers || 0})
            </Button>
            <div className="flex-1" />
            <Button variant="danger" onClick={() => api.post("/api/recording/stop").then(onRecordingChange)}>
              <Square className="h-3.5 w-3.5 fill-current" /> Parar e salvar
            </Button>
          </div>
        </div>
      </Card>
    </div>
  );
}
