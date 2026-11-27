export type ThemeMode = "system" | "light" | "dark";

export type NavSection =
  | "preflight"
  | "meetings"
  | "actions"
  | "ask"
  | "people"
  | "activity"
  | "settings";

export interface PendingCallInfo {
  exe: string;
  label: string;
  off_label: string;
  rule: string;
  seconds: number;
  reminder: boolean;
}

export interface AppStatus {
  ok: boolean;
  first_run: boolean;
  recording: RecordingState;
  queue: QueueSnapshot;
  theme: ThemeMode;
  playback_rate: number;
  pending_call?: PendingCallInfo | null;
  hotkey_errors?: Record<string, string>;
}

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
  screen?: { status: string; source: string; app: string; thumb_b64?: string | null } | null;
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

export interface RecordingState {
  state: "idle" | "recording" | "paused" | "saving";
  active: boolean;
  meeting_id?: number;
  title?: string;
  elapsed_s?: number;
  levels?: Record<string, number>;
  health?: Record<string, string>;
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
  partial_status?: { meeting_id: number | null; state: string; summary_id?: number; t_until_ms?: number; left?: number; message?: string };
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

export interface MeetingItem {
  id: number;
  title: string;
  title_user: string | null;
  title_llm: string | null;
  started_at: string;
  duration_ms: number | null;
  status: string;
  platform: string | null;
  language: string;
  cost_usd: number;
  pending_voices: number;
  participants: string[];
  has_screen: boolean;
  pre_summary: string;
}

export interface SummaryDoc {
  id: number;
  kind: string;
  text: string;
  text_llm: string;
  text_edited: string | null;
  provider: string | null;
  model: string | null;
  created_at: string | null;
}

export interface ActionItemRow {
  id: number;
  meeting_id: number;
  meeting_title?: string;
  started_at?: string | null;
  text: string;
  owner_person_id: number | null;
  owner_text?: string | null;
  owner?: string;
  due: string | null;
  overdue?: boolean;
  t_ms: number | null;
  status: string;
}

export interface MarkerItem {
  id: number;
  meeting_id: number;
  t_ms: number;
  note: string | null;
  created_at?: string;
}

export interface MeetingDetail {
  id: number;
  title: string;
  title_user: string | null;
  title_llm: string | null;
  started_at: string;
  ended_at: string | null;
  duration_ms: number | null;
  platform: string | null;
  status: string;
  language: string;
  is_in_room: boolean;
  goal: string | null;
  glossary: string | null;
  has_screen: boolean;
  participants: string[];
  pending_voices: number;
  total_voices: number;
  cost_usd: number;
  summaries: Record<string, SummaryDoc>;
  actions: ActionItemRow[];
  action_proposals?: ActionProposalItem[];
  markers: MarkerItem[];
  request_states: Record<string, { state: string; when: string | null; error: string; reasons: string[] }>;
}

export interface TranscriptRow {
  segment_id: number;
  channel: string;
  t_start_ms: number;
  t_end_ms: number;
  stamp: string;
  name: string;
  role: string;
  person_id: number | null;
  text: string;
  text_original: string;
  text_llm: string | null;
  play_from_ms: number;
}

export interface TimelineData {
  meeting_id: number;
  duration_ms: number;
  lanes: {
    label: string;
    role: string;
    person_id: number | null;
    bars: { t_start_ms: number; t_end_ms: number; segment_id: number; text: string }[];
  }[];
  markers: { id: number; t_ms: number; note: string }[];
}

export interface ReviewVoiceItem {
  cluster_id: number;
  label: string;
  display_name: string;
  channel: string;
  status: string;
  pending: boolean;
  speech_ms: number;
  minutes_text: string;
  person_id: number | null;
  person_name: string;
  similarity: number | null;
  margin: number | null;
  merged_into: number | null;
  has_centroid: boolean;
  learned: boolean;
  llm_person_id: number | null;
  llm_name: string | null;
  llm_confidence: number | null;
  llm_text: string;
  llm_evidence: { segment_id: number; quote: string; t_start_ms: number }[];
  summary: string;
}

export interface ChatMessageRow {
  id: number;
  role: "user" | "assistant";
  text: string;
  provider?: string | null;
  model?: string | null;
  citations: { alias?: string; meeting_id?: number; t_ms: number; segment_id?: number }[];
  trace?: {
    rodadas?: {
      n?: number;
      nota?: string;
      itens?: {
        tipo: "consulta" | "busca";
        ref?: string;
        sql?: string;
        params?: unknown[];
        objetivo?: string;
        status?: string;
        linhas?: number | null;
        texto?: string;
        trechos?: number;
        novos?: number;
        hibrida?: boolean | null;
      }[];
    }[];
    rounds?: { queries?: { sql: string; params?: unknown[]; rows?: number }[] }[];
  } | null;
  cost_usd?: number | null;
  rating?: number | null;
  created_at?: string;
}

export interface PersonItem {
  id: number;
  name: string;
  email: string;
  role: string;
  company: string;
  notes: string;
  is_me: boolean;
  meetings_count: number;
  samples_count: number;
  threshold: number | null;
  sample_cluster_id: number | null;
  sample_meeting_id: number | null;
}

export interface UnknownVoiceGroup {
  group_id: number;
  total_speech_ms: number;
  clusters: {
    cluster_id: number;
    meeting_id: number;
    meeting_title: string;
    started_at: string;
    label: string;
    speech_ms: number;
  }[];
}

export interface SearchResponse {
  query: string;
  hybrid: boolean;
  label?: string;
  reason: string;
  total_hits: number;
  groups: {
    meeting_id: number;
    meeting_title: string;
    meeting_date: string;
    hits: {
      chunk_id: number;
      kind: string;
      kind_label: string;
      t_start_ms: number | null;
      t_end_ms: number | null;
      speakers: string;
      text: string;
      snippet_html: string;
      score: number;
    }[];
  }[];
  coverage?: {
    indexed_meetings: number;
    total_meetings: number;
    chunks: number;
    vectors: number;
    model_key: string | null;
    ready: boolean;
  };
}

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

export interface ProviderItem {
  id: string;
  kind: string;
  api_key: string;
  fast_model: string;
  strong_model: string;
  model: string;
  base_url: string;
  is_active_llm: boolean;
  is_active_embed: boolean;
  tested_at: string | null;
  latency_ms: number | null;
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
  live_enabled: number | null;
  live_names: number | null;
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

export interface ExportOptions {
  meeting_id: number;
  docx_available: boolean;
  video_available: boolean;
  audio_formats: { key: string; label: string; ext: string }[];
  has_audio: boolean;
  has_screen: boolean;
  has_revised: boolean;
  blocking_voices: number;
  reprocessing: boolean;
  active_export: ExportProgressState | null;
}

export interface ExportProgressState {
  export_id: string;
  meeting_id: number;
  kind: "audio" | "video";
  format: string;
  state: "running" | "done" | "cancelled" | "error";
  stage: string;
  percent: number;
  filename: string;
  download_url: string;
  message: string;
}

export interface PrepareState {
  state: "idle" | "running" | "done" | "error";
  what: "live" | "rag";
  model: string;
  status: string;
  fraction: number;
  message: string;
}

export interface ModelsStatus {
  live: { ready: boolean; missing: string[]; missing_size_mb: number; required: string[]; status_text: string };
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

export interface AboutInfo {
  name: string;
  version: string;
  version_label: string;
  tagline: string;
  author: string;
  repository: string;
  license: string;
  donation_email: string;
  pix_amount: string;
  paypal_amount: string;
  paypal_url: string;
  python: string;
  system: string;
  credits: { name: string; license: string }[];
}

export interface BriefingActionItem {
  action_id: number;
  text: string;
  owner: string;
  due: string | null;
  overdue: boolean;
  meeting_title: string;
}

export interface BriefingPointItem {
  text: string;
  meeting_title: string;
}

export interface PreMeetingBriefing {
  person_ids: number[];
  overdue_actions: BriefingActionItem[];
  open_actions: BriefingActionItem[];
  open_points: BriefingPointItem[];
  decisions: BriefingPointItem[];
  recent_meetings: string[];
  suggested_goal: string;
}

export interface BriefingResponse {
  resolved_person_ids: number[];
  briefing: PreMeetingBriefing | null;
}

export interface ActionProposalItem {
  action_id: number;
  action_meeting_id?: number;
  status: string;
  reason: string;
  text: string;
  owner?: string;
  meeting_title?: string;
  segment_ids?: number[];
  segments?: { segment_id: number; t_start_ms: number }[];
}

export interface LearningMemoState {
  key: string;
  memo: string;
  updated_at: string;
  count: number;
  pending_edits?: number;
  min_edits?: number;
  min_ratings?: number;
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

export interface PersonSamplePlay {
  meeting_id: number;
  channel: string | null;
  t0_ms: number;
  t1_ms: number;
}

export interface PersonSampleItem {
  id: number;
  profile_id: number;
  model: string;
  meeting_id: number | null;
  meeting_title: string;
  source: string;
  created_at: string | null;
  play: PersonSamplePlay | null;
}

export interface PersonSamplesResponse {
  person_id: number;
  samples: PersonSampleItem[];
  suggested_groups: number[][];
}

export interface LearningState {
  minutes: LearningMemoState;
  suggest: LearningMemoState;
  corrected_terms: CorrectedTermItem[];
  glossary: string;
}
