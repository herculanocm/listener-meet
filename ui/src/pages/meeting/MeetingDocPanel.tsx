import { useEffect, useId, useState } from "react";
import type React from "react";
import { CheckSquare, Edit3, Monitor, RefreshCw, Save, Sparkles, X } from "lucide-react";
import type { ActionItemRow, ActionProposalItem, MeetingDetail, TimelineData } from "../../api/types";
import { ActionProposalsBanner } from "../../components/ActionProposalsBanner";
import { MinutesTemplateSelect, minutesTemplateLabel } from "../../components/MinutesTemplateSelect";
import { Badge, Button, EmptyState, MarkdownView } from "../../components/Primitives";
import { TimelineView } from "../../components/TimelineView";
import { formatShortDate, formatStamp } from "../../lib/format";
import { useGenerationPreview } from "./GenerationPreview";
import { SeriesChanges } from "./SeriesChanges";
import { MeetingScreenPanel } from "./MeetingScreenPanel";
import { ProcessingAndVoiceBanner, RequestStatesStack } from "./RequestStateBanner";
import type { RequestGenOptions } from "./useMeetingActions";

export type MeetingLeftTab = "doc" | "screen" | "timeline";
export type RequestGenFn = (species: "minutes" | "summary", opts?: RequestGenOptions) => void;

interface VisualMinutesProps {
  hasScreen: boolean;
  includeScreen: boolean;
  canVisual: boolean;
  maxImages: number;
  visualReason: string;
  onChangeIncludeScreen: (v: boolean) => void;
}

function MinutesVisualToggle({
  checked, disabled, maxImages, reason, onChange,
}: {
  checked: boolean; disabled: boolean; maxImages: number; reason: string; onChange: (v: boolean) => void;
}) {
  const hintId = useId();
  const label = maxImages > 0 ? `Incluir telas (até ${maxImages})` : "Incluir telas gravadas";
  return (
    <label
      title={reason}
      className={`inline-flex h-7 items-center gap-1.5 rounded-[4px] border border-[var(--border)] px-2 text-xs leading-4 whitespace-nowrap ${
        disabled ? "cursor-not-allowed opacity-60 text-[var(--text-muted)]" : "cursor-pointer text-[var(--text-secondary)] hover:bg-[var(--bg-hover)]"
      }`}
    >
      <input
        type="checkbox"
        data-testid="minutes-include-screen"
        checked={checked && !disabled}
        disabled={disabled}
        aria-describedby={disabled ? hintId : undefined}
        onChange={(e) => onChange(e.target.checked)}
        className="h-3.5 w-3.5 accent-[var(--accent)]"
      />
      <span>{label}</span>
      {disabled && <span id={hintId} className="sr-only">{reason}</span>}
    </label>
  );
}

function MinutesControls({
  hasMinutes, hasExecutive, editingMinutes, selectedTemplate, onChangeTemplate, visual,
  onStartEdit, onCancelEdit, onSaveMinutes, onRequestGen,
}: {
  hasMinutes: boolean; hasExecutive: boolean; editingMinutes: boolean;
  selectedTemplate: string; onChangeTemplate: (v: string) => void; visual: VisualMinutesProps;
  onStartEdit: () => void; onCancelEdit: () => void; onSaveMinutes: () => void; onRequestGen: RequestGenFn;
}) {
  const genOpts = visual.hasScreen
    ? { template: selectedTemplate, include_screen: visual.canVisual ? visual.includeScreen : false }
    : { template: selectedTemplate };
  return (
    <div className="flex flex-wrap items-center gap-1.5">
      {!editingMinutes && (
        <MinutesTemplateSelect
          value={selectedTemplate}
          onChange={onChangeTemplate}
          testId="meeting-minutes-template"
          className="h-7 rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-app)] px-2 text-xs text-[var(--text)]"
        />
      )}
      {!editingMinutes && visual.hasScreen && (
        <MinutesVisualToggle
          checked={visual.includeScreen} disabled={!visual.canVisual}
          maxImages={visual.maxImages} reason={visual.visualReason} onChange={visual.onChangeIncludeScreen}
        />
      )}
      {!editingMinutes && (
        <Button size="sm" variant="ghost" onClick={() => onRequestGen("minutes", { ...genOpts, previewOnly: true })}>
          Prévia do envio
        </Button>
      )}
      {hasMinutes ? (
        editingMinutes ? (
          <>
            <Button size="sm" variant="ghost" onClick={onCancelEdit}><X className="h-3.5 w-3.5" /> Cancelar</Button>
            <Button size="sm" variant="primary" onClick={onSaveMinutes}><Save className="h-3.5 w-3.5" /> Salvar ata</Button>
          </>
        ) : (
          <>
            <Button size="sm" variant="ghost" data-testid="minutes-regenerate-btn" onClick={() => onRequestGen("minutes", genOpts)}>
              <RefreshCw className="h-3.5 w-3.5" /> Gerar de novo
            </Button>
            <Button size="sm" variant="ghost" onClick={onStartEdit}><Edit3 className="h-3.5 w-3.5" /> Editar</Button>
          </>
        )
      ) : (
        <Button size="sm" variant="primary" data-testid="minutes-generate-btn" onClick={() => onRequestGen("minutes", genOpts)}>
          <Sparkles className="h-3.5 w-3.5" /> Gerar ata e ações
        </Button>
      )}
      {!hasExecutive && <Button size="sm" variant="ghost" data-testid="summary-generate-btn" onClick={() => onRequestGen("summary", genOpts)}>Gerar resumo</Button>}
    </div>
  );
}

