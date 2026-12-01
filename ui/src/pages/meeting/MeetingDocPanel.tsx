import { CheckSquare, Edit3, Lightbulb, Play, Save, Sparkles, X } from "lucide-react";
import type { ActionItemRow, ActionProposalItem, MeetingDetail, TimelineData } from "../../api/types";
import { ActionProposalsBanner } from "../../components/ActionProposalsBanner";
import { Badge, Button, EmptyState, MarkdownView } from "../../components/Primitives";
import { TimelineView } from "../../components/TimelineView";
import { formatShortDate, formatStamp, formatUsd } from "../../lib/format";

function MinutesControls({
  hasMinutes, hasExecutive, editingMinutes, onStartEdit, onCancelEdit, onSaveMinutes, onRequestGen,
}: {
  hasMinutes: boolean; hasExecutive: boolean; editingMinutes: boolean;
  onStartEdit: () => void; onCancelEdit: () => void; onSaveMinutes: () => void; onRequestGen: (s: "minutes" | "summary") => void;
}) {
  return (
    <div className="flex items-center gap-1.5">
      {hasMinutes ? (
        editingMinutes ? (
          <>
            <Button size="sm" variant="ghost" onClick={onCancelEdit}><X className="h-3.5 w-3.5" /> Cancelar</Button>
            <Button size="sm" variant="primary" onClick={onSaveMinutes}><Save className="h-3.5 w-3.5" /> Salvar ata</Button>
          </>
        ) : (
          <Button size="sm" variant="ghost" onClick={onStartEdit}><Edit3 className="h-3.5 w-3.5" /> Editar</Button>
        )
      ) : (
        <Button size="sm" variant="primary" onClick={() => onRequestGen("minutes")}><Sparkles className="h-3.5 w-3.5" /> Gerar ata e ações</Button>
      )}
      {!hasExecutive && <Button size="sm" variant="ghost" onClick={() => onRequestGen("summary")}>Gerar resumo</Button>}
    </div>
  );
}

function DocTabHeader(props: {
  leftTab: "doc" | "timeline" | "suggestions"; onTabChange: (tab: "doc" | "timeline" | "suggestions") => void;
  detail: MeetingDetail; suggestionsCount: number; editingMinutes: boolean;
  onStartEdit: () => void; onCancelEdit: () => void; onSaveMinutes: () => void; onRequestGen: (s: "minutes" | "summary") => void;
}) {
  const tabs = [
    { id: "doc", label: "Resumo & Ata" },
    { id: "timeline", label: "Linha do tempo" },
    { id: "suggestions", label: `Sugestões (${props.suggestionsCount})` },
  ] as const;
  return (
    <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border)] px-4 py-2">
      <div className="flex flex-wrap gap-1">
        {tabs.map((t) => (
          <button
            key={t.id} type="button" onClick={() => props.onTabChange(t.id)}
            className={`h-8 rounded-[4px] px-2.5 text-xs leading-4 font-medium transition-colors cursor-pointer ${
              props.leftTab === t.id ? "bg-[var(--bg-selected)] text-[var(--accent)]" : "text-[var(--text-secondary)] hover:bg-[var(--bg-hover)]"
            }`}
          >
            {t.label}
          </button>
        ))}
      </div>
      {props.leftTab === "doc" && (
        <MinutesControls
          hasMinutes={Boolean(props.detail.summaries.minutes)} hasExecutive={Boolean(props.detail.summaries.executive)}
          editingMinutes={props.editingMinutes} onStartEdit={props.onStartEdit} onCancelEdit={props.onCancelEdit}
          onSaveMinutes={props.onSaveMinutes} onRequestGen={props.onRequestGen}
        />
      )}
    </div>
  );
}

function ActionItemCard({
  action: a, onSetStatus, onSeek,
}: {
  action: ActionItemRow; onSetStatus: (id: number, status: "aberta" | "feita" | "descartada") => void; onSeek: (tMs: number) => void;
}) {
  const done = a.status === "feita";
  const struck = a.status === "feita" || a.status === "descartada";
  return (
    <div className="flex items-start justify-between gap-3 rounded-[4px] border border-[var(--border)] px-3 py-2">
      <label className="flex flex-1 items-start gap-2.5 cursor-pointer">
        <input type="checkbox" checked={done} onChange={() => onSetStatus(a.id, done ? "aberta" : "feita")} className="mt-1 h-4 w-4 accent-[var(--accent)]" />
        <span className={`text-sm leading-5 ${struck ? "line-through text-[var(--text-muted)]" : "text-[var(--text)]"}`}>
          {a.text}
          <span className="mt-0.5 block text-xs leading-4 text-[var(--text-muted)]">{a.owner || a.owner_text || "Sem dono"} · {formatShortDate(a.due)}</span>
        </span>
      </label>
      <div className="flex shrink-0 items-center gap-1.5">
        <select
          value={a.status} onChange={(e) => onSetStatus(a.id, e.target.value as "aberta" | "feita" | "descartada")} aria-label="Estado da ação"
          className="h-7 rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-app)] px-2 text-xs leading-4 text-[var(--text-secondary)]"
        >
          <option value="aberta">aberta</option><option value="feita">feita</option><option value="descartada">descartada</option>
        </select>
        {a.t_ms != null && (
          <button type="button" onClick={() => onSeek(a.t_ms!)} className="rounded-[4px] bg-[var(--accent-soft)] px-2 py-0.5 font-mono text-xs leading-4 text-[var(--accent)] cursor-pointer tabular-nums">
            [{formatStamp(a.t_ms)}]
          </button>
        )}
      </div>
    </div>
  );
}

