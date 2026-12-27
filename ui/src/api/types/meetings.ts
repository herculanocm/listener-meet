// Tipos de reuniões, transcrição, revisão, busca, exportação e chat (F6.3, contrato 14)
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
  series_id?: number | null;
  series_name?: string | null;
}

export interface MinutesReviewItem {
  key: string;
  text: string;
  owner?: string;
  due?: string;
  segment_ids: number[];
  confirmed?: boolean;
}

export interface SummaryDoc {
  version?: string;
  pending_review?: boolean;
  items?: MinutesReviewItem[];
  id: number;
  kind: string;
  text: string;
  text_llm: string;
  text_edited: string | null;
  provider: string | null;
  model: string | null;
  created_at: string | null;
  template?: string;
}

export interface MinutesTemplateItem {
  id: string;
  label: string;
  description: string;
  guidance: string;
  default_guidance: string;
  is_custom: boolean;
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
  owner_display_name?: string;
  due: string | null;
  overdue?: boolean;
  t_ms: number | null;
  status: string;
  series_id?: number | null;
  series_name?: string | null;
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

export interface MarkerItem {
  id: number;
  meeting_id: number;
  t_ms: number;
  note: string | null;
  created_at?: string;
}

export interface LlmRequestStateItem {
  state: string;
  when: string | null;
  error: string;
  reasons: string[];
  custom?: string[];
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
  pending_language?: string | null;
  pending_language_job_id?: number | null;
  is_in_room: boolean;
  goal: string | null;
  glossary: string | null;
  minutes_template?: string;
  series_id?: number | null;
  series_name?: string | null;
  has_screen: boolean;
  strong_image_capable?: boolean;
  minutes_visual_default?: boolean;
  minutes_max_images?: number;
  participants: string[];
  pending_voices: number;
  total_voices: number;
  cost_usd: number;
  summaries: Record<string, SummaryDoc>;
  actions: ActionItemRow[];
  action_proposals?: ActionProposalItem[];
  markers: MarkerItem[];
  request_states: Record<string, LlmRequestStateItem>;
}

export interface TranscriptRow {
  segment_id: number;
  channel: string;
  t_start_ms: number;
  t_end_ms: number;
  stamp: string;
  name: string;
  display_name?: string;
  role: string;
  person_id: number | null;
  cluster_id?: number | null;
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
    display_name?: string;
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
  voice_ranking?: { person_id: number; person_name: string; similarity: number }[];
  learn_hint?: { new_ref: boolean; total: number } | null;
}

export interface AskCoverage {
  escopo: number;
  transcritas: number;
  indexadas: number;
  com_vetores: number;
  vetores_parciais: number;
  em_fila: number;
  citadas: number;
  modelo_vetores: string | null;
  modo: "sql" | "palavras" | "hibrida" | "sem_consulta";
  sql: boolean;
  busca_lexical: boolean;
  parcial: boolean;
}

export interface ChatMessageRow {
  id: number;
  role: "user" | "assistant";
  text: string;
  provider?: string | null;
  model?: string | null;
  citations: { alias?: string; meeting_id?: number; t_ms: number; segment_id?: number }[];
  trace?: {
    cobertura?: AskCoverage;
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
    filtros?: {
      texto?: string;
      pessoas?: number[];
      de?: string | null;
      ate?: string | null;
      reunioes?: number[];
      excluidas?: number[];
      serie?: number | null;
    } | null;
    rounds?: { queries?: { sql: string; params?: unknown[]; rows?: number }[] }[];
  } | null;
  cost_usd?: number | null;
  rating?: number | null;
  created_at?: string;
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

export interface ScreenChunkMeta {
  idx: number;
  t_start_ms: number;
  t_end_ms: number;
  frames: number;
  width: number;
  height: number;
  codec: string;
  bytes: number;
}

export interface ScreenChunksResponse {
  meeting_id: number;
  chunks: ScreenChunkMeta[];
}

export interface ScreenChapterItem {
  id: number;
  idx: number;
  t_ms: number;
  chunk_idx: number;
  width: number;
  height: number;
  diff_score: number;
}

export interface ScreenChaptersResponse {
  meeting_id: number;
  chapters: ScreenChapterItem[];
}

export type MeetingBulkAction = "delete" | "set_series" | "reprocess" | "delete_screen";

export interface MeetingBulkItemResult {
  meeting_id: number;
  ok: boolean;
  message?: string;
  cancelled_jobs?: number;
  job_id?: number;
  changed?: boolean;
  series_id?: number | null;
  chunks?: number;
  bytes?: number;
  skipped?: boolean;
}

export interface MeetingBulkResponse {
  action: MeetingBulkAction;
  total: number;
  succeeded: number;
  failed: number;
  results: MeetingBulkItemResult[];
}

export type RadarTag = "mine" | "waiting" | "others" | "unassigned" | "decisions" | "overdue" | "repeated" | "renegotiated" | "proposals";

export interface RadarSource {
  meeting_id: number;
  meeting_title: string;
  started_at: string;
  series_name: string | null;
  t_ms: number | null;
}

export interface RadarProposal extends RadarSource {
  status: "feita" | "descartada";
  version: string;
  reason: string;
}

export interface RadarOrigin extends RadarSource {
  id: number | null;
  key: string;
  text: string;
  version?: string;
  owner?: string;
  owner_person_id?: number | null;
  is_me?: boolean;
  awaiting?: boolean;
  due?: string | null;
  uncertain?: boolean;
  proposals: RadarProposal[];
}

export interface RadarGroup {
  origins: RadarOrigin[];
  meetings: number;
  tags: RadarTag[];
}

export interface ActionRadar {
  counts: Record<RadarTag | "all", number>;
  groups: RadarGroup[];
}
