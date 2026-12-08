import { UserPlus } from "lucide-react";
import type { PersonItem, ReviewVoiceItem } from "../../api/types";
import { Button } from "../Primitives";
import type { EditPersonForm, NewPersonForm, ReviewSubPanel } from "./types";

const INPUT_CLS = "h-8 min-w-0 rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-surface)] px-2.5 text-xs text-[var(--text)]";

interface PickerProps {
  current: ReviewVoiceItem;
  people: PersonItem[];
  pickerQuery: string;
  onPickerQueryChange: (v: string) => void;
  onConfirm: (payload: Record<string, unknown>) => void;
}

function PickerSubPanel({ current, people, pickerQuery, onPickerQueryChange, onConfirm }: PickerProps) {
  const q = pickerQuery.trim().toLowerCase();
  const filtered = q ? people.filter((p) => `${p.name} ${p.nickname || ""} ${p.role} ${p.company}`.toLowerCase().includes(q)) : people;
  const ranked = !q ? (current.voice_ranking ?? []) : [];

  return (
    <div className="space-y-2 rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-app)] p-2.5">
      <input autoFocus value={pickerQuery} onChange={(e) => onPickerQueryChange(e.target.value)}
        placeholder="Filtrar por nome, apelido, cargo ou empresa…" className={`w-full ${INPUT_CLS}`} />
      {ranked.length > 0 && (
        <div className="space-y-1 border-b border-[var(--border)] pb-2">
          <div className="px-1 text-[11px] font-medium text-[var(--text-muted)]">Mais parecidas pela voz</div>
          <div className="flex flex-wrap gap-1.5">
            {ranked.map((r) => (
              <button key={r.person_id} type="button" onClick={() => onConfirm({ cluster_id: current.cluster_id, person_id: r.person_id })}
                className="rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-surface)] px-2 py-1 text-xs text-[var(--text)] hover:bg-[var(--bg-hover)] cursor-pointer">
                {r.person_name} <span className="text-[var(--text-muted)]">({Math.round(r.similarity * 100)}%)</span>
              </button>
            ))}
          </div>
        </div>
      )}
      <div className="max-h-32 overflow-y-auto divide-y divide-[var(--border)]">
        {filtered.map((p) => {
          const nick = p.nickname?.trim();
          return (
            <button key={p.id} type="button" onClick={() => onConfirm({ cluster_id: current.cluster_id, person_id: p.id })}
              className="flex w-full items-center justify-between gap-2 px-2.5 py-1.5 text-left text-xs hover:bg-[var(--bg-hover)] cursor-pointer">
              <span className="min-w-0 truncate font-medium text-[var(--text)]">
                {p.name}
                {nick && <span className="ml-1 font-normal text-[var(--text-muted)]">({nick})</span>}
              </span>
              <span className="shrink-0 text-[var(--text-muted)]">{[p.role, p.company].filter(Boolean).join(" · ")}</span>
            </button>
          );
        })}
        {filtered.length === 0 && (
          <button type="button" onClick={() => onConfirm({ cluster_id: current.cluster_id, mode: "new", name: pickerQuery })}
            className="flex w-full items-center gap-2 rounded-[4px] px-2.5 py-1.5 text-xs font-medium text-[var(--accent)] hover:bg-[var(--accent-soft)] cursor-pointer">
            <UserPlus className="h-4 w-4" /> Criar nova pessoa “{pickerQuery}”
          </button>
        )}
      </div>
    </div>
  );
}

function NewPersonSubPanel({
  clusterId,
  newForm,
  busy,
  onNewFormChange,
  onConfirm,
}: {
  clusterId: number;
  newForm: NewPersonForm;
  busy: boolean;
  onNewFormChange: (form: NewPersonForm) => void;
  onConfirm: (payload: Record<string, unknown>) => void;
}) {
  return (
    <div className="rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-app)] p-2.5">
      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
        <input autoFocus value={newForm.name} onChange={(e) => onNewFormChange({ ...newForm, name: e.target.value })}
          placeholder="Nome completo" className={`w-full ${INPUT_CLS}`} />
        <input value={newForm.nickname} onChange={(e) => onNewFormChange({ ...newForm, nickname: e.target.value })}
          placeholder="Como chamar / Apelido (opcional)" aria-label="Como chamar ou apelido" className={`w-full ${INPUT_CLS}`} />
        <input value={newForm.role} onChange={(e) => onNewFormChange({ ...newForm, role: e.target.value })}
          placeholder="Cargo (opcional)" className={`w-full ${INPUT_CLS}`} />
        <div className="flex items-center justify-end">
          <Button size="sm" variant="primary" disabled={!newForm.name.trim() || busy}
            onClick={() => onConfirm({
              cluster_id: clusterId, mode: "new", name: newForm.name, nickname: newForm.nickname.trim(), role: newForm.role,
            })}>
            Confirmar
          </Button>
        </div>
      </div>
    </div>
  );
}

