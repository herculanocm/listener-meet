import type { ChangeSource, SeriesChange } from "../api/types";
import { formatShortDate } from "../lib/format";

export const changeKinds = { decision: "Decisão", owner: "Responsável", due: "Prazo" };

function value(item: ChangeSource, kind: SeriesChange["kind"]) {
  if (kind === "decision") return item.text;
  return kind === "due" ? formatShortDate(item.due) : item.owner;
}

export function ConfirmedChanges({ changes }: { changes?: SeriesChange[] }) {
  if (!changes?.length) return null;
  return (
    <div className="space-y-1 py-1" data-testid="confirmed-changes">
      <strong>Mudanças confirmadas</strong>
      {changes.map(({ id, kind, before, after }) => (
        <p key={id} className="break-words">
          {changeKinds[kind]} · {kind !== "decision" && <>{after.text} · </>}
          {value(before, kind)} → {value(after, kind)} · {formatShortDate(after.started_at)}
        </p>
      ))}
    </div>
  );
}
