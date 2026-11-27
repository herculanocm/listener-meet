import { useEffect, useState } from "react";
import { CheckSquare, ExternalLink } from "lucide-react";
import { api } from "../api/client";
import type { ActionItemRow, PersonItem } from "../api/types";
import { Badge, Button, EmptyState } from "../components/Primitives";
import { formatShortDate, formatStamp } from "../lib/format";

export function ActionsPage({
  people,
  onOpenMeeting,
  onChanged,
}: {
  people: PersonItem[];
  onOpenMeeting: (meetingId: number, seekMs?: number | null) => void;
  onChanged: () => void;
}) {
  const [actions, setActions] = useState<ActionItemRow[]>([]);
  const [personId, setPersonId] = useState("");
  const [loading, setLoading] = useState(true);

  const load = async () => {
    setLoading(true);
    try {
      const qs = personId ? `?person_id=${personId}` : "";
      const res = await api.get<{ actions: ActionItemRow[] }>(`/api/actions${qs}`);
      setActions(res.actions);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
  }, [personId]);

  const markDone = async (id: number) => {
    await api.patch(`/api/actions/${id}`, { status: "feita" });
    await load();
    onChanged();
  };

  const overdue = actions.filter((a) => a.overdue);
  const upcoming = actions.filter((a) => !a.overdue);

  const renderGroup = (title: string, items: ActionItemRow[], tone: "danger" | "neutral") =>
    items.length > 0 && (
      <div className="space-y-2">
        <div className="flex items-center gap-2">
          <h2 className="text-xs font-semibold uppercase tracking-wider text-[var(--text-muted)]">{title}</h2>
          <Badge tone={tone}>{items.length}</Badge>
        </div>
        <div className="space-y-1.5">
          {items.map((a) => (
            <div
              key={a.id}
              className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-[var(--border)] bg-[var(--bg-surface)] px-4 py-3 shadow-[var(--shadow-sm)]"
            >
              <label className="flex min-w-0 flex-1 items-start gap-3 cursor-pointer">
                <input
                  type="checkbox"
                  checked={false}
                  onChange={() => markDone(a.id)}
                  className="mt-1 h-4 w-4 accent-[var(--accent)]"
                />
                <div className="min-w-0">
                  <div className="text-sm font-medium text-[var(--text)]">{a.text}</div>
                  <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-[var(--text-muted)]">
                    <span>{a.owner || a.owner_text || "Sem dono"}</span>
                    <span>·</span>
                    <span>{a.meeting_title}</span>
                    {a.t_ms != null && <span className="font-mono tabular-nums">[{formatStamp(a.t_ms)}]</span>}
                  </div>
                </div>
              </label>

              <div className="flex items-center gap-2">
                <Badge tone={a.overdue ? "danger" : "neutral"}>{formatShortDate(a.due)}</Badge>
                <Button size="sm" variant="ghost" onClick={() => onOpenMeeting(a.meeting_id, a.t_ms)}>
                  <ExternalLink className="h-3.5 w-3.5" /> Abrir
                </Button>
              </div>
            </div>
          ))}
        </div>
      </div>
    );

  return (
    <div className="mx-auto max-w-5xl space-y-5 p-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-[var(--text)]">Ações abertas</h1>
          <p className="text-xs text-[var(--text-muted)]">
            Todas as ações pendentes extraídas das atas vigentes, com atalho direto para a evidência em áudio.
          </p>
        </div>
        <select
          value={personId}
          onChange={(e) => setPersonId(e.target.value)}
          className="h-9 rounded-xl border border-[var(--border-strong)] bg-[var(--bg-surface)] px-3 text-xs"
        >
          <option value="">Todos os responsáveis</option>
          {people.map((p) => (
            <option key={p.id} value={String(p.id)}>
              {p.name} {p.is_me ? "(você)" : ""}
            </option>
          ))}
        </select>
      </div>

      {loading ? (
        <p className="text-xs text-[var(--text-muted)]">Carregando ações…</p>
      ) : actions.length === 0 ? (
        <EmptyState
          icon={<CheckSquare className="h-5 w-5" />}
          title="Nenhuma ação aberta"
          description="As ações criadas nas atas das reuniões aparecem aqui para acompanhamento."
        />
      ) : (
        <div className="space-y-6">
          {renderGroup("Atrasadas", overdue, "danger")}
          {renderGroup("Em aberto", upcoming, "neutral")}
        </div>
      )}
    </div>
  );
}
