export interface ScreenSelection {
  version: string;
  chapters: number[];
}

export interface GenerationPreview {
  provider: string;
  models: Partial<Record<"minutes" | "executive" | "pre_summary", string>>;
  version: string;
  capable: boolean;
  costs: (number | null)[];
  by_duration: boolean;
  frames: { idx: number; t_ms: number; jpeg: string }[];
}
