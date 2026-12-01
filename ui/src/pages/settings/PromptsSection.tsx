import { useState } from "react";
import { api } from "../../api/client";
import type { LearningState, PromptItem } from "../../api/types";
import { CorrectedTermsCard, LearningMemoCard } from "../../components/LearningPromptsPanel";
import { Badge, Button, Card, InlineError } from "../../components/Primitives";
import { plural } from "../../lib/format";

function PromptListSidebar({ prompts, selectedPrompt, onSelect }: {
  prompts: PromptItem[]; selectedPrompt: string; onSelect: (p: PromptItem) => void;
}) {
  return (
    <div className="space-y-1 lg:col-span-4">
      <div className="px-3 pb-1 text-xs leading-4 text-[var(--text-muted)]">{plural(prompts.length, "instrução", "instruções")}</div>
      {prompts.map((p) => (
        <button
          key={p.task}
          type="button"
          onClick={() => onSelect(p)}
          className={`flex w-full items-center justify-between rounded-[4px] px-3 py-2 text-left text-xs leading-4 cursor-pointer ${
            selectedPrompt === p.task ? "bg-[var(--bg-selected)] font-semibold text-[var(--accent)]" : "text-[var(--text-secondary)] hover:bg-[var(--bg-hover)]"
          }`}
        >
          <span className="truncate">{p.label}</span>
          {p.customized && <Badge tone="accent">Editado</Badge>}
        </button>
      ))}
    </div>
  );
}

function PromptLearningPanels({ task, learning, onSyncLearning, onFlash }: {
  task: string; learning?: LearningState; onSyncLearning: (next: LearningState) => void; onFlash: (msg: string) => void;
}) {
  if (!learning) return null;
  if (task === "minutes" || task === "minutes_memo") {
    return (
      <>
        <LearningMemoCard kind="minutes" state={learning.minutes} onSaved={onSyncLearning} onFlash={onFlash} />
        <CorrectedTermsCard
          terms={learning.corrected_terms}
          onPromoted={(next, term) => { onSyncLearning(next); onFlash(`“${term}” adicionado ao glossário`); }}
          onFlash={onFlash}
        />
      </>
    );
  }
  if (task === "suggest" || task === "suggest_memo") {
    return <LearningMemoCard kind="suggest" state={learning.suggest} onSaved={onSyncLearning} onFlash={onFlash} />;
  }
  return null;
}

function PromptEditorCard({ active, promptDraft, busy, error, onDraftChange, onReset, onSave }: {
  active: PromptItem; promptDraft: string; busy: boolean; error: string;
  onDraftChange: (text: string) => void; onReset: () => void; onSave: () => void;
}) {
  return (
    <Card
      title={active.label}
      subtitle={`Versão: ${active.version} · Variável aceita: {idioma}`}
      action={
        <div className="flex flex-wrap gap-2">
          <Button size="sm" variant="ghost" disabled={busy} onClick={onReset}>Restaurar padrão</Button>
          <Button size="sm" variant="primary" disabled={busy} onClick={onSave}>Salvar prompt</Button>
        </div>
      }
    >
      <div className="space-y-3">
        {error && <InlineError message={error} />}
        <textarea value={promptDraft} onChange={(e) => onDraftChange(e.target.value)} rows={12} className="w-full rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-app)] p-3 font-mono text-xs leading-5" />
      </div>
    </Card>
  );
}

interface PromptsSectionProps {
  prompts: PromptItem[];
  learning?: LearningState;
  selectedPrompt: string;
  promptDraft: string;
  onSelectPrompt: (task: string, text: string) => void;
  onDraftChange: (text: string) => void;
  onReload: () => Promise<void>;
  onSyncLearning: (next: LearningState) => void;
  onFlash: (msg: string) => void;
}

// Editor de prompts e aprendizado sem engolir erros (F6.3, 1K.1, 1K.2)
export function PromptsSection(p: PromptsSectionProps) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const active = p.prompts.find((item) => item.task === p.selectedPrompt);

  const runAction = async (fn: () => Promise<void>, okMsg: string, fallbackErr: string) => {
    setBusy(true);
    setError("");
    try { await fn(); await p.onReload(); p.onFlash(okMsg); }
    catch (e) { setError(e instanceof Error ? e.message : fallbackErr); }
    finally { setBusy(false); }
  };

  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
      <PromptListSidebar prompts={p.prompts} selectedPrompt={p.selectedPrompt} onSelect={(item) => p.onSelectPrompt(item.task, item.text)} />
      {active && (
        <div className="space-y-3 lg:col-span-8">
          <PromptEditorCard
            active={active}
            promptDraft={p.promptDraft}
            busy={busy}
            error={error}
            onDraftChange={p.onDraftChange}
            onReset={() => void runAction(async () => { await api.post(`/api/prompts/${active.task}/reset`); p.onDraftChange(active.default_text); }, "Prompt restaurado ao padrão", "Erro ao restaurar prompt")}
            onSave={() => void runAction(() => api.put(`/api/prompts/${active.task}`, { text: p.promptDraft }), "Instruções salvas", "Erro ao salvar prompt")}
          />
          <PromptLearningPanels task={active.task} learning={p.learning} onSyncLearning={p.onSyncLearning} onFlash={p.onFlash} />
        </div>
      )}
    </div>
  );
}
