import { useState } from "react";
import { Plus } from "lucide-react";
import { api } from "../api/client";
import type { SeriesItem } from "../api/types";
import { Button } from "./Primitives";

// Seletor reutilizável de Série / Projeto (F6.11, U-225)
export function SeriesSelect({
  value,
  onChange,
  series,
  emptyLabel = "Todas as séries",
  testId,
  ariaLabel = "Série ou projeto",
  className = "h-8 rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-surface)] px-2.5 text-xs text-[var(--text)]",
}: {
  value: string;
  onChange: (next: string) => void;
  series: SeriesItem[];
  emptyLabel?: string;
  testId?: string;
  ariaLabel?: string;
  className?: string;
}) {
  return (
    <select
      value={value}
      onChange={(e) => onChange(e.target.value)}
      data-testid={testId}
      aria-label={ariaLabel}
      className={className}
    >
      <option value="">{emptyLabel}</option>
      {series.map((s) => (
        <option key={s.id} value={String(s.id)}>{s.name}</option>
      ))}
    </select>
  );
}

function NewSeriesInlineForm({
  onCreated,
  onCancel,
}: {
  onCreated: (created: SeriesItem) => void;
  onCancel: () => void;
}) {
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  const create = async () => {
    const clean = name.trim();
    if (!clean || busy) return;
    setBusy(true); setErr("");
    try {
      const res = await api.post<{ series: SeriesItem }>("/api/series", { name: clean });
      setName("");
      onCreated(res.series);
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Erro ao criar série");
    } finally { setBusy(false); }
  };

  return (
    <div className="space-y-1 pt-0.5">
      <div className="flex items-center gap-1.5">
        <input
          value={name} onChange={(e) => setName(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); void create(); } if (e.key === "Escape") onCancel(); }}
          data-testid="preflight-new-series-input" aria-label="Nome da nova série"
          placeholder="Ex.: Weekly Produto"
          className="h-8 min-w-0 flex-1 rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-app)] px-2.5 text-xs text-[var(--text)]"
        />
        <Button size="sm" variant="primary" data-testid="preflight-new-series-save" disabled={busy || !name.trim()} onClick={() => void create()}>
          Criar
        </Button>
      </div>
      {err && <p className="m-0 text-xs text-[var(--danger-text)]">{err}</p>}
    </div>
  );
}

// Campo do Pré-voo com seletor de série e criação rápida inline (F6.11, U-225)
export function PreflightSeriesField({
  series,
  seriesId,
  onSelect,
  onCreated,
  inputClass,
}: {
  series: SeriesItem[];
  seriesId: number | null;
  onSelect: (id: number | null, createdItem?: SeriesItem) => void;
  onCreated: () => void;
  inputClass: string;
}) {
  const [creating, setCreating] = useState(false);

  return (
    <div className="space-y-1.5">
      <div className="flex items-center justify-between gap-2">
        <label htmlFor="preflight-series-select" className="text-xs leading-4 font-medium text-[var(--text-secondary)]">
          Série / Projeto
        </label>
        <button
          type="button" data-testid="preflight-new-series-btn"
          onClick={() => setCreating((v) => !v)}
          className="inline-flex items-center gap-1 text-xs font-medium text-[var(--accent)] hover:underline cursor-pointer"
        >
          <Plus className="h-3.5 w-3.5" /> {creating ? "Cancelar" : "Nova série…"}
        </button>
      </div>
      <select
        id="preflight-series-select"
        data-testid="preflight-series-select"
        value={seriesId != null ? String(seriesId) : ""}
        onChange={(e) => onSelect(e.target.value ? Number(e.target.value) : null)}
        className={inputClass}
      >
        <option value="">Sem série (reunião avulsa)</option>
        {series.map((s) => <option key={s.id} value={String(s.id)}>{s.name}</option>)}
      </select>
      {creating && (
        <NewSeriesInlineForm
          onCancel={() => setCreating(false)}
          onCreated={(item) => { setCreating(false); onCreated(); onSelect(item.id, item); }}
        />
      )}
    </div>
  );
}
