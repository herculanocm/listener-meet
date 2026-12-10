import { Calendar, RefreshCw, Users } from "lucide-react";
import type { CalendarEventItem } from "../../api/types";
import { Badge } from "../../components/Primitives";

function formatTimeRange(startAt: string, endAt: string): string {
  const fmt = (iso: string) => {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return "";
    return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  };
  const s = fmt(startAt);
  const e = fmt(endAt);
  return s && e ? `${s}–${e}` : s || "";
}

function sameEvent(a: CalendarEventItem | null, b: CalendarEventItem): boolean {
  return Boolean(a && a.title === b.title && a.start_at === b.start_at && a.end_at === b.end_at);
}

// Faixa discreta "Agenda de hoje" no Pré-voo (F6.18, U-236)
export function CalendarTodayStrip({
  events,
  activeEvent,
  selectedTitle,
  error,
  loading,
  onSelectEvent,
  onRefresh,
}: {
  events: CalendarEventItem[];
  activeEvent: CalendarEventItem | null;
  selectedTitle: string;
  error: string;
  loading: boolean;
  onSelectEvent: (ev: CalendarEventItem) => void;
  onRefresh: () => void;
}) {
  if (events.length === 0 && !error) return null;

  return (
    <div
      className="space-y-2 rounded-[6px] border border-[var(--border)] bg-[var(--bg-app)] p-2.5"
      data-testid="preflight-calendar-strip"
    >
      <div className="flex items-center justify-between gap-2">
        <span className="flex items-center gap-1.5 text-xs leading-4 font-medium text-[var(--text-secondary)]">
          <Calendar className="h-3.5 w-3.5 text-[var(--accent)]" /> Agenda de hoje
        </span>
        <button
          type="button"
          onClick={onRefresh}
          disabled={loading}
          title="Atualizar agenda"
          aria-label="Atualizar agenda"
          data-testid="preflight-calendar-refresh"
          className="inline-flex h-6 w-6 cursor-pointer items-center justify-center rounded-[4px] text-[var(--text-muted)] hover:bg-[var(--bg-hover)] hover:text-[var(--text)] disabled:opacity-45"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
        </button>
      </div>
      {error && <p className="m-0 text-xs leading-4 text-[var(--warning)]">{error}</p>}
      {events.length > 0 && (
        <div className="flex flex-wrap gap-1.5">
          {events.map((ev, idx) => {
            const isLive = sameEvent(activeEvent, ev);
            const isSelected = selectedTitle.trim() === ev.title.trim();
            const range = formatTimeRange(ev.start_at, ev.end_at);
            return (
              <button
                key={`${idx}-${ev.start_at}-${ev.title}`}
                type="button"
                onClick={() => onSelectEvent(ev)}
                data-testid={`preflight-calendar-event-${idx}`}
                title={ev.participants_text ? `${ev.title} — ${ev.participants_text}` : ev.title}
                className={`inline-flex max-w-full cursor-pointer items-center gap-1.5 rounded-[4px] border px-2 py-1 text-left text-xs leading-4 transition-colors ${
                  isSelected
                    ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--text)]"
                    : "border-[var(--stroke-control)] bg-[var(--bg-surface)] text-[var(--text-secondary)] hover:bg-[var(--bg-hover)]"
                }`}
              >
                {range && <span className="shrink-0 font-mono text-[11px] text-[var(--text-muted)]">{range}</span>}
                <span className="truncate font-medium">{ev.title}</span>
                {isLive && <Badge tone="accent">Agora</Badge>}
                {ev.attendees_count > 0 && (
                  <span className="inline-flex shrink-0 items-center gap-0.5 text-[11px] text-[var(--text-muted)]">
                    <Users className="h-3 w-3" /> {ev.attendees_count}
                  </span>
                )}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}
