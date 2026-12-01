// Tipos de pessoas, perfis de voz, amostras e dossiê pré-reunião (F6.3, contrato 14)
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
