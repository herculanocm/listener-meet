import { api } from "../api/client";
import type { DeviceSnapshot } from "../api/types";

export type PanelKind = "none" | "mark" | "screen" | "devices" | "discard";

export interface IslandViewState {
  state: "idle" | "recording" | "paused" | "saving";
  active: boolean;
  paused: boolean;
  muted: boolean;
  markers: number;
  screen_state: string;
  screen_label: string;
  screen_monitor: string | null;
  source_label: string;
}

function IslandDevicesPanel({ rec, devices }: { rec: IslandViewState; devices: DeviceSnapshot | null }) {
  return (
    <div className="mt-2.5 space-y-1.5 border-t border-[var(--border)] pt-2.5 text-xs leading-4">
      <select
        defaultValue=""
        onChange={(e) => e.target.value && api.post("/api/recording/devices", { mic_device_id: e.target.value })}
        className="h-7 w-full rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-surface)] px-2 text-xs leading-4 text-[var(--text)]"
      >
        <option value="" disabled>Trocar microfone…</option>
        <option value="follow">Padrão do sistema</option>
        {(devices?.mics || []).map((m) => <option key={m.id} value={m.id}>{m.name}</option>)}
      </select>
      <select
        defaultValue=""
        onChange={(e) => {
          const v = e.target.value;
          if (v === "system") api.post("/api/recording/devices", { source_kind: "system", output_id: "", source_label: "Sistema inteiro" });
          else if (v.startsWith("app:")) {
            const app = devices?.apps.find((a) => a.pid === Number(v.slice(4)));
            if (app) api.post("/api/recording/devices", { source_kind: "app", source_pid: app.pid, source_exe: app.exe, source_label: app.title || app.exe });
          }
        }}
        className="h-7 w-full rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-surface)] px-2 text-xs leading-4 text-[var(--text)]"
      >
        <option value="" disabled>Saída: {rec.source_label || "manter"}</option>
        <option value="system">Sistema inteiro</option>
        {(devices?.apps || []).map((a) => <option key={a.pid} value={`app:${a.pid}`}>{a.exe}</option>)}
      </select>
    </div>
  );
}

function IslandScreenPanel({ rec, devices, screenActive, onClose }: {
  rec: IslandViewState;
  devices: DeviceSnapshot | null;
  screenActive: boolean;
  onClose: () => void;
}) {
  return (
    <div className="mt-2.5 space-y-1.5 border-t border-[var(--border)] pt-2.5 text-xs leading-4">
      {(devices?.monitors || []).map((m) => (
        <button
          key={m.key}
          type="button"
          onClick={() => api.post("/api/recording/screen", { monitor_key: m.key }).then(onClose)}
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
          onClick={() => api.post("/api/recording/screen", { action: "stop" }).then(onClose)}
          className="block w-full rounded-[4px] bg-[var(--bg-subtle)] px-2 py-1 text-left text-[var(--danger-text)] hover:bg-[var(--danger-bg)] cursor-pointer"
        >
          Parar só a tela
        </button>
      )}
    </div>
  );
}

export function IslandSubPanel({ panel, rec, devices, screenActive, note, onNoteChange, onSubmitMarker, onClose }: {
  panel: PanelKind;
  rec: IslandViewState;
  devices: DeviceSnapshot | null;
  screenActive: boolean;
  note: string;
  onNoteChange: (val: string) => void;
  onSubmitMarker: () => void;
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
  if (panel === "screen") return <IslandScreenPanel rec={rec} devices={devices} screenActive={screenActive} onClose={onClose} />;
  if (panel === "devices") return <IslandDevicesPanel rec={rec} devices={devices} />;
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
            onClick={async () => { await api.post("/api/recording/cancel"); onClose(); }}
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
