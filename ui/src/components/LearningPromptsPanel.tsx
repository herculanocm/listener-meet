import { useEffect, useState } from "react";
import { Plus, Save, Trash2 } from "lucide-react";
import { api } from "../api/client";
import type { CorrectedTermItem, LearningMemoState, LearningState } from "../api/types";
import { formatDate } from "../lib/format";
import { Badge, Button, Card, Switch } from "./Primitives";

export function LearningMemoCard({
  kind,
  state,
  onSaved,
  onFlash,
}: {
  kind: "minutes" | "suggest";
  state: LearningMemoState;
  onSaved: (next: LearningState) => void;
  onFlash: (msg: string) => void;
}) {
  const [memo, setMemo] = useState(state.memo);
  const [learn, setLearn] = useState(state.learn);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    setMemo(state.memo);
    setLearn(state.learn);
  }, [state.memo, state.learn]);

  const trimmedLen = memo.trim().length;
  const tooLong = trimmedLen > state.max_chars;
  const dirty = memo.trim() !== state.memo.trim() || learn !== state.learn;

  const title = kind === "minutes" ? "O que o assistente aprendeu na ata" : "O que o assistente aprendeu";
  const subtitle = state.updated_at
    ? `Refeito em ${formatDate(state.updated_at)} com ${state.count} ${kind === "minutes" ? "edições" : "avaliações"}.`
    : kind === "minutes"
      ? `Ainda nenhum: entra com ${state.min_edits ?? 3} edições em atas, ações descartadas ou títulos (${state.pending_edits ?? 0}/${state.min_edits ?? 3} pendentes).`
      : `Ainda nenhum: entra com ${state.min_ratings ?? 10} avaliações das sugestões ao vivo.`;

  const save = async () => {
    if (tooLong) return;
    setSaving(true);
    try {
      const next = await api.put<LearningState>(`/api/learning/memo/${kind}`, {
        memo: memo.trim(),
        learn,
      });
      onSaved(next);
      onFlash("Memorando atualizado");
    } catch (e) {
      onFlash(e instanceof Error ? e.message : "Não foi possível salvar o memorando");
    } finally {
      setSaving(false);
    }
  };

  return (
    <Card
      title={title}
      subtitle={subtitle}
      action={
        <Switch
          checked={learn}
          onChange={setLearn}
          label={kind === "minutes" ? "Aprender estilo da ata com suas edições" : "Aprender com avaliações"}
        />
      }
    >
      <div className="space-y-3">
        <div className="flex items-center justify-between text-xs text-[var(--text-muted)]">
          <span>
            {kind === "minutes" ? "Aprender estilo da ata com suas edições" : "Aprender com as avaliações das sugestões"}
          </span>
          <Badge tone={learn ? "success" : "neutral"}>{learn ? "Ligado" : "Desligado"}</Badge>
        </div>
        <textarea
          value={memo}
          onChange={(e) => setMemo(e.target.value)}
          rows={5}
          placeholder="Nenhum memorando salvo ainda…"
          className="w-full rounded-lg border border-[var(--border-strong)] bg-[var(--bg-app)] p-3 text-xs leading-relaxed"
        />
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Button size="sm" variant="ghost" disabled={!memo} onClick={() => setMemo("")}>
              <Trash2 className="h-3.5 w-3.5" /> Limpar
            </Button>
            <span className={`text-xs ${tooLong ? "font-medium text-[var(--danger)]" : "text-[var(--text-muted)]"}`}>
              {trimmedLen} de {state.max_chars} caracteres
            </span>
          </div>
          <Button size="sm" variant="primary" disabled={saving || tooLong || !dirty} onClick={save}>
            <Save className="h-3.5 w-3.5" /> {saving ? "Salvando…" : "Salvar memorando"}
          </Button>
        </div>
      </div>
    </Card>
  );
}

export function CorrectedTermsCard({
  terms,
  onPromoted,
  onFlash,
}: {
  terms: CorrectedTermItem[];
  onPromoted: (next: LearningState, term: string) => void;
  onFlash: (msg: string) => void;
}) {
  const [busyTerm, setBusyTerm] = useState("");

  const promote = async (term: string) => {
    setBusyTerm(term);
    try {
      const next = await api.post<LearningState & { promoted: boolean }>("/api/learning/glossary/promote", { term });
      onPromoted(next, term);
    } catch (e) {
      onFlash(e instanceof Error ? e.message : "Não foi possível adicionar ao glossário");
    } finally {
      setBusyTerm("");
    }
  };

  return (
    <Card
      title="Termos corrigidos sugeridos"
      subtitle="Extraídos das suas edições em atas e títulos. Só entram no glossário quando você clicar (CP3)."
    >
      {terms.length === 0 ? (
        <p className="m-0 text-xs text-[var(--text-muted)]">Nenhum termo corrigido pendente para o glossário.</p>
      ) : (
        <div className="space-y-2">
          {terms.map((t) => (
            <div
              key={t.term}
              className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[var(--border)] bg-[var(--bg-app)] px-3 py-2"
            >
              <div className="text-xs">
                <strong className="font-semibold text-[var(--text)]">{t.term}</strong>
                <span className="ml-2 text-[var(--text-muted)]">
                  (antes: {t.replaced}, {t.count}x)
                </span>
              </div>
              <Button size="sm" variant="secondary" disabled={busyTerm === t.term} onClick={() => promote(t.term)}>
                <Plus className="h-3.5 w-3.5" /> Adicionar ao glossário
              </Button>
            </div>
          ))}
        </div>
      )}
    </Card>
  );
}