function MeetingActionsCard({
  actions, onSetStatus, onSeek,
}: {
  actions: ActionItemRow[]; onSetStatus: (id: number, status: "aberta" | "feita" | "descartada") => void; onSeek: (tMs: number) => void;
}) {
  if (actions.length === 0) return null;
  return (
    <div className="rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-surface)] p-4">
      <div className="mb-3 flex items-center gap-2 text-xs leading-4 font-semibold uppercase tracking-wider text-[var(--text-muted)]">
        <CheckSquare className="h-4 w-4" /> Ações ({actions.length})
      </div>
      <div className="space-y-2">
        {actions.map((a) => <ActionItemCard key={a.id} action={a} onSetStatus={onSetStatus} onSeek={onSeek} />)}
      </div>
    </div>
  );
}

function SummaryProseCard({ title, text, model, onSeek }: { title: string; text: string; model?: string | null; onSeek: (tMs: number) => void }) {
  return (
    <div className="rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-surface)] p-4">
      <div className="mb-2 flex items-center justify-between gap-2">
        <span className="text-xs leading-4 font-semibold uppercase tracking-wider text-[var(--text-muted)]">{title}</span>
        {model && <span className="text-xs leading-4 text-[var(--text-muted)]">{model}</span>}
      </div>
      <div className="max-w-[72ch]"><MarkdownView text={text} onSeek={onSeek} /></div>
    </div>
  );
}

function MeetingMinutesBlock({
  detail, editingMinutes, minutesDraft, onChangeMinutesDraft, onRequestGen, onSeek,
}: {
  detail: MeetingDetail; editingMinutes: boolean; minutesDraft: string;
  onChangeMinutesDraft: (text: string) => void; onRequestGen: (s: "minutes" | "summary") => void; onSeek: (tMs: number) => void;
}) {
  if (!detail.summaries.minutes) {
    return (
      <EmptyState
        icon={<Sparkles className="h-5 w-5" />} title="Ata ainda não gerada"
        description="Atas e ações saem sob demanda para você controlar o custo da IA e esperar a revisão de vozes."
        action={<Button variant="primary" onClick={() => onRequestGen("minutes")}><Sparkles className="h-4 w-4" /> Gerar ata e ações</Button>}
      />
    );
  }
  if (!editingMinutes) {
    return <SummaryProseCard title="Ata da reunião" text={detail.summaries.minutes.text} model={detail.summaries.minutes.model} onSeek={onSeek} />;
  }
  return (
    <div className="rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-surface)] p-5">
      <div className="mb-3 flex items-center justify-between gap-2">
        <span className="text-xs leading-4 font-semibold uppercase tracking-wider text-[var(--text-muted)]">Ata da reunião</span>
      </div>
      <textarea
        value={minutesDraft} onChange={(e) => onChangeMinutesDraft(e.target.value)} rows={14}
        className="w-full max-w-[72ch] rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-app)] p-3 font-mono text-xs leading-5 text-[var(--text)]"
      />
    </div>
  );
}

function MeetingDocBody(props: {
  detail: MeetingDetail; transcriptCount: number; editingMinutes: boolean; minutesDraft: string;
  onChangeMinutesDraft: (text: string) => void; onKickQueue: () => void; onRequestGen: (s: "minutes" | "summary") => void;
  onAcceptProposal: (p: ActionProposalItem) => Promise<void>; onIgnoreProposal: (p: ActionProposalItem) => Promise<void>;
  onSetActionStatus: (id: number, status: "aberta" | "feita" | "descartada") => void; onSeek: (tMs: number) => void;
}) {
  return (
    <>
      {(props.detail.status === "gravada" || props.detail.status === "interrompida") && props.transcriptCount === 0 && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-[8px] border border-[var(--stroke-card)] bg-[var(--info-bg)] px-4 py-3 text-xs leading-4">
          <span className="text-[var(--text)]">Aguardando processamento na fila (diarização, vozes e transcrição).</span>
          <Button size="sm" variant="primary" onClick={props.onKickQueue}><Play className="h-3.5 w-3.5" /> Processar agora</Button>
        </div>
      )}
      {props.detail.summaries.pre_summary && <SummaryProseCard title="Pré-resumo" text={props.detail.summaries.pre_summary.text} onSeek={props.onSeek} />}
      {props.detail.summaries.executive && <SummaryProseCard title="Resumo executivo" text={props.detail.summaries.executive.text} onSeek={props.onSeek} />}
      <MeetingMinutesBlock
        detail={props.detail} editingMinutes={props.editingMinutes} minutesDraft={props.minutesDraft}
        onChangeMinutesDraft={props.onChangeMinutesDraft} onRequestGen={props.onRequestGen} onSeek={props.onSeek}
      />
      <ActionProposalsBanner proposals={props.detail.action_proposals || []} onAccept={props.onAcceptProposal} onIgnore={props.onIgnoreProposal} onSeek={props.onSeek} />
      <MeetingActionsCard actions={props.detail.actions} onSetStatus={props.onSetActionStatus} onSeek={props.onSeek} />
    </>
  );
}

