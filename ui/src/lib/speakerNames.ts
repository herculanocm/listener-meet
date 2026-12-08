import type { TranscriptRow } from "../api/types";

// Metadados de pessoa para exibição curta consistente com listener/pipeline/voices.py (F6.14)
export interface SpeakerNameMeta {
  name: string;
  nickname?: string | null;
  role?: string | null;
  company?: string | null;
}

type MetaKind = "role" | "company" | "tag";

const NAME_PARTICLES = new Set([
  "da", "de", "do", "das", "dos", "e", "del", "di",
  "van", "von", "la", "le", "du", "den", "der", "della", "y",
]);
const PAREN_RE = /\(([^()]+)\)/g;
const SEP_RE = /(?:\s+[-–—]\s+|\s*[|/]\s*)/;
const ALNUM_RE = /[\p{L}\p{N}]/u;

function normName(text: string): string {
  return text
    .normalize("NFKD")
    .replace(/\p{M}/gu, "")
    .toLowerCase()
    .trim()
    .replace(/\s+/g, " ");
}

function cleanTokens(text: string): string[] {
  return text.trim().split(/\s+/).filter((tok) => tok.length > 0 && ALNUM_RE.test(tok));
}

function groupNameUnits(tokens: readonly string[]): string[] {
  const units: string[] = [];
  const pending: string[] = [];
  for (const tok of tokens) {
    if (NAME_PARTICLES.has(tok.toLowerCase())) {
      pending.push(tok);
      continue;
    }
    units.push(pending.length > 0 ? `${pending.join(" ")} ${tok}` : tok);
    pending.length = 0;
  }
  if (pending.length > 0) {
    const tail = pending.join(" ");
    if (units.length > 0) units[units.length - 1] = `${units[units.length - 1]} ${tail}`;
    else units.push(tail);
  }
  return units;
}

// Separa nome-base das tags `(...)` e separadores `-`/meia-risca/`—`/`|`/`/`, preservando hífen colado ("Jean-Luc")
function parseNameAndTags(fullName: string): { units: string[]; tags: string[] } {
  const raw = fullName.trim();
  if (!raw) return { units: [], tags: [] };

  const parenTags: string[] = [];
  for (const match of raw.matchAll(PAREN_RE)) {
    const inner = match[1].trim();
    if (ALNUM_RE.test(inner)) parenTags.push(inner);
  }
  const rest = raw.replace(PAREN_RE, " ").trim();
  const parts = rest
    ? rest.split(SEP_RE).map((part) => part.trim()).filter((part) => part.length > 0)
    : [];
  let baseTokens = parts.length > 0 ? cleanTokens(parts[0]) : [];
  const sepTags = parts.slice(1).filter((part) => ALNUM_RE.test(part));

  const seen = new Set<string>();
  let tags: string[] = [];
  for (const tag of [...parenTags, ...sepTags]) {
    const key = normName(tag);
    if (key && !seen.has(key)) {
      seen.add(key);
      tags.push(tag);
    }
  }
  if (baseTokens.length === 0 && tags.length > 0) {
    baseTokens = cleanTokens(tags[0]);
    tags = tags.slice(1);
  }
  if (baseTokens.length === 0) return { units: [raw], tags: [] };
  return { units: groupNameUnits(baseTokens), tags };
}

class NameState {
  readonly pid: number;
  readonly units: string[];
  take: number;
  readonly nickSurnames: string[];
  readonly role: string;
  readonly company: string;
  readonly tags: string[];
  readonly quals: string[];
  readonly fallback: string;

  constructor(pid: number, raw: string | SpeakerNameMeta) {
    const meta: SpeakerNameMeta = typeof raw === "string" ? { name: raw } : raw;
    const { units: nameUnits, tags } = parseNameAndTags(meta.name);
    const nick = (meta.nickname ?? "").trim();
    this.pid = pid;
    this.units = nick ? [nick] : [...nameUnits];
    this.take = 1;
    this.nickSurnames = nick ? nameUnits.slice(1) : [];
    this.role = (meta.role ?? "").trim();
    this.company = (meta.company ?? "").trim();
    this.tags = tags;
    this.quals = [];
    this.fallback = nick || meta.name.trim();
  }

  baseLabel(): string {
    return this.units.length > 0 ? this.units.slice(0, this.take).join(" ") : this.fallback;
  }

  label(): string {
    const base = this.baseLabel();
    return this.quals.length > 0 ? `${base} (${this.quals.join(" · ")})` : base;
  }
}

function metaValues(st: NameState, kind: MetaKind): string[] {
  const existing = new Set(st.quals.map(normName));
  if (kind === "tag") {
    return st.tags.filter((tag) => !existing.has(normName(tag)));
  }
  const val = kind === "role" ? st.role : st.company;
  return val && !existing.has(normName(val)) ? [val] : [];
}

function unitInLabel(unit: string, label: string): boolean {
  const normU = normName(unit);
  const normL = normName(label);
  if (!normU || !normL) return false;
  const uWords = normU.split(" ");
  const lWords = normL.split(" ");
  if (uWords.length <= lWords.length) {
    for (let i = 0; i <= lWords.length - uWords.length; i += 1) {
      if (uWords.every((w, j) => lWords[i + j] === w)) return true;
    }
  }
  const labelSet = new Set(lWords);
  const sigWords = uWords.filter((w) => !NAME_PARTICLES.has(w));
  return sigWords.length > 0 && sigWords.every((w) => labelSet.has(w));
}

