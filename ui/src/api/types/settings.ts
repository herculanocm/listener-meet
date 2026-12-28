import type { PersonItem } from "./people";

// Tipos de fila, custos, configurações, provedores, modelos e aprendizado (F6.3, contrato 14)
export interface QueueJob {
  id: number;
  meeting_id: number;
  meeting_title: string;
  kind: string;
  kind_label: string;
  status: string;
  step: string;
  step_label: string;
  progress: number;
  cancel_requested?: boolean;
  error: string | null;
  attempts: number;
  created_at: string | null;
}

export interface QueueSnapshot {
  paused_manual: boolean;
  active_count: number;
  index_active_count: number;
  jobs: QueueJob[];
}

export interface CostsSnapshot {
  total_usd: number;
  by_month: { month: string; calls: number; cost_usd: number; input_tokens: number; output_tokens: number }[];
  by_provider: { provider: string; calls: number; cost_usd: number; avg_latency_ms: number | null }[];
}

export interface SettingItem {
  key: string;
  label: string;
  category: string;
  type: "bool" | "choice" | "int" | "float" | "text";
  value: string;
  default: string;
  scope: "now" | "next_recording";
  low: number | null;
  high: number | null;
  choices: string[] | null;
  advanced: boolean;
}

export interface ProviderModelOption {
  id: string;
  display_name: string;
  input_limit: number;
  output_limit: number;
  capabilities: string[];
}

export interface ProviderModelsRefreshResult {
  ok: boolean;
  count?: number;
  total_count?: number;
  message: string;
  models: ProviderModelOption[];
  models_fetched_at?: number;
  models_scope?: string;
  providers?: ProviderItem[];
}

export interface ProviderItem {
  id: string;
  kind: string;
  api_key: string;
  fast_model: string;
  strong_model: string;
  default_fast_model?: string;
  default_strong_model?: string;
  model: string;
  base_url: string;
  is_active_llm: boolean;
  is_active_embed: boolean;
  tested_at: string | null;
  latency_ms: number | null;
  models?: ProviderModelOption[];
  suggested_models?: ProviderModelOption[];
  models_source?: "api" | "fallback";
  models_fetched_at?: number;
  models_scope?: string;
}

export interface PromptItem {
  task: string;
  label: string;
  version: string;
  default_text: string;
  text: string;
  customized: boolean;
  default_changed: boolean;
}

export interface PresetItem {
  id: number;
  name: string;
  mic_device_id: string | null;
  mic_device_name: string | null;
  source_kind: string;
  source_exe: string | null;
  is_in_room: number;
}

export interface StorageStats {
  total_bytes: number;
  main_bytes: number;
  audio_bytes: number;
  screen_bytes: number;
  projected_monthly_bytes: number;
  disk_free_bytes: number;
  disk_total_bytes: number;
  files: { name: string; kind: "main" | "audio" | "screen"; bytes: number }[];
  schema_version: number;
}

export interface LearningMemoState {
  key: string;
  memo: string;
  updated_at: string;
  count: number;
  pending_edits?: number;
  min_edits?: number;
  learn: boolean;
  max_chars: number;
}

export interface CorrectedTermItem {
  term: string;
  replaced: string;
  count: number;
}

export interface GlossarySuggestResponse {
  terms: string[];
  merged_glossary: string;
  people: { name: string; person_id: number }[];
  expected_people_ids: number[];
  call_id: number | null;
  error: string | null;
  cost_usd: number | null;
}

export interface LearningState {
  minutes: LearningMemoState;
  corrected_terms: CorrectedTermItem[];
  glossary: string;
}

export interface SettingsBundle {
  settings: SettingItem[];
  languages: { code: string; label: string }[];
  providers: ProviderItem[];
  hf_token: string;
  prompts: PromptItem[];
  presets: PresetItem[];
  me: Partial<PersonItem>;
  storage: StorageStats;
  hotkey_errors?: Record<string, string>;
  learning?: LearningState;
}

export interface PrepareState {
  state: "idle" | "running" | "done" | "error";
  what: "rag";
  model: string;
  status: string;
  fraction: number;
  message: string;
}

export interface ModelsStatus {
  rag: { ready: boolean; status_text: string };
  pyannote: { ready: boolean };
  prepare: PrepareState;
}

export interface HfTestResult {
  ok: boolean;
  status: string;
  badge: string;
  tone: "success" | "warning" | "danger" | "neutral";
  message: string;
  repo: string;
}

export interface RagIndexStatus {
  ready: boolean;
  model_key: string | null;
  provider_id: string | null;
  reason: string;
  auto_index: boolean;
  eligible_meetings: number;
  indexed_meetings: number;
  without_chunks: number;
  chunks: number;
  vectors: number;
  missing_chunks: number;
  missing_meetings: number;
  deferred_meetings: number;
  jobs: { pending: number; running: number; meetings: number; errors: number };
  estimate: {
    local: boolean;
    chunks: number;
    meetings: number;
    without_chunks: number;
    tokens: number;
    cost_usd: number | null;
    batches: number;
    seconds: number;
    measured: boolean;
    text: string;
  };
}
