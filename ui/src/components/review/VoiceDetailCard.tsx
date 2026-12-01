import { Check, Edit3, GitMerge, Play, Search, Sparkles, UserPlus, VolumeX } from "lucide-react";
import type { PersonItem, ReviewVoiceItem } from "../../api/types";
import { Button } from "../Primitives";
import { ReviewSubPanels } from "./ReviewSubPanels";
import type { EditPersonForm, ReviewSubPanel } from "./types";

interface VoiceActionButtonsProps {
  current: ReviewVoiceItem;
  subPanel: ReviewSubPanel;
  mergeCandidatesCount: number;
  busy: boolean;
  onTogglePanel: (panel: Exclude<ReviewSubPanel, null>) => void;
  onConfirm: (payload: Record<string, unknown>) => void;
  onIgnore: (clusterId: number) => void;
}

function VoiceActionButtons(p: VoiceActionButtonsProps) {
  const { current, subPanel, mergeCandidatesCount, busy, onTogglePanel, onConfirm, onIgnore } = p;
  return (
    <div className="flex flex-wrap gap-2">
      {current.person_id && (
        <Button size="sm" variant="primary" disabled={busy} title="Atalho: Enter"
          onClick={() => onConfirm({ cluster_id: current.cluster_id, person_id: current.person_id })}>
          <Check className="h-4 w-4" /> É {current.person_name}
        </Button>
      )}
      {current.llm_name && (
        <Button size="sm" variant={current.person_id ? "secondary" : "primary"} disabled={busy} title="Atalho: L"
          onClick={() => onConfirm({ cluster_id: current.cluster_id, mode: "llm" })}>
          <Sparkles className="h-4 w-4" /> Aceitar “{current.llm_name}” <kbd className="ml-1 text-xs opacity-75">L</kbd>
        </Button>
      )}
      <Button size="sm" onClick={() => onTogglePanel("picker")} title="Atalho: O" aria-pressed={subPanel === "picker"}>
        <Search className="h-4 w-4" /> Outra pessoa… <kbd className="ml-1 text-xs opacity-75">O</kbd>
      </Button>
      <Button size="sm" onClick={() => onTogglePanel("new")} title="Atalho: N" aria-pressed={subPanel === "new"}>
        <UserPlus className="h-4 w-4" /> Nova pessoa <kbd className="ml-1 text-xs opacity-75">N</kbd>
      </Button>
      {mergeCandidatesCount > 0 && (
        <Button size="sm" onClick={() => onTogglePanel("merge")} title="Atalho: M" aria-pressed={subPanel === "merge"}>
          <GitMerge className="h-4 w-4" /> Mesclar <kbd className="ml-1 text-xs opacity-75">M</kbd>
        </Button>
      )}
      {current.person_id != null && (
        <Button size="sm" variant="ghost" onClick={() => onTogglePanel("edit")} title="Atalho: E" aria-pressed={subPanel === "edit"}>
          <Edit3 className="h-4 w-4" /> Editar <kbd className="ml-1 text-xs opacity-75">E</kbd>
        </Button>
      )}
      <Button size="sm" variant="ghost" disabled={busy} onClick={() => onIgnore(current.cluster_id)} title="Atalho: I">
        <VolumeX className="h-4 w-4" /> Ignorar <kbd className="ml-1 text-xs opacity-75">I</kbd>
      </Button>
    </div>
  );
}

interface VoiceDetailCardProps {
  current: ReviewVoiceItem;
  people: PersonItem[];
  mergeCandidates: ReviewVoiceItem[];
  subPanel: ReviewSubPanel;
  pickerQuery: string;
  onPickerQueryChange: (v: string) => void;
  newName: string;
  onNewNameChange: (v: string) => void;
  newRole: string;
  onNewRoleChange: (v: string) => void;
  mergeTargetId: string;
  onMergeTargetChange: (v: string) => void;
  editForm: EditPersonForm;
  onEditFormChange: (updater: (prev: EditPersonForm) => EditPersonForm) => void;
  busy: boolean;
  onPlaySample: (clusterId: number) => void;
  onTogglePanel: (panel: Exclude<ReviewSubPanel, null>) => void;
  onConfirm: (payload: Record<string, unknown>) => void;
  onIgnore: (clusterId: number) => void;
  onMerge: (intoClusterId: number) => void;
  onSaveEdit: () => void;
}

// Cartão da voz selecionada para confirmação/edição (F6.3, 1G)
export function VoiceDetailCard(p: VoiceDetailCardProps) {
  return (
    <div className="space-y-3 rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-surface)] p-4 lg:col-span-7">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <div className="text-sm font-semibold text-[var(--text)]">{p.current.display_name}</div>
          <div className="text-xs text-[var(--text-muted)]">
            {p.current.person_name ? `Pela voz: ${p.current.person_name}` : "Sem candidato automático pela voz"}
            {p.current.similarity != null && ` (${Math.round(p.current.similarity * 100)}%)`}
          </div>
        </div>
        <Button size="sm" onClick={() => p.onPlaySample(p.current.cluster_id)} title="Atalho: Espaço">
          <Play className="h-4 w-4" /> Ouvir 5 s <kbd className="ml-1 rounded-[4px] bg-[var(--bg-app)] px-1 text-xs">Espaço</kbd>
        </Button>
      </div>
      {p.current.llm_text && (
        <div className="flex items-start gap-2 rounded-[8px] bg-[var(--info-bg)] px-3 py-2 text-xs text-[var(--info)]">
          <Sparkles className="mt-0.5 h-4 w-4 shrink-0" />
          <span>{p.current.llm_text}</span>
        </div>
      )}
      <VoiceActionButtons current={p.current} subPanel={p.subPanel} mergeCandidatesCount={p.mergeCandidates.length}
        busy={p.busy} onTogglePanel={p.onTogglePanel} onConfirm={p.onConfirm} onIgnore={p.onIgnore} />
      <ReviewSubPanels
        subPanel={p.subPanel} current={p.current} people={p.people} mergeCandidates={p.mergeCandidates}
        pickerQuery={p.pickerQuery} onPickerQueryChange={p.onPickerQueryChange} newName={p.newName} onNewNameChange={p.onNewNameChange}
        newRole={p.newRole} onNewRoleChange={p.onNewRoleChange} mergeTargetId={p.mergeTargetId} onMergeTargetChange={p.onMergeTargetChange}
        editForm={p.editForm} onEditFormChange={p.onEditFormChange} busy={p.busy} onConfirm={p.onConfirm} onMerge={p.onMerge} onSaveEdit={p.onSaveEdit} />
    </div>
  );
}
