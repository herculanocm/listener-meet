import { useState } from "react";
import { ChevronDown, ChevronRight, Sparkles } from "lucide-react";
import type { PreMeetingBriefing } from "../api/types";
import { Badge, Button } from "./Primitives";

function plural(n: number, one: string, many: string): string {
  return `${n} ${n === 1 ? one : many}`;
}

export function PreMeetingBriefingCard({
  briefing,
  onSuggestGoal,
}: {
  briefing: PreMeetingBriefing | null;
  onSuggestGoal: (goal: string) => void;
}) {
  const [open, setOpen] = useState(false);

  if (!briefing) return null;

  const actions = [...briefing.overdue_actions, ...briefing.open_actions].slice(0, 3);
  const extras = [
    ...briefing.open_points.map((p) => ({ kind: "Pendência", text: p.text, meeting: p.meeting_title })),
    ...briefing.decisions.map((d) => ({ kind: "Decisão", text: d.text, meeting: d.meeting_title })),
  ].slice(0, 2);

  return (
    <div className="rounded-xl border border-[var(--border-strong)] bg-[var(--bg-app)]/70">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center justify-between gap-2 px-3 py-2 text-left text-xs font-medium text-[var(--text)] hover:bg-[var(--bg-hover)] cursor-pointer rounded-xl"
      >
        <span className="flex items-center gap-1.5">
          {open ? <ChevronDown className="h-3.5 w-3.5 text-[var(--text-muted)]" /> : <ChevronRight className="h-3.5 w-3.5 text-[var(--text-muted)]" />}
          <span>Briefing pré-reunião</span>
        </span>
        <span className="flex flex-wrap items-center gap-1">
          {briefing.overdue_actions.length > 0 && (
            <Badge tone="danger">{plural(briefing.overdue_actions.length, "atrasada", "atrasadas")}</Badge>
          )}
          {briefing.open_actions.length > 0 && (
            <Badge tone="info">{plural(briefing.open_actions.length, "aberta", "abertas")}</Badge>
          )}
          {briefing.overdue_actions.length === 0 && briefing.open_actions.length === 0 && briefing.open_points.length > 0 && (
            <Badge tone="neutral">{plural(briefing.open_points.length, "pendência", "pendências")}</Badge>
          )}
          {briefing.overdue_actions.length === 0 &&
            briefing.open_actions.length === 0 &&
            briefing.open_points.length === 0 &&
            briefing.decisions.length > 0 && (
              <Badge tone="neutral">{plural(briefing.decisions.length, "decisão", "decisões")}</Badge>
            )}
        </span>
      </button>

      {open && (
        <div className="space-y-2.5 border-t border-[var(--border)] px-3 py-2.5 text-xs">
          {actions.length > 0 && (
            <div className="space-y-1">
              {actions.map((a) => (
                <div key={a.action_id} className="flex items-start gap-1.5 text-[var(--text-secondary)]">
                  {a.overdue && <Badge tone="danger">Atrasada</Badge>}
                  <span>
                    <strong className="font-medium text-[var(--text)]">{a.text}</strong>
                    {(a.owner || a.due) && (
                      <span className="text-[var(--text-muted)]">
                        {" "}
                        ({[a.owner, a.due].filter(Boolean).join(" · ")})
                      </span>
                    )}
                  </span>
                </div>
              ))}
            </div>
          )}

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
            <div className="text-[11px] text-[var(--text-muted)]">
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
      )}
    </div>
  );
}
