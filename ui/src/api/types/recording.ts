// Tipos de gravação ativa, legendas ao vivo, sugestões e dispositivos (F6.3, contrato 14)
export interface RecordingSummary {
  meeting_id: number;
  title: string;
  duration_ms: number;
  markers: number;
  job_id: number | null;
  warnings: string[];
  has_llm_key?: boolean;
}

export interface LiveCaptionRow {
  id: number;
  channel: string;
  t_start_ms: number;
  t_end_ms: number;
  text: string;
  label?: string | null;
  person_id?: number | null;
}

export interface SuggestOptionItem {
  id?: number;
  suggestion_id?: number;
  idx: number;
  kind: string;
  text: string;
  facts: { caption_id: number; t_ms: number }[];
  evidence: string;
  screen: boolean;
  rating?: number | null;
  reason?: string | null;
  used?: number | boolean;
}

export interface LiveSuggestionItem {
  id: number;
  t_ms: number;
  mode: string;
  thread_summary?: string | null;
  status: string;
  error?: string | null;
  screen_summary?: string | null;
  screen?: {
    status: string;
    source: string;
    app: string;
    thumb_url?: string | null;
    thumb_b64?: string | null;
  } | null;
  options: SuggestOptionItem[];
}

export interface SuggestStateSnapshot {
  active: boolean;
  enabled: boolean;
  in_flight: boolean;
  budget_stopped: string | null;
  name_hint: boolean;
  screen_visible: boolean;
  screen_enabled: boolean;
  screen_tip: string;
  screen_consent_needed: boolean;
  screen_provider: string;
  screen_source: string;
  dossier_chars: number;
  streaming_options: SuggestOptionItem[];
  items: LiveSuggestionItem[];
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
  markers?: number;
  source_label?: string;
  live_enabled?: boolean;
  live_status?: string;
  live_names_status?: string;
  goal?: string;
  partial_enabled?: boolean;
  caption_tray?: boolean;
  partial_status?: {
    meeting_id: number | null;
    state: string;
    summary_id?: number;
    t_until_ms?: number;
    left?: number;
    message?: string;
  };
  suggest_enabled?: boolean;
  suggest?: SuggestStateSnapshot;
  screen_monitor?: string | null;
  screen_state?: string;
  screen_label?: string;
  screen_alert?: string | null;
  captions?: LiveCaptionRow[];
  partial?: { id: number; t_until_ms: number | null; text: string; created_at: string | null } | null;
  last_summary?: RecordingSummary | null;
}

export interface DeviceSnapshot {
  mics: { id: string; name: string; channels: number; sample_rate: number; is_default: boolean }[];
  outputs: { id: string; name: string; is_default: boolean }[];
  apps: { pid: number; exe: string; title: string; is_meeting: boolean; level: number }[];
  monitors: { key: string; label: string; width: number; height: number; primary: boolean }[];
}
