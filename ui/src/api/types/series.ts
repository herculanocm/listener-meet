// Tipos de Séries / Projetos para agrupar reuniões recorrentes (F6.11, U-225)
export interface SeriesItem {
  id: number;
  name: string;
  description: string | null;
  glossary: string | null;
  default_participants: string | null;
  minutes_template: string | null;
  created_at: string;
  updated_at: string;
  meetings_count: number;
}

export interface ProjectMeeting {
  meeting_id: number;
  title: string;
  started_at: string;
  state: "selected" | "missing" | "pending" | "outdated" | "empty";
  summary_id?: number;
}

interface ProjectEvidence {
  meeting_id: number;
  text: string;
  t_ms: number | null;
}

export type ProjectItem = ProjectEvidence & (
  | { kind: "decision" | "point" }
  | {
      kind: "action";
      action_id: number;
      owner_id: number | null;
      owner: string;
      due: string | null;
      status: "aberta" | "feita";
      overdue: boolean;
      due_history: { before: string | null; after: string | null; at: string }[];
    }
);

export interface ProjectComparison {
  relation: "only_latest" | "only_previous" | "repeated" | "confirmed" | "possible_match" | "possible_reschedule";
  before: ProjectItem | null;
  after: ProjectItem | null;
}

export interface ProjectMemory {
  series_id: number;
  history: ProjectMeeting[];
  comparisons: ProjectComparison[];
  confirmed_changes: SeriesChange[];
}

export interface ChangeSource extends ProjectEvidence {
  segment_id: number;
  started_at: string;
  title: string;
  t_ms: number;
  quote: string;
  owner?: string;
  due?: string;
}

export interface SeriesChange {
  id: number;
  kind: "decision" | "owner" | "due";
  before: ChangeSource;
  after: ChangeSource;
  state: "pending" | "confirmed" | "distinct" | "later";
  changed: boolean;
  version: string;
}
