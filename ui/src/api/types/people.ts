// Tipos de pessoas, perfis de voz, amostras e dossiê pré-reunião (F6.3, contrato 14, F6.14)
export interface PersonItem {
  id: number;
  name: string;
  nickname?: string;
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
  edited_minutes?: BriefingPointItem[];
  confirmed_changes?: import("./series").SeriesChange[];
  open_points: BriefingPointItem[];
  decisions: BriefingPointItem[];
  recent_meetings: string[];
  suggested_goal: string;
}

export interface BriefingResponse {
  resolved_person_ids: number[];
  briefing: PreMeetingBriefing | null;
}

export interface PersonSamplePlay {
  meeting_id: number;
  channel: string | null;
  t0_ms: number;
  t1_ms: number;
}

export interface SampleAlertItem {
  embedding_id: number;
  profile_id: number;
  person_id: number;
  person_name: string;
  model: string;
  meeting_id: number | null;
  meeting_title: string;
  reason: "baixa_coesao" | "mais_proxima_de_outra" | string;
  self_similarity: number;
  other_person_id: number | null;
  other_person_name: string | null;
  other_similarity: number | null;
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
  alert?: SampleAlertItem | null;
}

export interface PersonSamplesResponse {
  person_id: number;
  samples: PersonSampleItem[];
  suggested_groups: number[][];
}

export interface VoiceHealthResponse {
  total: number;
  alerts: SampleAlertItem[];
  counts_by_person: Record<string, number>;
}

export interface RetroactiveMatchItem {
  cluster_id: number;
  meeting_id: number;
  meeting_title: string;
  started_at: string | null;
  channel: string;
  label: string;
  speech_ms: number;
  status: string;
  current_person_id: number | null;
  suggested_person_id: number;
  suggested_person_name: string;
  similarity: number;
  margin: number;
  threshold: number;
  above_threshold: boolean;
  t_start_ms: number | null;
  t_end_ms: number | null;
}

export interface RetroactivePreviewResponse {
  scanned: number;
  total: number;
  above_threshold_count: number;
  matches: RetroactiveMatchItem[];
}
