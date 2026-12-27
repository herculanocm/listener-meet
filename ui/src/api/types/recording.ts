// Tipos de gravação ativa e dispositivos (F6.3, contrato 14)
export interface RecordingSummary {
  meeting_id: number;
  title: string;
  duration_ms: number;
  markers: number;
  job_id: number | null;
  warnings: string[];
  capture_failed?: boolean;
  has_llm_key?: boolean;
}

export interface EchoCheckResult {
  status: string;
  detected: boolean;
  correlation: number | null;
  offset_ms: number | null;
  message: string;
}

export interface MicTestResult {
  ok: boolean;
  rms: number;
  peak: number;
  has_signal: boolean;
  echo?: EchoCheckResult | null;
}

export interface RecordingDeviceEvent {
  channel: "L" | "R";
  kind: "device_lost" | "device_back" | "device_change";
  endpoint_id: string;
}

export interface RecordingState {
  state: "idle" | "recording" | "paused" | "saving";
  active: boolean;
  meeting_id?: number;
  title?: string;
  elapsed_s?: number;
  levels?: Record<string, number>;
  health?: Record<string, string>;
  lost_channels?: string[];
  paused?: boolean;
  muted?: boolean;
  capture_failed?: boolean;
  capture_warning?: string;
  processed_ms?: Record<string, number>;
  persisted_ms?: Record<string, number>;
  mute_warning?: string;
  retry_unmute?: boolean;
  markers?: number;
  mic_device_id?: string;
  mic_open_id?: string;
  mic_label?: string;
  source_kind?: string;
  source_pid?: number | null;
  output_id?: string;
  output_open_id?: string;
  source_label?: string;
  goal?: string;
  screen_monitor?: string | null;
  screen_state?: string;
  screen_label?: string;
  screen_alert?: string | null;
  last_summary?: RecordingSummary | null;
}

export interface DeviceSwitchResult {
  ok: boolean;
  error?: string;
  mic?: { ok: boolean; endpoint_id?: string; message?: string } | null;
  source_switched?: boolean | null;
  recording?: RecordingState;
}

export interface DeviceSnapshot {
  mics: { id: string; name: string; channels: number; sample_rate: number; is_default: boolean }[];
  outputs: { id: string; name: string; is_default: boolean }[];
  apps: { pid: number; exe: string; title: string; suggested_title?: string; is_meeting: boolean; level: number }[];
  monitors: { key: string; label: string; width: number; height: number; primary: boolean }[];
}
