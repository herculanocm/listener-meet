import { useState } from "react";
import { ChevronDown, ChevronRight, Sparkles } from "lucide-react";
import type { PreMeetingBriefing } from "../api/types";
import { plural } from "../lib/format";
import { ConfirmedChanges } from "./ConfirmedChanges";
import { ProjectMemoryCard } from "./ProjectMemoryCard";
import { Badge, Button } from "./Primitives";

function BriefingHeaderBadges({ briefing }: { briefing: PreMeetingBriefing }) {
  const { overdue_actions: overdue, open_actions: open, open_points: points, decisions } = briefing;
  return (
    <span className="flex flex-wrap items-center gap-1">
      {overdue.length > 0 && <Badge tone="danger">{plural(overdue.length, "atrasada", "atrasadas")}</Badge>}
      {open.length > 0 && <Badge tone="info">{plural(open.length, "aberta", "abertas")}</Badge>}
      {overdue.length === 0 && open.length === 0 && points.length > 0 && (
        <Badge tone="neutral">{plural(points.length, "pendência", "pendências")}</Badge>
      )}
      {overdue.length === 0 && open.length === 0 && points.length === 0 && decisions.length > 0 && (
        <Badge tone="neutral">{plural(decisions.length, "decisão", "decisões")}</Badge>
      )}
    </span>
  );
}

function BriefingActionsList({ actions }: { actions: PreMeetingBriefing["overdue_actions"] }) {
  if (actions.length === 0) return null;
  return (
    <div className="space-y-1">
      {actions.map((a) => (
        <div key={a.action_id} className="flex items-start gap-1.5 text-[var(--text-secondary)]">
          {a.overdue && <Badge tone="danger">Atrasada</Badge>}
          <span className="min-w-0">
            <strong className="font-medium text-[var(--text)]">{a.text}</strong>
            {(a.owner || a.due) && (
              <span className="text-[var(--text-muted)]"> ({[a.owner, a.due].filter(Boolean).join(" · ")})</span>
            )}
          </span>
        </div>
      ))}
    </div>
  );
}

function BriefingDetails({ briefing, onSuggestGoal }: { briefing: PreMeetingBriefing; onSuggestGoal: (goal: string) => void }) {
  const actions = [...briefing.overdue_actions, ...briefing.open_actions].slice(0, 3);
  const extras = [
    ...briefing.open_points.map((p) => ({ kind: "Pendência", text: p.text })),
    ...briefing.decisions.map((d) => ({ kind: "Decisão", text: d.text })),
  ].slice(0, 2);

  return (
    <div className="space-y-2.5 border-t border-[var(--border)] px-3 py-2.5 text-xs leading-4">
      <ConfirmedChanges changes={briefing.confirmed_changes} />
      <BriefingActionsList actions={actions} />
      {briefing.edited_minutes?.map((item, index) => (
        <details key={index}>
          <summary className="cursor-pointer">Ata editada · {item.meeting_title}</summary>
          <p className="mt-2 max-h-56 overflow-auto whitespace-pre-wrap break-words">{item.text}</p>
        </details>
      ))}
      {extras.length > 0 && (
        <div className="space-y-1 text-[var(--text-secondary)]">
          {extras.map((item, idx) => (
            <div key={idx}>
              <span className="font-medium text-[var(--text)]">{item.kind}: </span>
              <span>{item.text}</span>
            </div>
          ))}
        </div>
      )}
      {briefing.recent_meetings.length > 0 && (
        <div className="text-xs leading-4 text-[var(--text-muted)]">
          Últimas: {briefing.recent_meetings.join(" · ")}
        </div>
      )}
      {briefing.suggested_goal.trim() && (
        <div className="pt-0.5">
          <Button size="sm" variant="secondary" onClick={() => onSuggestGoal(briefing.suggested_goal.trim())}>
            <Sparkles className="h-3.5 w-3.5" /> Sugerir objetivo
          </Button>
        </div>
      )}
    </div>
  );
}

// F6.3 (1I.3): tipografia Caption 12 px e pluralização via Intl.PluralRules (U-214)
function BriefingCard({
  briefing,
  onSuggestGoal,
}: {
  briefing: PreMeetingBriefing | null;
  onSuggestGoal: (goal: string) => void;
}) {
  const [open, setOpen] = useState(false);
  if (!briefing) return null;

  return (
    <div className="rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-layer-alt)]">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center justify-between gap-2 rounded-[8px] px-3 py-2 text-left text-xs leading-4 font-medium text-[var(--text)] hover:bg-[var(--bg-hover)] cursor-pointer"
      >
        <span className="flex items-center gap-1.5">
          {open ? <ChevronDown className="h-3.5 w-3.5 text-[var(--text-muted)]" /> : <ChevronRight className="h-3.5 w-3.5 text-[var(--text-muted)]" />}
          <span>Briefing pré-reunião</span>
        </span>
        <BriefingHeaderBadges briefing={briefing} />
      </button>
      {open && <BriefingDetails briefing={briefing} onSuggestGoal={onSuggestGoal} />}
    </div>
  );
}


export function PreMeetingBriefingCard({ briefing, seriesId, onSuggestGoal }: {
  briefing: PreMeetingBriefing | null;
  seriesId: number | null;
  onSuggestGoal: (goal: string) => void;
}) {
  return (
    <>
      {seriesId != null && <ProjectMemoryCard key={seriesId} seriesId={seriesId} />}
      <BriefingCard briefing={briefing} onSuggestGoal={onSuggestGoal} />
    </>
  );
}
