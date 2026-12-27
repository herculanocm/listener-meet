import { useRef } from "react";
import { createPortal } from "react-dom";
import { useDialogA11y } from "../lib/keyboard";
import { Button } from "./Primitives";
import { alertTitle, type Checks } from "./MinutesChecks";

export function MinutesExportReview({ report, editing, cancel, review, proceed }: {
  report: Checks | null; editing: boolean; cancel: () => void; review: () => void; proceed: () => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  useDialogA11y(ref, cancel);
  const pending = report?.alerts.filter((a) => !a.confirmed) ?? [];
  return createPortal(
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-[var(--scrim)] p-4">
      <div role="dialog" aria-modal="true" aria-labelledby="minutes-export-title" ref={ref} onKeyDown={(e) => e.stopPropagation()}
        data-testid="minutes-export-review"
        className="max-h-full w-full max-w-lg space-y-3 overflow-auto rounded-lg bg-[var(--bg-surface)] p-5 text-sm text-[var(--text)] shadow-[var(--shadow-float)]">
        <h2 className="type-subtitle" id="minutes-export-title">Antes de compartilhar a ata</h2>
        {!report && <p role="alert">Não foi possível conferir os alertas. Você pode tentar de novo ou exportar sem conferir.</p>}
        {editing && <p>O documento usa a última versão salva. Seu rascunho fica de fora.</p>}
        {report?.pending_review && <p>O texto foi editado e os itens da ata aguardam revisão.</p>}
        {!!pending.length && (
          <>
            <ul className="max-h-52 list-disc space-y-1 overflow-auto rounded-lg bg-[var(--bg-app)] py-2 pl-7 pr-3 text-xs leading-5">
              {pending.map((a) => <li key={a.token} className="break-words">{alertTitle(a)}</li>)}
            </ul>
            <p>Em Resumo &amp; Ata, você pode ouvir as falas, corrigir os itens ou confirmar manualmente.</p>
          </>
        )}
        <div className="flex flex-wrap justify-end gap-2">
          <Button onClick={cancel}>Cancelar</Button>
          <Button onClick={proceed}>{report ? "Exportar mesmo assim" : "Exportar sem conferir"}</Button>
          <Button variant="primary" onClick={review}>Revisar na ata</Button>
        </div>
      </div>
    </div>, document.body,
  );
}
