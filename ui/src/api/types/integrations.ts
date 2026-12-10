// Contratos de integrações (F6.18, U-234 a U-236)

export type ContactSyncMode = "existing_and_meetings" | "all";
export type ContactSyncSource = "m365" | "local_json" | "upload";

export interface IntegrationsStatusResponse {
  enabled: boolean;
  m365_configured: boolean;
  m365_connected: boolean;
  dpapi_available: boolean;
  ics_configured: boolean;
  local_json_configured: boolean;
  sync_mode: ContactSyncMode;
  include_org_users: boolean;
  admin_consent_blocked: boolean;
  last_error: string;
  power_automate_template: string;
}

export interface M365TestResponse {
  ok: boolean;
  error?: string;
  admin_consent_required?: boolean;
  capabilities?: {
    me: boolean;
    people: boolean;
    calendar: boolean;
    org_users: boolean;
  };
  admin_consent_blocked_for?: string[];
}

export interface ContactDiffChange {
  before: string;
  after: string;
}

export interface ContactDiffItem {
  action: string;
  person_id: number | null;
  name: string;
  email: string;
  role: string;
  company: string;
  changes: Record<string, ContactDiffChange>;
  reason: string;
}

export interface ContactsPreviewResponse {
  source: ContactSyncSource;
  mode: ContactSyncMode;
  total_input: number;
  counts: {
    create: number;
    update: number;
    unchanged: number;
    skipped_ambiguous: number;
    skipped_mode: number;
  };
  to_create: ContactDiffItem[];
  to_update: ContactDiffItem[];
  skipped_ambiguous: ContactDiffItem[];
}

export interface ContactsApplyResponse {
  created: number;
  updated: number;
  unchanged: number;
  skipped_ambiguous: number;
  skipped_mode: number;
}

export interface CalendarEventItem {
  title: string;
  start_at: string;
  end_at: string;
  source: string;
  is_online: boolean;
  attendees_count: number;
  participants_text: string;
  expected_people_ids: number[];
}

export interface CalendarTodayResponse {
  enabled: boolean;
  events: CalendarEventItem[];
  active_event: CalendarEventItem | null;
  sources: string[];
  errors: Record<string, string>;
}