function MeetingSuggestionsList({ suggestions }: { suggestions: Record<string, unknown>[] }) {
  if (suggestions.length === 0) {
    return (
      <EmptyState
        icon={<Lightbulb className="h-5 w-5" />} title="Nenhuma sugestão ao vivo nesta reunião"
        description="As sugestões pedidas durante a gravação ficam registradas aqui com suas avaliações."
      />
    );
  }
  return (
    <div className="space-y-3">
      {suggestions.map((sg) => (
        <div key={String(sg.id)} className="rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-surface)] p-4">
          <div className="flex items-center justify-between text-xs leading-4 text-[var(--text-muted)]">
            <span>Modo: {String(sg.mode)} · até [{formatStamp(Number(sg.t_until_ms || 0))}]</span>
            <span className="tabular-nums">{formatUsd(Number(sg.cost_usd || 0))}</span>
          </div>
          <div className="mt-2 space-y-2">
            {((sg.options as Record<string, unknown>[]) || []).map((opt) => (
              <div key={String(opt.id)} className="max-w-[72ch] rounded-[4px] bg-[var(--bg-app)] p-2.5 text-sm leading-5">
                <Badge tone="accent" className="mb-1">{String(opt.kind)}</Badge>
                <p className="m-0 text-[var(--text)]">{String(opt.text)}</p>
              </div>
            ))}
          </div>
        </div>
      ))}
    </div>
  );
}

// Painel esquerdo da reunião: ata/resumo em max-w-[72ch], linha do tempo e sugestões (F6.3, 1F.5, U-215)
export function MeetingDocPanel(props: {
  leftTab: "doc" | "timeline" | "suggestions"; onTabChange: (tab: "doc" | "timeline" | "suggestions") => void;
  detail: MeetingDetail; transcriptCount: number; timeline: TimelineData | null;
  speakerColors: Map<string, string>; suggestions: Record<string, unknown>[];
  editingMinutes: boolean; minutesDraft: string; onStartEdit: () => void; onCancelEdit: () => void;
  onChangeMinutesDraft: (text: string) => void; onSaveMinutes: () => void;
  onRequestGen: (species: "minutes" | "summary") => void; onKickQueue: () => void;
  onAcceptProposal: (p: ActionProposalItem) => Promise<void>; onIgnoreProposal: (p: ActionProposalItem) => Promise<void>;
  onSetActionStatus: (actionId: number, status: "aberta" | "feita" | "descartada") => void; onSeek: (tMs: number) => void;
}) {
  return (
    <section className="flex h-full min-h-0 flex-col bg-[var(--bg-layer)]">
      <DocTabHeader
        leftTab={props.leftTab} onTabChange={props.onTabChange} detail={props.detail}
        suggestionsCount={props.suggestions.length} editingMinutes={props.editingMinutes}
        onStartEdit={props.onStartEdit} onCancelEdit={props.onCancelEdit}
        onSaveMinutes={props.onSaveMinutes} onRequestGen={props.onRequestGen}
      />
      <div className="min-h-0 flex-1 overflow-y-auto p-4 space-y-4">
        {props.leftTab === "doc" && (
          <MeetingDocBody
            detail={props.detail} transcriptCount={props.transcriptCount} editingMinutes={props.editingMinutes}
            minutesDraft={props.minutesDraft} onChangeMinutesDraft={props.onChangeMinutesDraft}
            onKickQueue={props.onKickQueue} onRequestGen={props.onRequestGen}
            onAcceptProposal={props.onAcceptProposal} onIgnoreProposal={props.onIgnoreProposal}
            onSetActionStatus={props.onSetActionStatus} onSeek={props.onSeek}
          />
        )}
        {props.leftTab === "timeline" && <TimelineView data={props.timeline} speakerColors={props.speakerColors} onSeek={props.onSeek} />}
        {props.leftTab === "suggestions" && <MeetingSuggestionsList suggestions={props.suggestions} />}
      </div>
    </section>
  );
}
