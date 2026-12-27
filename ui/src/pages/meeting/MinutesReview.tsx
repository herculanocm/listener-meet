import { useEffect, useState } from "react";
import type { MinutesReviewItem, SummaryDoc } from "../../api/types";
import { MinutesChecks } from "../../components/MinutesChecks";
import { Button } from "../../components/Primitives";

export function useMinutesEditor(meetingId: number, server?: SummaryDoc) {
  const [base, setBase] = useState<SummaryDoc>();
  const [draft, setDraft] = useState("");
  const [items, setItems] = useState<MinutesReviewItem[] | null>(null);
  const [previous, setPrevious] = useState<MinutesReviewItem[]>([]);
  const [saving, setSaving] = useState(false);
  useEffect(() => { setBase(undefined); setItems(null); setDraft(""); setPrevious([]); }, [meetingId]);
  const close = () => { setBase(undefined); setItems(null); setPrevious([]); };
  return {
    previous, base, server, draft, items, saving, setSaving, setItems,
    editing: Boolean(base), conflict: Boolean(base && server?.version !== base.version),
    startEdit() { setBase(server); setDraft(server?.text ?? ""); setItems(null); },
    cancelEdit() { if (!saving) close(); },
    markSaved: close,
    changeDraft(next: string) {
      if (!saving) {
        setDraft(next);
        setItems((prev) => prev?.map((item) => ({ ...item, confirmed: false })) ?? null);
      }
    },
    rebase() {
      if (!server) return;
      if (items && base) {
        const drafts = new Map(items.map((item) => [item.key, item]));
        const current = server.items ?? [];
        const same = server.id === base.id;
        setPrevious((prev) => [...prev, ...items.filter((i) => !same || !current.some((n) => n.key === i.key))]);
        setItems(current.map((item) => {
          const old = base.items?.find((i) => i.key === item.key);
          const draftItem = drafts.get(item.key);
          const next = { ...item, confirmed: false };
          if (same && old && draftItem) {
            if (draftItem.text !== old.text) next.text = draftItem.text;
            if (draftItem.owner !== old.owner) next.owner = draftItem.owner;
            if (draftItem.due !== old.due) next.due = draftItem.due;
          }
          return next;
        }));
      }
      setBase(server);
    },
  };
}

type Editor = ReturnType<typeof useMinutesEditor>;
const field = "w-full rounded border border-[var(--border)] bg-[var(--bg-app)] px-2 py-1 text-[var(--text)]";

function ReviewRow({ item, original, change }: {
  item: MinutesReviewItem; original: MinutesReviewItem; change: (next: MinutesReviewItem) => void;
}) {
  const names: Record<string, string> = { actions: "Ação", decisions: "Decisão", highlights: "Destaque", next_steps: "Próximo passo" };
  const label = names[item.key.split(":")[0]] ?? "Pendência";
  const edit = (patch: Partial<MinutesReviewItem>) => change({ ...item, ...patch, confirmed: false });
  return (
    <div data-item-key={item.key} className="space-y-2 border-t border-[var(--border)] pt-2">
      <p className="break-words text-[var(--text-muted)]">{[label, original.text, original.owner, original.due].filter(Boolean).join(" · ")}</p>
      <input className={field} aria-label={label} value={item.text} onChange={(e) => edit({ text: e.target.value })} />
      {item.owner !== undefined && (
        <div className="grid grid-cols-2 gap-2">
          <label>Responsável<input data-testid="minutes-owner" className={field} value={item.owner} onChange={(e) => edit({ owner: e.target.value })} /></label>
          <label>Prazo<input className={field} type="date" value={item.due} onChange={(e) => edit({ due: e.target.value })} /></label>
        </div>
      )}
      <label className="flex items-center gap-2">
        <input type="checkbox" checked={!!item.confirmed} onChange={(e) => change({ ...item, confirmed: e.target.checked })} />
        Conferi com a ata
      </label>
    </div>
  );
}

export function MinutesReview({ editor, mid, onVoice, reveal }: { editor: Editor; reveal: number; mid: number; onVoice: (id: number) => void }) {
  const { server, base, items, setItems } = editor;
  const correct = (key: string) => {
    editor.startEdit();
    setItems(server?.items ?? []);
    requestAnimationFrame(() => {
      const row = Array.from(document.querySelectorAll<HTMLElement>("[data-item-key]")).find((el) => el.dataset.itemKey === key);
      row?.querySelector("input")?.focus();
    });
  };
  if (!base && !server?.pending_review) {
    return server?.version ? <MinutesChecks key={`${mid}-${server.version}`} mid={mid} version={server.version}
      onCorrect={correct} onVoice={onVoice} reveal={reveal} /> : null;
  }
  const originals = base?.items ?? [];
  return (
    <fieldset disabled={editor.saving} className="min-w-0 space-y-3 rounded-lg border border-[var(--border)] p-3 text-xs leading-5">
      {server?.pending_review && <p>Itens pendentes de revisão. O briefing usa a ata editada até você conferir os itens.</p>}
      {editor.previous.length > 0 && (
        <div>Rascunho de itens da ata anterior para comparação
          {editor.previous.map((i, index) => <p key={index}>{[i.text, i.owner, i.due].filter(Boolean).join(" · ")}</p>)}
        </div>
      )}
      {editor.conflict && (
        <div role="alert" data-testid="minutes-conflict">
          <strong>Outra janela alterou a ata. Compare com seu rascunho antes de salvar.</strong>
          <p className="my-2 max-h-56 overflow-auto whitespace-pre-wrap break-words">{server?.text}</p>
          {server?.items?.map((i) => <p key={i.key}>{[i.text, i.owner, i.due].filter(Boolean).join(" · ")}</p>)}
          {server && <Button size="sm" onClick={editor.rebase}>Manter meu texto e revisar os itens da versão atual</Button>}
        </div>
      )}
      {base && !editor.conflict && (
        <>
          <p>Salvar não gera resumos. Confira os itens depois de editar o texto para atualizar também o briefing.</p>
          <Button size="sm" onClick={() => setItems(items ? null : originals)}>
            {items ? "Descartar revisão e editar só o texto" : originals.length ? "Revisar itens da ata" : "Confirmar ata sem itens"}
          </Button>
          {items && <p>{items.filter((item) => item.confirmed).length} de {items.length} itens conferidos. Salve a ata para aplicar.</p>}
        </>
      )}
      {items?.map((item, index) => (
        <ReviewRow key={item.key} item={item} original={originals[index]}
          change={(next) => setItems(items.map((i) => i.key === next.key ? next : i))} />
      ))}
    </fieldset>
  );
}
