import type { CalendarEventItem, DeviceSnapshot } from "../../api/types";

const WINDOW_MS = 15 * 60_000;

function normalizeTitle(value: string): string {
  return value.normalize("NFKD").replace(/\p{Mn}/gu, "").toLowerCase().trim().replace(/\s+/g, " ");
}

export function teamsSource(apps: DeviceSnapshot["apps"], kind: "app" | "system", pid: number | null, exe: string) {
  const candidates = apps.filter((app) => app.exe.toLowerCase() === exe.toLowerCase());
  const selected = kind === "app" && pid != null
    ? candidates.find((app) => app.pid === pid)
    : candidates.length === 1 ? candidates[0] : undefined;
  // F6.17 só fornece suggested_title ao reconhecer uma janela do Teams, inclusive no navegador.
  const subject = selected?.suggested_title?.trim() ?? "";
  return { subject, teams: Boolean(subject) || /^(ms-)?teams\.exe$/i.test(exe) };
}

export function sameEvent(a: CalendarEventItem | null, b: CalendarEventItem): boolean {
  return Boolean(a && a.title === b.title && a.start_at === b.start_at && a.end_at === b.end_at);
}

function limits(event: CalendarEventItem): [number, number] {
  const start = Date.parse(event.start_at);
  return [start - WINDOW_MS, Math.max(Date.parse(event.end_at), start + WINDOW_MS) + 1];
}

export function nextBoundary(events: CalendarEventItem[], now: number): number {
  return events.flatMap(limits).reduce((next, t) => t > now && t < next ? t : next, Infinity);
}

export function matchingEvent(
  subject: string, events: CalendarEventItem[], active: CalendarEventItem | null, now = Date.now(),
): CalendarEventItem | null {
  const key = normalizeTitle(subject);
  const matches = events.filter((event) => {
    const [from, until] = limits(event);
    return (!key || normalizeTitle(event.title) === key) && from <= now && now < until;
  });
  if (!key) return matches.find((event) => sameEvent(active, event)) ?? null;
  if (matches.length === 1) return matches[0];
  return matches.find((event) => sameEvent(active, event)) ?? null;
}

export function scheduledTitle(event: CalendarEventItem): string {
  const title = event.title.trim();
  const start = new Date(event.start_at);
  if (!title || !Number.isFinite(start.getTime())) return title;
  const pad = (n: number) => String(n).padStart(2, "0");
  const date = [pad(start.getDate()), pad(start.getMonth() + 1), start.getFullYear()].join("/");
  const suffix = " — " + date + " " + pad(start.getHours()) + ":" + pad(start.getMinutes());
  return title.endsWith(suffix) ? title : title + suffix;
}