function DocTabHeader(props: {
  leftTab: MeetingLeftTab; onTabChange: (tab: MeetingLeftTab) => void;
  detail: MeetingDetail; editingMinutes: boolean; selectedTemplate: string; onChangeTemplate: (v: string) => void;
  visual: VisualMinutesProps;
  onStartEdit: () => void; onCancelEdit: () => void; onSaveMinutes: () => void; onRequestGen: RequestGenFn;
}) {
  const tabs: { id: MeetingLeftTab; label: string; testId?: string; icon?: React.ReactNode }[] = [
    { id: "doc", label: "Resumo & Ata" },
    ...(props.detail.has_screen
      ? [{ id: "screen" as const, label: "Tela", testId: "meeting-tab-screen", icon: <Monitor className="h-3.5 w-3.5" /> }]
      : []),
    { id: "timeline", label: "Linha do tempo" },
  ];
  return (
    <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border)] px-4 py-2">
      <div className="flex flex-wrap gap-1">
        {tabs.map((t) => (
          <button
            key={t.id} type="button" data-testid={t.testId} onClick={() => props.onTabChange(t.id)}
            className={`inline-flex h-8 items-center gap-1.5 rounded-[4px] px-2.5 text-xs leading-4 font-medium transition-colors cursor-pointer ${
              props.leftTab === t.id ? "bg-[var(--bg-selected)] text-[var(--accent)]" : "text-[var(--text-secondary)] hover:bg-[var(--bg-hover)]"
            }`}
          >
            {t.icon}
            {t.label}
          </button>
        ))}
      </div>
      {props.leftTab === "doc" && (
        <MinutesControls
          hasMinutes={Boolean(props.detail.summaries.minutes)} hasExecutive={Boolean(props.detail.summaries.executive)}
          editingMinutes={props.editingMinutes} selectedTemplate={props.selectedTemplate} onChangeTemplate={props.onChangeTemplate}
          visual={props.visual}
          onStartEdit={props.onStartEdit} onCancelEdit={props.onCancelEdit}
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
  const ownerLabel = a.owner_display_name || a.owner || a.owner_text || "Sem dono";
  return (
    <div className="flex items-start justify-between gap-3 rounded-[4px] border border-[var(--border)] px-3 py-2">
      <label className="flex flex-1 items-start gap-2.5 cursor-pointer">
        <input type="checkbox" checked={done} onChange={() => onSetStatus(a.id, done ? "aberta" : "feita")} className="mt-1 h-4 w-4 accent-[var(--accent)]" />
        <span className={`text-sm leading-5 ${struck ? "line-through text-[var(--text-muted)]" : "text-[var(--text)]"}`}>
          {a.text}
          <span className="mt-0.5 block text-xs leading-4 text-[var(--text-muted)]">
            <span title={a.owner && a.owner !== ownerLabel ? a.owner : undefined}>{ownerLabel}</span> · {formatShortDate(a.due)}
          </span>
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

function SummaryProseCard({
  title, text, model, badge, onSeek,
}: {
  title: string; text: string; model?: string | null; badge?: string | null; onSeek: (tMs: number) => void;
}) {
  return (
    <div className="rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-surface)] p-4">
      <div className="mb-2 flex items-center justify-between gap-2">
        <span className="flex items-center gap-2 text-xs leading-4 font-semibold uppercase tracking-wider text-[var(--text-muted)]">
          <span>{title}</span>
          {badge && <Badge tone="neutral">{badge}</Badge>}
        </span>
        {model && <span className="text-xs leading-4 text-[var(--text-muted)]">{model}</span>}
      </div>
      <div className="max-w-[72ch]"><MarkdownView text={text} onSeek={onSeek} /></div>
    </div>
  );
}

function MeetingMinutesBlock({
  detail, editingMinutes, minutesDraft, minutesGenOpts, onChangeMinutesDraft, onRequestGen, onSeek,
}: {
  detail: MeetingDetail; editingMinutes: boolean; minutesDraft: string;
  minutesGenOpts: { template: string; include_screen?: boolean };
  onChangeMinutesDraft: (text: string) => void; onRequestGen: RequestGenFn; onSeek: (tMs: number) => void;
}) {
  if (!detail.summaries.minutes) {
    const canWaitNames = detail.pending_voices > 0 && detail.status !== "revisada";
    return (
      <EmptyState
        icon={<Sparkles className="h-5 w-5" />} title="Ata ainda não gerada"
        description="Atas e ações saem sob demanda para você controlar o custo da IA e decidir se quer esperar os nomes das vozes."
        action={
          canWaitNames ? (
            <div className="flex flex-wrap items-center justify-center gap-2">
              <Button variant="primary" data-testid="minutes-generate-wait-btn" onClick={() => onRequestGen("minutes", { ...minutesGenOpts, mode: "names" })}>
                <Sparkles className="h-4 w-4" /> Gerar após nomear vozes
              </Button>
              <Button variant="secondary" data-testid="minutes-generate-now-btn" onClick={() => onRequestGen("minutes", { ...minutesGenOpts, mode: "now" })}>
                Gerar agora mesmo assim
              </Button>
            </div>
          ) : (
            <Button variant="primary" data-testid="minutes-generate-now-btn" onClick={() => onRequestGen("minutes", { ...minutesGenOpts, mode: "now" })}>
              <Sparkles className="h-4 w-4" /> Gerar ata e ações
            </Button>
          )
        }
      />
    );
  }
  if (!editingMinutes) {
    const tpl = detail.summaries.minutes.template;
    const badge = tpl && tpl !== "padrao" ? `Modelo: ${minutesTemplateLabel(tpl)}` : null;
    return <SummaryProseCard title="Ata da reunião" text={detail.summaries.minutes.text} model={detail.summaries.minutes.model} badge={badge} onSeek={onSeek} />;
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
  minutesGenOpts: { template: string; include_screen?: boolean };
  onChangeMinutesDraft: (text: string) => void; onKickQueue: () => void; onOpenReview?: () => void; onRequestGen: RequestGenFn;
  onAcceptProposal: (p: ActionProposalItem) => Promise<void>; onIgnoreProposal: (p: ActionProposalItem) => Promise<void>;
  onSetActionStatus: (id: number, status: "aberta" | "feita" | "descartada") => void; onSeek: (tMs: number) => void;
}) {
  return (
    <>
      <ProcessingAndVoiceBanner
        detail={props.detail} transcriptCount={props.transcriptCount}
        onKickQueue={props.onKickQueue} onOpenReview={props.onOpenReview}
      />
      <RequestStatesStack detail={props.detail} minutesOpts={props.minutesGenOpts} onRequestGen={props.onRequestGen} />
      {props.detail.summaries.pre_summary && <SummaryProseCard title="Pré-resumo" text={props.detail.summaries.pre_summary.text} onSeek={props.onSeek} />}
      {props.detail.summaries.executive && <SummaryProseCard title="Resumo executivo" text={props.detail.summaries.executive.text} onSeek={props.onSeek} />}
      {!props.editingMinutes && props.detail.series_id && props.detail.summaries.minutes && (
        <SeriesChanges key={`${props.detail.id}-${props.detail.series_id}-${props.detail.summaries.minutes.version}`} mid={props.detail.id} />
      )}
      <MeetingMinutesBlock
        detail={props.detail} editingMinutes={props.editingMinutes} minutesDraft={props.minutesDraft}
        minutesGenOpts={props.minutesGenOpts}
        onChangeMinutesDraft={props.onChangeMinutesDraft} onRequestGen={props.onRequestGen} onSeek={props.onSeek}
      />
      <ActionProposalsBanner proposals={props.detail.action_proposals || []} onAccept={props.onAcceptProposal} onIgnore={props.onIgnoreProposal} onSeek={props.onSeek} />
      <MeetingActionsCard actions={props.detail.actions} onSetStatus={props.onSetActionStatus} onSeek={props.onSeek} />
    </>
  );
}

function useMinutesVisualState(meetingId: number, detail: MeetingDetail) {
  const [selectedTemplate, setSelectedTemplate] = useState(detail.minutes_template || "padrao");
  const maxImages = detail.minutes_max_images ?? 8;
  const canVisual = Boolean(detail.strong_image_capable) && maxImages > 0;
  const defaultOn = Boolean(detail.minutes_visual_default ?? true) && canVisual;
  const [includeScreen, setIncludeScreen] = useState(defaultOn);
  useEffect(() => { setSelectedTemplate(detail.minutes_template || "padrao"); }, [meetingId, detail.minutes_template]);
  useEffect(() => { setIncludeScreen(defaultOn); }, [meetingId, defaultOn]);

  const visualReason = !detail.strong_image_capable
    ? "O modelo forte ativo não suporta entrada de imagem"
    : maxImages <= 0
      ? "Limite de quadros está em 0 nas Configurações"
      : `Incluir até ${maxImages} quadros-chave da tela gravada na geração da ata`;
  const visual: VisualMinutesProps = {
    hasScreen: detail.has_screen, includeScreen, canVisual, maxImages, visualReason,
    onChangeIncludeScreen: setIncludeScreen,
  };
  const minutesGenOpts = detail.has_screen
    ? { template: selectedTemplate, include_screen: canVisual ? includeScreen : false }
    : { template: selectedTemplate };
  return { selectedTemplate, setSelectedTemplate, visual, minutesGenOpts };
}

// Painel esquerdo da reunião: ata/resumo em max-w-[72ch], tela gravada e linha do tempo (F6.3, 1F.5, U-215, F6.8, F6.9, F6.10)
export function MeetingDocPanel(props: {
  meetingId: number; playbackRate: number;
  leftTab: MeetingLeftTab; onTabChange: (tab: MeetingLeftTab) => void;
  detail: MeetingDetail; transcriptCount: number; timeline: TimelineData | null;
  speakerColors: Map<string, string>;
  reviewPanel: React.ReactNode;
  editingMinutes: boolean; minutesDraft: string; onStartEdit: () => void; onCancelEdit: () => void;
  onChangeMinutesDraft: (text: string) => void; onSaveMinutes: () => void;
  onRequestGen: RequestGenFn; onKickQueue: () => void; onOpenReview?: () => void;
  onAcceptProposal: (p: ActionProposalItem) => Promise<void>; onIgnoreProposal: (p: ActionProposalItem) => Promise<void>;
  onSetActionStatus: (actionId: number, status: "aberta" | "feita" | "descartada") => void; onSeek: (tMs: number) => void;
  onFlash?: (msg: string) => void;
}) {
  const { selectedTemplate, setSelectedTemplate, visual, minutesGenOpts } = useMinutesVisualState(props.meetingId, props.detail);
  const { generate, dialog } = useGenerationPreview(props.meetingId, minutesGenOpts.include_screen === true, props.onRequestGen);

  return (
    <section className="flex h-full min-h-0 flex-col bg-[var(--bg-layer)]">
      {dialog}
      <DocTabHeader
        leftTab={props.leftTab} onTabChange={props.onTabChange} detail={props.detail}
        editingMinutes={props.editingMinutes} selectedTemplate={selectedTemplate} onChangeTemplate={setSelectedTemplate}
        visual={visual}
        onStartEdit={props.onStartEdit} onCancelEdit={props.onCancelEdit}
        onSaveMinutes={props.onSaveMinutes} onRequestGen={generate}
      />
      {props.leftTab === "screen" ? (
        <div className="flex min-h-0 flex-1 flex-col">
          <MeetingScreenPanel meetingId={props.meetingId} playbackRate={props.playbackRate} onSeek={props.onSeek} onFlash={props.onFlash} />
        </div>
      ) : (
        <div className="min-h-0 flex-1 overflow-y-auto p-4 space-y-4">
          {props.leftTab === "doc" && props.reviewPanel}
          {props.leftTab === "doc" && (
            <MeetingDocBody
              detail={props.detail} transcriptCount={props.transcriptCount} editingMinutes={props.editingMinutes}
              minutesDraft={props.minutesDraft} minutesGenOpts={minutesGenOpts} onChangeMinutesDraft={props.onChangeMinutesDraft}
              onKickQueue={props.onKickQueue} onOpenReview={props.onOpenReview} onRequestGen={generate}
              onAcceptProposal={props.onAcceptProposal} onIgnoreProposal={props.onIgnoreProposal}
              onSetActionStatus={props.onSetActionStatus} onSeek={props.onSeek}
            />
          )}
          {props.leftTab === "timeline" && <TimelineView data={props.timeline} speakerColors={props.speakerColors} onSeek={props.onSeek} />}
        </div>
      )}
    </section>
  );
}
