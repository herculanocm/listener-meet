import { UserPlus } from "lucide-react";
import type { PersonItem, ReviewVoiceItem } from "../../api/types";
import { Button } from "../Primitives";
import type { EditPersonForm, ReviewSubPanel } from "./types";

const INPUT_CLS = "h-8 rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-surface)] px-2.5 text-xs text-[var(--text)]";

interface PickerProps {
  current: ReviewVoiceItem;
  people: PersonItem[];
  pickerQuery: string;
  onPickerQueryChange: (v: string) => void;
  onConfirm: (payload: Record<string, unknown>) => void;
}

function PickerSubPanel({ current, people, pickerQuery, onPickerQueryChange, onConfirm }: PickerProps) {
  const q = pickerQuery.trim().toLowerCase();
  const filtered = q ? people.filter((p) => `${p.name} ${p.role} ${p.company}`.toLowerCase().includes(q)) : people;
  const ranked = !q ? (current.voice_ranking ?? []) : [];

  return (
    <div className="space-y-2 rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-app)] p-2.5">
      <input autoFocus value={pickerQuery} onChange={(e) => onPickerQueryChange(e.target.value)}
        placeholder="Filtrar por nome, cargo ou empresa…" className={`w-full ${INPUT_CLS}`} />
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
        {filtered.map((p) => (
          <button key={p.id} type="button" onClick={() => onConfirm({ cluster_id: current.cluster_id, person_id: p.id })}
            className="flex w-full items-center justify-between px-2.5 py-1.5 text-left text-xs hover:bg-[var(--bg-hover)] cursor-pointer">
            <span className="font-medium text-[var(--text)]">{p.name}</span>
            <span className="text-[var(--text-muted)]">{[p.role, p.company].filter(Boolean).join(" · ")}</span>
          </button>
        ))}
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

interface ReviewSubPanelsProps {
  subPanel: ReviewSubPanel;
  current: ReviewVoiceItem;
  people: PersonItem[];
  mergeCandidates: ReviewVoiceItem[];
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
  onConfirm: (payload: Record<string, unknown>) => void;
  onMerge: (intoClusterId: number) => void;
  onSaveEdit: () => void;
}

// Subpainéis de ação da revisão inline (F6.3, 1G, F5.25)
export function ReviewSubPanels(p: ReviewSubPanelsProps) {
  if (p.subPanel === "picker") {
    return <PickerSubPanel current={p.current} people={p.people} pickerQuery={p.pickerQuery} onPickerQueryChange={p.onPickerQueryChange} onConfirm={p.onConfirm} />;
  }
  if (p.subPanel === "new") {
    return (
      <div className="flex flex-wrap items-center gap-2 rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-app)] p-2.5">
        <input autoFocus value={p.newName} onChange={(e) => p.onNewNameChange(e.target.value)} placeholder="Nome completo" className={`flex-1 ${INPUT_CLS}`} />
        <input value={p.newRole} onChange={(e) => p.onNewRoleChange(e.target.value)} placeholder="Cargo (opcional)" className={`w-40 ${INPUT_CLS}`} />
        <Button size="sm" variant="primary" disabled={!p.newName.trim() || p.busy}
          onClick={() => p.onConfirm({ cluster_id: p.current.cluster_id, mode: "new", name: p.newName, role: p.newRole })}>
          Confirmar
        </Button>
      </div>
    );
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
    return (
      <div className="flex flex-wrap items-center gap-2 rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-app)] p-2.5">
        <input autoFocus value={p.editForm.name} onChange={(e) => p.onEditFormChange((f) => ({ ...f, name: e.target.value }))} placeholder="Nome completo" className={`flex-1 ${INPUT_CLS}`} />
        <input value={p.editForm.role} onChange={(e) => p.onEditFormChange((f) => ({ ...f, role: e.target.value }))} placeholder="Cargo" className={`w-36 ${INPUT_CLS}`} />
        <input value={p.editForm.company} onChange={(e) => p.onEditFormChange((f) => ({ ...f, company: e.target.value }))} placeholder="Empresa" className={`w-36 ${INPUT_CLS}`} />
        <Button size="sm" variant="primary" disabled={!p.editForm.name.trim() || p.busy} onClick={p.onSaveEdit}>Salvar pessoa</Button>
      </div>
    );
  }
  return null;
}
