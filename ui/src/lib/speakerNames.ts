import type { TranscriptRow } from "../api/types";

const NAME_PARTICLES = new Set(["da", "de", "do", "das", "dos", "e"]);

function normName(text: string): string {
  return text
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .trim()
    .replace(/\s+/g, " ");
}

function splitNameUnits(fullName: string): string[] {
  const tokens = fullName.trim().split(/\s+/).filter(Boolean);
  if (tokens.length === 0) return [];
  const units: string[] = [tokens[0]];
  const pending: string[] = [];
  for (let i = 1; i < tokens.length; i += 1) {
    const tok = tokens[i];
    if (NAME_PARTICLES.has(tok.toLowerCase())) {
      pending.push(tok);
      continue;
    }
    units.push(pending.length > 0 ? `${pending.join(" ")} ${tok}` : tok);
    pending.length = 0;
  }
  if (pending.length > 0) units[units.length - 1] = `${units[units.length - 1]} ${pending.join(" ")}`;
  return units;
}

// Primeiro nome por pessoa na reunião; em caso de homônimos, acrescenta o próximo nome até distinguir (D-166)
export function shortDisplayNames(people: ReadonlyMap<number, string>): Map<number, string> {
  const units = new Map<number, string[]>();
  const take = new Map<number, number>();
  for (const [pid, name] of people) {
    units.set(pid, splitNameUnits(name));
    take.set(pid, 1);
  }
  for (;;) {
    const groups = new Map<string, number[]>();
    for (const [pid, name] of people) {
      const u = units.get(pid) ?? [];
      const n = take.get(pid) ?? 1;
      const label = u.length > 0 ? u.slice(0, n).join(" ") : name.trim();
      const key = normName(label);
      const list = groups.get(key);
      if (list) list.push(pid);
      else groups.set(key, [pid]);
    }
    let grew = false;
    for (const pids of groups.values()) {
      if (pids.length <= 1) continue;
      for (const pid of pids) {
        const u = units.get(pid) ?? [];
        const n = take.get(pid) ?? 1;
        if (n < u.length) {
          take.set(pid, n + 1);
          grew = true;
        }
      }
    }
    if (!grew) break;
  }
  const out = new Map<number, string>();
  for (const [pid, name] of people) {
    const u = units.get(pid) ?? [];
    const n = take.get(pid) ?? 1;
    out.set(pid, u.length > 0 ? u.slice(0, n).join(" ") : name.trim());
  }
  return out;
}

export function buildTranscriptDisplayNames(rows: readonly TranscriptRow[]): Map<number, string> {
  const people = new Map<number, string>();
  for (const r of rows) {
    if (r.person_id != null && !people.has(r.person_id)) people.set(r.person_id, r.name);
  }
  return shortDisplayNames(people);
}

export function transcriptSpeakerLabel(row: TranscriptRow, displayNames?: ReadonlyMap<number, string> | null): string {
  if (row.display_name) return row.display_name;
  if (row.person_id != null) return displayNames?.get(row.person_id) ?? row.name;
  return row.name;
}

export function speakerFilterKey(row: TranscriptRow): string {
  return row.person_id != null ? `p:${row.person_id}` : `u:${row.name}`;
}

export function speakerFilterOptions(
  rows: readonly TranscriptRow[],
  displayNames?: ReadonlyMap<number, string> | null,
): { key: string; label: string }[] {
  const seen = new Set<string>();
  const out: { key: string; label: string }[] = [];
  for (const r of rows) {
    const key = speakerFilterKey(r);
    if (seen.has(key)) continue;
    seen.add(key);
    out.push({ key, label: transcriptSpeakerLabel(r, displayNames) });
  }
  return out;
}
