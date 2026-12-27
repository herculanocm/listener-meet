import { api } from "../api/client";
import type { DeviceSnapshot, DeviceSwitchResult } from "../api/types";
import { recordingStore } from "../state/recording";

export type PanelKind = "none" | "mark" | "screen" | "devices" | "discard";

export interface IslandViewState {
  state: "idle" | "recording" | "paused" | "saving";
  active: boolean;
  paused: boolean;
  muted: boolean;
  capture_failed: boolean;
  capture_warning: string;
  mute_warning: string;
  retry_unmute: boolean;
  markers: number;
  screen_state: string;
  screen_label: string;
  screen_monitor: string | null;
  mic_device_id: string;
  mic_label: string;
  source_kind: string;
  source_pid: number | null;
  output_id: string;
  source_label: string;
  lost_channels: readonly string[];
}

async function switchIslandDevices(payload: Record<string, unknown>, fallback: string): Promise<void> {
  const res = await api.post<DeviceSwitchResult>("/api/recording/devices", payload);
  if (res.ok === false || res.mic?.ok === false || res.source_switched === false) {
    throw new Error(res.error || res.mic?.message || fallback);
  }
  if (res.recording && typeof res.recording.active === "boolean") {
    recordingStore.set(res.recording);
  }
}

function buildIslandSourcePayload(v: string, devices: DeviceSnapshot | null): Record<string, unknown> | null {
  if (v === "system") {
    return { source_kind: "system", output_id: "", source_label: "Sistema inteiro" };
  }
  if (v.startsWith("out:")) {
    const outId = v.slice(4);
    const out = devices?.outputs.find((o) => o.id === outId);
    return { source_kind: "system", output_id: outId, source_label: out ? `Sistema inteiro: ${out.name}` : "Sistema inteiro" };
  }
  if (v.startsWith("app:")) {
    const app = devices?.apps.find((a) => a.pid === Number(v.slice(4)));
    if (!app) return null;
    return { source_kind: "app", source_pid: app.pid, source_exe: app.exe, source_label: app.title || app.exe };
  }
  return null;
}

type IslandActionRunner = (label: string, fn: () => Promise<void>) => void;

// Listas vivas de microfone e saída (padrão, saídas do sistema e apps), atualizadas a cada abertura mesmo gravando (F6.6)
function IslandDevicesPanel({ rec, devices, onRunAction }: {
  rec: IslandViewState; devices: DeviceSnapshot | null; onRunAction: IslandActionRunner;
}) {
  return (
    <div className="mt-2.5 space-y-1.5 border-t border-[var(--border)] pt-2.5 text-xs leading-4">
      <select
        data-testid="island-mic-select"
        aria-label="Trocar microfone"
        defaultValue=""
        onChange={(e) => {
          const v = e.target.value;
          if (!v) return;
          onRunAction("trocar o microfone", () => switchIslandDevices({ mic_device_id: v }, "Não foi possível trocar o microfone"));
          e.target.value = "";
        }}
        className="h-7 w-full rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-surface)] px-2 text-xs leading-4 text-[var(--text)]"
      >
        <option value="" disabled>Microfone: {rec.mic_label || "padrão"}</option>
        <option value="follow">Padrão do sistema</option>
        {(devices?.mics || []).map((m) => <option key={m.id} value={m.id}>{m.name}</option>)}
      </select>
      <select
        data-testid="island-output-select"
        aria-label="Trocar saída de áudio"
        defaultValue=""
        onChange={(e) => {
          const payload = buildIslandSourcePayload(e.target.value, devices);
          if (!payload) return;
          onRunAction("trocar a saída de áudio", () => switchIslandDevices(payload, "Não foi possível trocar a saída de áudio"));
          e.target.value = "";
        }}
        className="h-7 w-full rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-surface)] px-2 text-xs leading-4 text-[var(--text)]"
      >
        <option value="" disabled>Saída: {rec.source_label || "manter"}</option>
        <option value="system">Sistema inteiro</option>
        {(devices?.outputs || []).map((o) => (
          <option key={o.id} value={`out:${o.id}`}>Sistema inteiro: {o.name}</option>
        ))}
        {(devices?.apps || []).map((a) => <option key={`${a.pid}-${a.exe}`} value={`app:${a.pid}`}>{a.exe}</option>)}
      </select>
    </div>
  );
}

