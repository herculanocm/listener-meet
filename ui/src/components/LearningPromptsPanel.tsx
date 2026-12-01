import { useEffect, useState } from "react";
import { Plus, Save, Trash2 } from "lucide-react";
import { api, NO_TIMEOUT } from "../api/client";
import type { CorrectedTermItem, LearningMemoState, LearningState } from "../api/types";
import { formatDate, plural } from "../lib/format";
import { Badge, Button, Card, InlineError, Switch } from "./Primitives";

interface MemoEditorProps {
  kind: "minutes" | "suggest";
  memo: string;
  learn: boolean;
  maxChars: number;
  saving: boolean;
  dirty: boolean;
  onMemoChange: (next: string) => void;
  onSave: () => void;
}

function buildMemoSubtitle(kind: "minutes" | "suggest", state: LearningMemoState): string {
  if (state.updated_at) {
    const unit = kind === "minutes" ? plural(state.count, "edição", "edições") : plural(state.count, "avaliação", "avaliações");
    return `Refeito em ${formatDate(state.updated_at)} com ${unit}.`;
  }
  if (kind === "minutes") {
    const minEdits = state.min_edits ?? 3;
    return `Ainda nenhum: entra com ${plural(minEdits, "edição", "edições")} em atas, ações descartadas ou títulos (${state.pending_edits ?? 0}/${minEdits} pendentes).`;
  }
  return `Ainda nenhum: entra com ${plural(state.min_ratings ?? 10, "avaliação", "avaliações")} das sugestões ao vivo.`;
}

function MemoEditorBody({ kind, memo, learn, maxChars, saving, dirty, onMemoChange, onSave }: MemoEditorProps) {
  const trimmedLen = memo.trim().length;
  const tooLong = trimmedLen > maxChars;
  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between text-xs leading-4 text-[var(--text-muted)]">
        <span>{kind === "minutes" ? "Aprender estilo da ata com suas edições" : "Aprender com as avaliações das sugestões"}</span>
        <Badge tone={learn ? "success" : "neutral"}>{learn ? "Ligado" : "Desligado"}</Badge>
      </div>
      <textarea
        value={memo}
        onChange={(e) => onMemoChange(e.target.value)}
        rows={5}
        placeholder="Nenhum memorando salvo ainda…"
        className="w-full rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-app)] p-3 text-xs leading-5"
      />
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Button size="sm" variant="ghost" disabled={!memo} onClick={() => onMemoChange("")}>
            <Trash2 className="h-3.5 w-3.5" /> Limpar
          </Button>
          <span className={`text-xs leading-4 ${tooLong ? "font-medium text-[var(--danger-text)]" : "text-[var(--text-muted)]"}`}>
            {plural(trimmedLen, "caractere", "caracteres")} de {maxChars}
          </span>
        </div>
        <Button size="sm" variant="primary" disabled={saving || tooLong || !dirty} onClick={onSave}>
          <Save className="h-3.5 w-3.5" /> {saving ? "Salvando…" : "Salvar memorando"}
        </Button>
      </div>
    </div>
  );
}

// Painel de aprendizado de estilo e vocabulário (F6.3, 1K.1, U-214 sem jargão e com plurais corretos)
export function LearningMemoCard({ kind, state, onSaved, onFlash }: {
  kind: "minutes" | "suggest";
  state: LearningMemoState;
  onSaved: (next: LearningState) => void;
  onFlash: (msg: string) => void;
}) {
  const [memo, setMemo] = useState(state.memo);
  const [learn, setLearn] = useState(state.learn);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => { setMemo(state.memo); setLearn(state.learn); }, [state.memo, state.learn]);

  const dirty = memo.trim() !== state.memo.trim() || learn !== state.learn;
  const save = async () => {
    if (memo.trim().length > state.max_chars) return;
    setSaving(true);
    setError("");
    try {
      const next = await api.put<LearningState>(`/api/learning/memo/${kind}`, { memo: memo.trim(), learn });
      onSaved(next);
      onFlash("Memorando atualizado");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Não foi possível salvar o memorando");
    } finally {
      setSaving(false);
    }
  };

  return (
    <Card
      title={kind === "minutes" ? "O que o assistente aprendeu na ata" : "O que o assistente aprendeu"}
      subtitle={buildMemoSubtitle(kind, state)}
      action={<Switch checked={learn} onChange={setLearn} label={kind === "minutes" ? "Aprender estilo da ata com suas edições" : "Aprender com avaliações"} />}
    >
      <div className="space-y-3">
        {error && <InlineError message={error} onRetry={() => void save()} />}
        <MemoEditorBody kind={kind} memo={memo} learn={learn} maxChars={state.max_chars} saving={saving} dirty={dirty} onMemoChange={setMemo} onSave={() => void save()} />
      </div>
    </Card>
  );
}

function TermRow({ item, busy, onPromote }: { item: CorrectedTermItem; busy: boolean; onPromote: (term: string) => void }) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-2 rounded-[8px] border border-[var(--border)] bg-[var(--bg-app)] px-3 py-2">
      <div className="text-xs leading-4">
        <strong className="font-semibold text-[var(--text)]">{item.term}</strong>
        <span className="ml-2 text-[var(--text-muted)]">
          (antes: {item.replaced}, {plural(item.count, "vez", "vezes")})
        </span>
      </div>
      <Button size="sm" variant="secondary" disabled={busy} onClick={() => onPromote(item.term)}>
        <Plus className="h-3.5 w-3.5" /> Adicionar ao glossário
      </Button>
    </div>
  );
}

export function CorrectedTermsCard({ terms, onPromoted, onFlash }: {
  terms: CorrectedTermItem[];
  onPromoted: (next: LearningState, term: string) => void;
  onFlash: (msg: string) => void;
}) {
  const [busyTerm, setBusyTerm] = useState("");
  const [error, setError] = useState("");

  const promote = async (term: string) => {
    setBusyTerm(term);
    setError("");
    try {
      const next = await api.post<LearningState & { promoted: boolean }>("/api/learning/glossary/promote", { term }, NO_TIMEOUT);
      onPromoted(next, term);
      onFlash(`“${term}” adicionado ao glossário`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Não foi possível adicionar ao glossário");
    } finally {
      setBusyTerm("");
    }
  };

  return (
    <Card
      title="Termos corrigidos sugeridos"
      subtitle="Extraídos das suas edições em atas e títulos. Só entram no glossário quando você confirmar."
    >
      <div className="space-y-2">
        {error && <InlineError message={error} />}
        {terms.length === 0 ? (
          <p className="m-0 text-xs leading-4 text-[var(--text-muted)]">Nenhum termo corrigido pendente para o glossário.</p>
        ) : (
          terms.map((t) => <TermRow key={t.term} item={t} busy={busyTerm === t.term} onPromote={(term) => void promote(term)} />)
        )}
      </div>
    </Card>
  );
}
