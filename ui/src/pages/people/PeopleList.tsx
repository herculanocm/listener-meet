import { AlertTriangle, AudioLines, GitMerge, Pencil, Play, Scissors, Search, Trash2, Users } from "lucide-react";
import type { PersonItem } from "../../api/types";
import { Badge, Button, EmptyState, InlineError, ListRow, Skeleton } from "../../components/Primitives";
import { initials, plural, speakerColor } from "../../lib/format";

interface PersonRowProps {
  person: PersonItem;
  alertCount: number;
  hasMeetings: boolean;
  onPlay: (meetingId: number, clusterId: number) => void;
  onEnroll: (p: PersonItem) => void;
  onSplit: (p: PersonItem) => void;
  onEdit: (p: PersonItem) => void;
  onMerge: (p: PersonItem) => void;
  onDelete: (p: PersonItem) => void;
}

interface PeopleListProps extends Omit<PersonRowProps, "person" | "alertCount"> {
  people: PersonItem[];
  healthCounts: Record<string, number>;
  query: string;
  onQueryChange: (q: string) => void;
  loading: boolean;
  error: Error | null;
  onRetry: () => void;
}

function PersonRowActions({ person, hasMeetings, onPlay, onEnroll, onSplit, onEdit, onMerge, onDelete }: PersonRowProps) {
  return (
    <div className="flex items-center gap-1">
      {person.sample_meeting_id && person.sample_cluster_id && (
        <Button size="icon" variant="ghost" title="Ouvir voz" aria-label={`Ouvir voz de ${person.name}`} onClick={() => onPlay(person.sample_meeting_id!, person.sample_cluster_id!)}>
          <Play className="h-4 w-4" />
        </Button>
      )}
      {hasMeetings && (
        <Button size="icon" variant="ghost" title="Cadastrar voz de trecho livre" aria-label={`Cadastrar voz para ${person.name}`} onClick={() => onEnroll(person)}>
          <AudioLines className="h-4 w-4" />
        </Button>
      )}
      {person.samples_count >= 2 && (
        <Button size="icon" variant="ghost" title="Separar perfil de voz" aria-label={`Separar voz de ${person.name}`} onClick={() => onSplit(person)}>
          <Scissors className="h-4 w-4" />
        </Button>
      )}
      <Button size="icon" variant="ghost" title="Editar pessoa" aria-label={`Editar ${person.name}`} onClick={() => onEdit(person)}>
        <Pencil className="h-4 w-4" />
      </Button>
      {!person.is_me && (
        <>
          <Button size="icon" variant="ghost" title="Mesclar com outra pessoa" aria-label={`Mesclar ${person.name}`} onClick={() => onMerge(person)}>
            <GitMerge className="h-4 w-4" />
          </Button>
          <Button size="icon" variant="ghost" title="Apagar pessoa" aria-label={`Apagar ${person.name}`} onClick={() => onDelete(person)}>
            <Trash2 className="h-4 w-4 text-[var(--danger-text)]" />
          </Button>
        </>
      )}
    </div>
  );
}

function PersonRowTitle({ person, alertCount, onSplit }: Pick<PersonRowProps, "person" | "alertCount" | "onSplit">) {
  const nickname = person.nickname?.trim() || "";
  return (
    <span className="flex min-w-0 items-center gap-2">
      <span className="truncate">{person.name}</span>
      {nickname && (
        <span className="max-w-[10rem] shrink-0 truncate text-xs font-normal text-[var(--text-muted)]" title={`Como chamar: ${nickname}`}>
          ({nickname})
        </span>
      )}
      {person.is_me && <Badge tone="accent">Você</Badge>}
      {alertCount > 0 && (
        <button
          type="button"
          data-testid={`voice-health-badge-${person.id}`}
          onClick={() => onSplit(person)}
          className="inline-flex items-center gap-1 rounded-full bg-[var(--warning-bg)] px-2 py-0.5 text-[11px] font-medium text-[var(--warning)] hover:opacity-90 cursor-pointer"
          title="Revisar amostras de voz suspeitas"
        >
          <AlertTriangle className="h-3 w-3" />
          {plural(alertCount, "amostra suspeita", "amostras suspeitas")}
        </button>
      )}
    </span>
  );
}

function PersonRow(props: PersonRowProps) {
  const { person, alertCount, onSplit } = props;
  const roleCompany = [person.role, person.company].filter(Boolean).join(" · ") || "Sem cargo cadastrado";
  const meetingsLabel = plural(person.meetings_count, "reunião", "reuniões");
  const samplesLabel = plural(person.samples_count, "amostra de voz", "amostras de voz");

  return (
    <ListRow
      className="last:border-b-0"
      leading={
        <div
          className="flex h-8 w-8 items-center justify-center rounded-full text-xs font-semibold text-[var(--on-speaker)]"
          style={{ background: speakerColor(person.name) }}
        >
          {initials(person.name)}
        </div>
      }
      title={<PersonRowTitle person={person} alertCount={alertCount} onSplit={onSplit} />}
      subtitle={`${roleCompany} · ${meetingsLabel}`}
      meta={
        <span className="hidden sm:inline-flex items-center gap-2">
          <Badge tone={person.samples_count > 0 ? "success" : "neutral"}>{samplesLabel}</Badge>
        </span>
      }
      trailing={<PersonRowActions {...props} />}
    />
  );
}

// Lista densa de perfis de voz em ListRow com divisórias (F6.3, U-207, U-213, U-214, F6.12 U-223)
export function PeopleList(props: PeopleListProps) {
  const { people, healthCounts, query, onQueryChange, loading, error, onRetry } = props;
  const q = query.trim().toLowerCase();
  const filtered = q
    ? people.filter((p) => `${p.name} ${p.nickname || ""} ${p.role} ${p.company} ${p.email}`.toLowerCase().includes(q))
    : people;

  return (
    <div className="space-y-3">
      <div className="relative max-w-md">
        <Search className="pointer-events-none absolute left-2.5 top-2 h-4 w-4 text-[var(--text-muted)]" />
        <input
          value={query}
          onChange={(e) => onQueryChange(e.target.value)}
          placeholder="Filtrar por nome, apelido, cargo, empresa ou e-mail…"
          className="h-8 w-full rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-surface)] pl-8 pr-3 text-sm text-[var(--text)]"
        />
      </div>

      {error && <InlineError message={error.message} onRetry={onRetry} />}

      {loading && people.length === 0 ? (
        <Skeleton lines={5} />
      ) : filtered.length === 0 ? (
        <EmptyState
          icon={<Users className="h-4 w-4" />}
          title={q ? "Nenhuma pessoa encontrada" : "Nenhuma pessoa cadastrada"}
          description={q ? "Tente outro nome, apelido, cargo ou empresa." : "Cadastre participantes ou confirme vozes após gravar."}
        />
      ) : (
        <div className="overflow-hidden rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-surface)]">
          {filtered.map((p) => (
            <PersonRow key={p.id} {...props} person={p} alertCount={healthCounts[String(p.id)] ?? 0} />
          ))}
        </div>
      )}
    </div>
  );
}
