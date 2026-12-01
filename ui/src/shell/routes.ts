import type { NavSection } from "../api/types";

// Roteamento por hash URL da janela principal e janela avulsa (F6.3, 1E.2, contrato 13)
export type AppRoute =
  | { kind: "standalone"; meetingId: number }
  | { kind: "workspace"; section: NavSection; meetingId: number | null };

const VALID_SECTIONS: ReadonlySet<string> = new Set<NavSection>([
  "preflight",
  "meetings",
  "actions",
  "ask",
  "people",
  "activity",
  "settings",
]);

export function getHashPath(rawHash = window.location.hash): string {
  const clean = rawHash.replace(/^#/, "").split("?")[0] ?? "";
  return clean.startsWith("/") ? clean : "/";
}

export function parseHashRoute(rawHash = window.location.hash): AppRoute {
  const path = getHashPath(rawHash);
  const standaloneMatch = path.match(/^\/meeting\/(\d+)$/);
  if (standaloneMatch) {
    return { kind: "standalone", meetingId: Number(standaloneMatch[1]) };
  }
  const meetingMatch = path.match(/^\/meetings\/(\d+)$/);
  if (meetingMatch) {
    return { kind: "workspace", section: "meetings", meetingId: Number(meetingMatch[1]) };
  }
  const seg = path.replace(/^\/+/, "").split("/")[0] ?? "";
  const section: NavSection = VALID_SECTIONS.has(seg) ? (seg as NavSection) : "meetings";
  return { kind: "workspace", section, meetingId: null };
}

export function buildWorkspaceHash(section: NavSection, meetingId: number | null = null): string {
  if (section === "meetings" && meetingId != null) {
    return `#/meetings/${meetingId}`;
  }
  return `#/${section}`;
}

export function navigateHash(section: NavSection, meetingId: number | null = null): void {
  const next = buildWorkspaceHash(section, meetingId);
  if (window.location.hash !== next) {
    window.location.hash = next;
  }
}