function groupByLabel(states: readonly NameState[]): Map<string, NameState[]> {
  const groups = new Map<string, NameState[]>();
  for (const st of states) {
    const key = normName(st.label());
    const list = groups.get(key);
    if (list) list.push(st);
    else groups.set(key, [st]);
  }
  return groups;
}

function expandUnits(states: readonly NameState[]): void {
  for (;;) {
    let grew = false;
    for (const group of groupByLabel(states).values()) {
      if (group.length <= 1) continue;
      for (const st of group) {
        if (st.take < st.units.length) {
          st.take += 1;
          grew = true;
        }
      }
    }
    if (!grew) break;
  }
}

function candidateLabel(st: NameState, vals: readonly string[]): string {
  if (vals.length === 0) return st.label();
  return `${st.baseLabel()} (${[...st.quals, ...vals].join(" · ")})`;
}

function disambiguateByMeta(states: readonly NameState[]): boolean {
  let changed = false;
  for (const kind of ["role", "company", "tag"] as const) {
    for (const group of groupByLabel(states).values()) {
      if (group.length <= 1) continue;
      const valsByPid = new Map<number, string[]>();
      const cands = new Set<string>();
      for (const st of group) {
        const vals = metaValues(st, kind);
        valsByPid.set(st.pid, vals);
        cands.add(normName(candidateLabel(st, vals)));
      }
      if (cands.size <= 1) continue;
      for (const st of group) {
        const vals = valsByPid.get(st.pid);
        if (vals && vals.length > 0) st.quals.push(...vals);
      }
      changed = true;
    }
  }
  return changed;
}

function unlockNickSurnames(states: readonly NameState[]): boolean {
  let changed = false;
  for (const group of groupByLabel(states).values()) {
    if (group.length <= 1) continue;
    for (const st of group) {
      while (st.nickSurnames.length > 0) {
        const unit = st.nickSurnames.shift();
        if (unit === undefined) break;
        if (!unitInLabel(unit, st.baseLabel())) {
          st.units.push(unit);
          st.take = st.units.length;
          changed = true;
          break;
        }
      }
    }
  }
  return changed;
}

// Nome curto por pessoa na reunião com apelido, limpeza de tags, partículas e desempate por metadados (D-166, F6.14)
export function shortDisplayNames(people: ReadonlyMap<number, string | SpeakerNameMeta>): Map<number, string> {
  const states: NameState[] = [];
  for (const [pid, raw] of people) states.push(new NameState(pid, raw));

  for (;;) {
    expandUnits(states);
    if (disambiguateByMeta(states)) continue;
    if (unlockNickSurnames(states)) continue;
    break;
  }

  const out = new Map<number, string>();
  for (const st of states) out.set(st.pid, st.label());
  return out;
}

export function buildTranscriptDisplayNames(rows: readonly TranscriptRow[]): Map<number, string> {
  const people = new Map<number, SpeakerNameMeta>();
  for (const r of rows) {
    if (r.person_id == null) continue;
    const prev = people.get(r.person_id);
    if (!prev) people.set(r.person_id, { name: r.name, role: r.role });
    else if (!prev.role && r.role) people.set(r.person_id, { ...prev, role: r.role });
  }
  return shortDisplayNames(people);
}

export function transcriptSpeakerLabel(row: TranscriptRow, displayNames?: ReadonlyMap<number, string> | null): string {
  if (row.display_name) return row.display_name;
  if (row.person_id != null) return displayNames?.get(row.person_id) ?? row.name;
  return row.name;
}

export function speakerIdentityKey(personId: number | null | undefined, name: string): string {
  return personId != null ? `p:${personId}` : `u:${name}`;
}

export function speakerFilterKey(row: TranscriptRow): string {
  return speakerIdentityKey(row.person_id, row.name);
}

export function resolveSpeakerColor(
  colors: ReadonlyMap<string, string>,
  personId: number | null | undefined,
  name: string,
  fallback = "var(--speaker-0)",
): string {
  return colors.get(speakerIdentityKey(personId, name)) ?? colors.get(name) ?? fallback;
}

export function roleInDisplayName(displayName: string, role: string | null | undefined): boolean {
  const normRole = normName(role ?? "");
  if (!normRole || !displayName) return false;
  const text = displayName.trim();
  if (!text.endsWith(")")) return false;
  const openIdx = text.lastIndexOf("(");
  if (openIdx <= 0) return false;
  const inner = text.slice(openIdx + 1, -1);
  return normRole === normName(inner) || inner.split("·").some((part) => normName(part) === normRole);
}

export function computeContinuedFlags(rows: readonly TranscriptRow[]): boolean[] {
  return rows.map((row, idx) => (
    idx > 0
    && speakerFilterKey(rows[idx - 1]) === speakerFilterKey(row)
    && rows[idx - 1].role === row.role
  ));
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
