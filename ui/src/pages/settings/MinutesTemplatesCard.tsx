import { useEffect, useState } from "react";
import { api } from "../../api/client";
import type { MinutesTemplateItem } from "../../api/types";
import { Badge, Button, Card, InlineError, Skeleton } from "../../components/Primitives";
import { useResource } from "../../lib/useResource";

function TemplateHeader({
  items, selectedId, busy, onSelect,
}: {
  items: MinutesTemplateItem[]; selectedId: string; busy: boolean; onSelect: (id: string) => void;
}) {
  return (
    <div className="flex flex-wrap gap-1.5">
      {items.map((t) => (
        <button
          key={t.id} type="button" data-testid={`tpl-tab-${t.id}`} disabled={busy} aria-pressed={selectedId === t.id} onClick={() => onSelect(t.id)}
          className={`inline-flex items-center gap-1.5 rounded-[4px] border px-2.5 py-1 text-xs cursor-pointer ${
            selectedId === t.id
              ? "border-[var(--accent)] bg-[var(--bg-selected)] font-medium text-[var(--accent)]"
              : "border-[var(--stroke-control)] bg-[var(--bg-app)] text-[var(--text-secondary)] hover:bg-[var(--bg-hover)]"
          }`}
        >
          <span>{t.label}</span>
          {t.is_custom && <Badge tone="accent">Editado</Badge>}
        </button>
      ))}
    </div>
  );
}

function TemplateActions({
  active, busy, onReset, onSave,
}: {
  active: MinutesTemplateItem; busy: boolean; onReset: () => void; onSave: () => void;
}) {
  return (
    <div className="flex flex-wrap gap-2">
      <Button size="sm" variant="ghost" data-testid="tpl-reset-btn" disabled={busy || !active.is_custom} onClick={onReset}>
        Restaurar padrão
      </Button>
      <Button size="sm" variant="primary" data-testid="tpl-save-btn" disabled={busy} onClick={onSave}>
        Salvar modelo
      </Button>
    </div>
  );
}

function TemplateEditorBody({
  items, active, busy, draft, onSelect, onDraft,
}: {
  items: MinutesTemplateItem[]; active: MinutesTemplateItem; busy: boolean; draft: string;
  onSelect: (id: string) => void; onDraft: (v: string) => void;
}) {
  const placeholder = active.id === "padrao"
    ? "Deixe vazio para usar o formato padrão equilibrado."
    : "Deixe vazio para restaurar as instruções padrão deste modelo.";
  return (
    <>
      <TemplateHeader items={items} selectedId={active.id} busy={busy} onSelect={onSelect} />
      <p className="m-0 text-xs text-[var(--text-muted)]">{active.description}</p>
      <textarea
        data-testid="tpl-guidance-input" aria-label={`Instruções do modelo ${active.label}`} maxLength={1500}
        value={draft} onChange={(e) => onDraft(e.target.value)} rows={4} placeholder={placeholder}
        className="w-full rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-app)] p-2.5 font-mono text-xs leading-5 text-[var(--text)]"
      />
    </>
  );
}

// Editor de modelos de ata por tipo de reunião em Configurações -> Prompts (F6.10, U-224, CP8)
export function MinutesTemplatesCard({ onFlash }: { onFlash: (msg: string) => void }) {
  const res = useResource<{ templates: MinutesTemplateItem[] }>("settings:minutes_templates", (signal) =>
    api.get<{ templates: MinutesTemplateItem[] }>("/api/minutes-templates", { signal }),
  );
  const items = res.data?.templates ?? [];
  const [selectedId, setSelectedId] = useState("one_on_one");
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const active = items.find((t) => t.id === selectedId) ?? items[0] ?? null;

  useEffect(() => { if (active) setDraft(active.guidance); }, [active?.id, active?.guidance]);

  const runAction = async (fn: () => Promise<{ template: MinutesTemplateItem }>, okMsg: string, fallback: string) => {
    setBusy(true); setErr("");
    try { const out = await fn(); setDraft(out.template.guidance); res.reload(); onFlash(okMsg); }
    catch (e) { setErr(e instanceof Error ? e.message : fallback); }
    finally { setBusy(false); }
  };

  const action = active ? (
    <TemplateActions
      active={active} busy={busy}
      onReset={() => void runAction(() => api.post<{ template: MinutesTemplateItem }>(`/api/minutes-templates/${active.id}/reset`, {}), "Modelo restaurado ao padrão", "Erro ao restaurar modelo")}
      onSave={() => void runAction(() => api.put<{ template: MinutesTemplateItem }>(`/api/minutes-templates/${active.id}`, { guidance: draft }), "Modelo de ata salvo", "Erro ao salvar modelo")}
    />
  ) : null;

  return (
    <Card title="Modelos de ata por tipo de reunião" subtitle="Foco adicional aplicado junto do estilo aprendido (máximo de 1.500 caracteres)" action={action}>
      <div className="space-y-3" data-testid="minutes-templates-card">
        {res.error && <InlineError message={res.error.message} onRetry={res.reload} />}
        {err && <InlineError message={err} />}
        {res.loading && items.length === 0 ? <Skeleton lines={3} /> : active ? (
          <TemplateEditorBody items={items} active={active} busy={busy} draft={draft} onSelect={setSelectedId} onDraft={setDraft} />
        ) : null}
      </div>
    </Card>
  );
}