function EditPersonSubPanel({
  editForm,
  busy,
  onEditFormChange,
  onSaveEdit,
}: {
  editForm: EditPersonForm;
  busy: boolean;
  onEditFormChange: (updater: (prev: EditPersonForm) => EditPersonForm) => void;
  onSaveEdit: () => void;
}) {
  return (
    <div className="space-y-2 rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-app)] p-2.5">
      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
        <input autoFocus value={editForm.name} onChange={(e) => onEditFormChange((f) => ({ ...f, name: e.target.value }))}
          placeholder="Nome completo" className={`w-full ${INPUT_CLS}`} />
        <input value={editForm.nickname} onChange={(e) => onEditFormChange((f) => ({ ...f, nickname: e.target.value }))}
          placeholder="Como chamar / Apelido (opcional)" aria-label="Como chamar ou apelido" className={`w-full ${INPUT_CLS}`} />
        <input value={editForm.role} onChange={(e) => onEditFormChange((f) => ({ ...f, role: e.target.value }))}
          placeholder="Cargo" className={`w-full ${INPUT_CLS}`} />
        <input value={editForm.company} onChange={(e) => onEditFormChange((f) => ({ ...f, company: e.target.value }))}
          placeholder="Empresa" className={`w-full ${INPUT_CLS}`} />
      </div>
      <div className="flex justify-end">
        <Button size="sm" variant="primary" disabled={!editForm.name.trim() || busy} onClick={onSaveEdit}>Salvar pessoa</Button>
      </div>
    </div>
  );
}

interface ReviewSubPanelsProps {
  subPanel: ReviewSubPanel;
  current: ReviewVoiceItem;
  people: PersonItem[];
  mergeCandidates: ReviewVoiceItem[];
  pickerQuery: string;
  onPickerQueryChange: (v: string) => void;
  newForm: NewPersonForm;
  onNewFormChange: (form: NewPersonForm) => void;
  mergeTargetId: string;
  onMergeTargetChange: (v: string) => void;
  editForm: EditPersonForm;
  onEditFormChange: (updater: (prev: EditPersonForm) => EditPersonForm) => void;
  busy: boolean;
  onConfirm: (payload: Record<string, unknown>) => void;
  onMerge: (intoClusterId: number) => void;
  onSaveEdit: () => void;
}

// Subpainéis de ação da revisão inline (F6.3, 1G, F5.25, F6.14)
export function ReviewSubPanels(p: ReviewSubPanelsProps) {
  if (p.subPanel === "picker") {
    return <PickerSubPanel current={p.current} people={p.people} pickerQuery={p.pickerQuery} onPickerQueryChange={p.onPickerQueryChange} onConfirm={p.onConfirm} />;
  }
  if (p.subPanel === "new") {
    return <NewPersonSubPanel clusterId={p.current.cluster_id} newForm={p.newForm} busy={p.busy} onNewFormChange={p.onNewFormChange} onConfirm={p.onConfirm} />;
  }
  if (p.subPanel === "merge") {
    return (
      <div className="flex flex-wrap items-center gap-2 rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-app)] p-2.5">
        <span className="text-xs text-[var(--text-secondary)]">Mesclar esta voz com:</span>
        <select value={p.mergeTargetId} onChange={(e) => p.onMergeTargetChange(e.target.value)} className={`flex-1 ${INPUT_CLS}`}>
          {p.mergeCandidates.map((c) => <option key={c.cluster_id} value={String(c.cluster_id)}>{c.display_name} ({c.minutes_text})</option>)}
        </select>
        <Button size="sm" variant="primary" disabled={!p.mergeTargetId || p.busy} onClick={() => p.onMerge(Number(p.mergeTargetId))}>Confirmar mescla</Button>
      </div>
    );
  }
  if (p.subPanel === "edit" && p.current.person_id != null) {
    return <EditPersonSubPanel editForm={p.editForm} busy={p.busy} onEditFormChange={p.onEditFormChange} onSaveEdit={p.onSaveEdit} />;
  }
  return null;
}
