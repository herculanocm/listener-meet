export interface ModelKey {
  provider: string;
  model: string;
}

export interface ProductivityMeeting {
  id: number;
  title: string;
  started_at: string;
  series_id: number | null;
  series_name: string | null;
  duration_ms: number | null;
  minutes: "missing" | "unavailable" | "empty" | "decided";
}

export interface ProductivityReport {
  series: { id: number; name: string }[];
  options: ModelKey[];
  meetings: ProductivityMeeting[];
  projects: { series_name: string | null; meetings: number[]; duration_ms: number | null; measured: number }[];
  topics: { series_name: string; text: string; meetings: number[] }[];
  models: (ModelKey & {
    meetings: number[]; summaries: number; edited: number; calls: number; cost_usd: number | null; unpriced: number; unlinked: number;
  })[];
  actions: { pending: number; done: number; measured: number; mean_days: number | null };
  proposals: { accepted: number; decided: number };
  voices: { total: number; reviewed: number; matched: number; verified: number; suggested: number; accepted: number };
}
