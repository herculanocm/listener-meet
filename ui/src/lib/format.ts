// Formatadores e utilitários de data, plural e falantes (F6.3, 0B.3, contrato 16)
export { applyTheme, readStoredTheme, resolveEffectiveTheme } from "./theme";

const DATE_TIME_FMT = new Intl.DateTimeFormat("pt-BR", {
  day: "2-digit",
  month: "2-digit",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
});

const SHORT_DATE_FMT = new Intl.DateTimeFormat("pt-BR", {
  day: "2-digit",
  month: "2-digit",
  year: "numeric",
});

const PLURAL_RULES = new Intl.PluralRules("pt-BR");

export type DateGroupLabel = "Hoje" | "Ontem" | "Esta semana" | "Este mês" | "Antes";

function parseCalendarDate(iso: string): Date | null {
  const dateOnly = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso.trim());
  if (dateOnly) {
    return new Date(Number(dateOnly[1]), Number(dateOnly[2]) - 1, Number(dateOnly[3]));
  }
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return null;
  return new Date(parsed.getFullYear(), parsed.getMonth(), parsed.getDate());
}

export function formatDuration(ms: number | null | undefined): string {
  if (!ms || ms <= 0) return "0:00";
  const totalSec = Math.floor(ms / 1000);
  const h = Math.floor(totalSec / 3600);
  const m = Math.floor((totalSec % 3600) / 60);
  const s = totalSec % 60;
  if (h > 0) return `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

export function formatSeconds(sec: number | undefined): string {
  return formatDuration((sec || 0) * 1000);
}

export function formatStamp(ms: number | null | undefined): string {
  if (ms == null || ms < 0) return "00:00";
  const totalSec = Math.floor(ms / 1000);
  const m = Math.floor(totalSec / 60);
  const s = totalSec % 60;
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

export function formatDate(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso.slice(0, 10);
  return DATE_TIME_FMT.format(d);
}

export function formatShortDate(iso: string | null | undefined): string {
  if (!iso) return "Sem prazo";
  const clean = iso.length === 10 ? `${iso}T12:00:00` : iso;
  const d = new Date(clean);
  if (Number.isNaN(d.getTime())) return iso;
  return SHORT_DATE_FMT.format(d);
}

export function formatUsd(usd: number | null | undefined): string {
  if (!usd || usd <= 0) return "US$ 0,00";
  return `US$ ${usd.toFixed(usd < 0.01 ? 4 : 2).replace(".", ",")}`;
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  const units = ["KB", "MB", "GB", "TB"];
  let val = bytes / 1024;
  let idx = 0;
  while (val >= 1024 && idx < units.length - 1) {
    val /= 1024;
    idx++;
  }
  return `${val.toFixed(1).replace(".", ",")} ${units[idx]}`;
}

export function plural(n: number, singular: string, pluralForm: string): string {
  return `${n} ${PLURAL_RULES.select(Math.abs(n)) === "one" ? singular : pluralForm}`;
}

export function relativeDue(iso: string | null | undefined): string {
  if (!iso) return "Sem prazo";
  const target = parseCalendarDate(iso);
  if (!target) return iso;
  const now = new Date();
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const diffDays = Math.round((target.getTime() - today.getTime()) / 86_400_000);
  if (diffDays === 0) return "hoje";
  if (diffDays < 0) return `há ${plural(Math.abs(diffDays), "dia", "dias")}`;
  return `em ${plural(diffDays, "dia", "dias")}`;
}

export function dateGroup(iso: string | null | undefined): DateGroupLabel {
  if (!iso) return "Antes";
  const target = parseCalendarDate(iso);
  if (!target) return "Antes";
  const now = new Date();
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const diffDays = Math.round((today.getTime() - target.getTime()) / 86_400_000);
  if (diffDays <= 0) return "Hoje";
  if (diffDays === 1) return "Ontem";
  if (diffDays < 7) return "Esta semana";
  if (target.getFullYear() === today.getFullYear() && target.getMonth() === today.getMonth()) {
    return "Este mês";
  }
  return "Antes";
}

export function speakerColor(name: string): string {
  let hash = 0;
  for (let i = 0; i < name.length; i++) {
    hash = (hash * 31 + name.charCodeAt(i)) | 0;
  }
  const idx = Math.abs(hash) % 8;
  return `var(--speaker-${idx})`;
}

export function speakerColorsByOrder(names: string[]): Map<string, string> {
  const map = new Map<string, string>();
  let idx = 0;
  for (const name of names) {
    if (!name || map.has(name)) continue;
    map.set(name, `var(--speaker-${idx % 8})`);
    idx += 1;
  }
  return map;
}

export function initials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  if (!parts.length) return "?";
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return `${parts[0][0]}${parts[parts.length - 1][0]}`.toUpperCase();
}
