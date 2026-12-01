import type { RecordingState } from "./recording";
import type { QueueSnapshot } from "./settings";

// Tipos comuns de navegação, tema e status geral (F6.3, contrato 14 e 15)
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
  meeting_split?: number;
  sidebar_collapsed?: boolean;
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
