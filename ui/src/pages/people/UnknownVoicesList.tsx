import { Users, Volume2 } from "lucide-react";
import type { PersonItem, UnknownVoiceGroup } from "../../api/types";
import { Button, EmptyState, InlineError, ListRow, Skeleton } from "../../components/Primitives";
import { formatDuration, plural } from "../../lib/format";

interface UnknownVoiceRowProps {
  group: UnknownVoiceGroup;
  people: PersonItem[];
  onPlay: (meetingId: number, clusterId: number) => void;
  onOpenMeeting: (meetingId: number) => void;
  onAssign: (group: UnknownVoiceGroup, personId: number) => void;
}

interface UnknownVoicesListProps extends Omit<UnknownVoiceRowProps, "group"> {
  groups: UnknownVoiceGroup[];
  loading: boolean;
  error: Error | null;
  onRetry: () => void;
}

function UnknownVoiceRow({ group, people, onPlay, onOpenMeeting, onAssign }: UnknownVoiceRowProps) {
  const first = group.clusters[0];
  return (
    <div className="border-b border-[var(--border)] last:border-b-0">
      <ListRow
        className="border-b-0"
        leading={
          <Button
            size="icon"
            variant="ghost"
            title="Ouvir amostra"
            aria-label={`Ouvir amostra do grupo ${group.group_id}`}
            onClick={() => first && onPlay(first.meeting_id, first.cluster_id)}
          >
            <Volume2 className="h-4 w-4" />
          </Button>
        }
        title={`Grupo de voz #${group.group_id}`}
        subtitle={`${plural(group.clusters.length, "ocorrência", "ocorrências")} · ${formatDuration(group.total_speech_ms)} de fala`}
        trailing={
          <select
            value=""
            onChange={(e) => e.target.value && onAssign(group, Number(e.target.value))}
            className="h-8 max-w-48 rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-app)] px-2 text-xs text-[var(--text)]"
          >
            <option value="">Atribuir grupo para…</option>
            {people.map((p) => (
              <option key={p.id} value={String(p.id)}>{p.name}</option>
            ))}
          </select>
        }
      />
      <div className="flex flex-wrap gap-1.5 px-3 pb-2.5 pl-14">
        {group.clusters.map((c) => (
          <button
            key={c.cluster_id}
            type="button"
            onClick={() => onOpenMeeting(c.meeting_id)}
            className="rounded-[4px] border border-[var(--border)] bg-[var(--bg-app)] px-2 py-0.5 text-xs text-[var(--text-secondary)] hover:border-[var(--accent)] hover:text-[var(--text)] cursor-pointer"
          >
            {c.meeting_title} ({formatDuration(c.speech_ms)})
          </button>
        ))}
      </div>
    </div>
  );
}

// Lista de vozes desconhecidas com carregamento sob demanda, skeleton e erro com retentativa (F6.3, 1J.1, U-207, U-213)
export function UnknownVoicesList({ groups, people, loading, error, onRetry, onPlay, onOpenMeeting, onAssign }: UnknownVoicesListProps) {
  if (error) return <InlineError message={error.message} onRetry={onRetry} />;
  if (loading && groups.length === 0) return <Skeleton lines={4} />;
  if (groups.length === 0) {
    return (
      <EmptyState
        icon={<Users className="h-4 w-4" />}
        title="Nenhuma voz desconhecida pendente"
        description="Todas as vozes detectadas nas reuniões já foram identificadas ou revisadas."
      />
    );
  }
  return (
    <div className="overflow-hidden rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-surface)]">
      {groups.map((grp) => (
        <UnknownVoiceRow key={grp.group_id} group={grp} people={people} onPlay={onPlay} onOpenMeeting={onOpenMeeting} onAssign={onAssign} />
      ))}
    </div>
  );
}