function IslandScreenPanel({ rec, devices, screenActive, onRunAction, onClose }: {
  rec: IslandViewState;
  devices: DeviceSnapshot | null;
  screenActive: boolean;
  onRunAction: IslandActionRunner;
  onClose: () => void;
}) {
  return (
    <div className="mt-2.5 space-y-1.5 border-t border-[var(--border)] pt-2.5 text-xs leading-4">
      {(devices?.monitors || []).map((m) => (
        <button
          key={m.key}
          type="button"
          onClick={() => onRunAction("gravar o monitor", async () => { await api.post("/api/recording/screen", { monitor_key: m.key }); onClose(); })}
          className={`block w-full truncate rounded-[4px] px-2 py-1 text-left cursor-pointer ${
            rec.screen_monitor === m.key ? "bg-[var(--bg-selected)] text-[var(--accent)]" : "hover:bg-[var(--bg-hover)] text-[var(--text)]"
          }`}
        >
          {m.label}
        </button>
      ))}
      {screenActive && (
        <button
          type="button"
          onClick={() => onRunAction("parar a gravação da tela", async () => { await api.post("/api/recording/screen", { action: "stop" }); onClose(); })}
          className="block w-full rounded-[4px] bg-[var(--bg-subtle)] px-2 py-1 text-left text-[var(--danger-text)] hover:bg-[var(--danger-bg)] cursor-pointer"
        >
          Parar só a tela
        </button>
      )}
    </div>
  );
}

export function IslandSubPanel({ panel, rec, devices, screenActive, note, onNoteChange, onSubmitMarker, onRunAction, onClose }: {
  panel: PanelKind;
  rec: IslandViewState;
  devices: DeviceSnapshot | null;
  screenActive: boolean;
  note: string;
  onNoteChange: (val: string) => void;
  onSubmitMarker: () => void;
  onRunAction: IslandActionRunner;
  onClose: () => void;
}) {
  if (panel === "mark") {
    return (
      <div className="mt-2.5 flex gap-1.5 border-t border-[var(--border)] pt-2.5">
        <input
          autoFocus
          value={note}
          onChange={(e) => onNoteChange(e.target.value)}
          placeholder="Nota do marcador (Enter salva)…"
          onKeyDown={(e) => { if (e.key === "Enter") onSubmitMarker(); if (e.key === "Escape") onClose(); }}
          className="h-7 flex-1 rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-surface)] px-2 text-xs leading-4 text-[var(--text)]"
        />
      </div>
    );
  }
  if (panel === "screen") return <IslandScreenPanel rec={rec} devices={devices} screenActive={screenActive} onRunAction={onRunAction} onClose={onClose} />;
  if (panel === "devices") return <IslandDevicesPanel rec={rec} devices={devices} onRunAction={onRunAction} />;
  if (panel === "discard") {
    return (
      <div className="mt-2.5 flex items-center justify-between gap-2 rounded-[8px] bg-[var(--danger-bg)] px-2.5 py-2 text-xs leading-4">
        <span className="font-medium text-[var(--danger-text)]">Descartar esta gravação?</span>
        <div className="flex gap-1.5">
          <button type="button" onClick={onClose} className="rounded-[4px] bg-[var(--bg-surface)] px-2 py-1 font-medium text-[var(--text)] cursor-pointer">
            Continuar
          </button>
          <button
            type="button"
            onClick={() => onRunAction("descartar a gravação", async () => { await api.post("/api/recording/cancel"); onClose(); })}
            className="rounded-[4px] bg-[var(--danger-fill)] px-2 py-1 font-medium text-[var(--on-danger)] cursor-pointer"
          >
            Descartar
          </button>
        </div>
      </div>
    );
  }
  return null;
}
