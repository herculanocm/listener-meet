import { useCallback, useEffect, useState } from "react";
import { Play, Square } from "lucide-react";
import { api, ApiError, onEvent } from "../../api/client";
import type { ChangeSource, SeriesChange } from "../../api/types";
import { Button, InlineError } from "../../components/Primitives";
import { changeKinds } from "../../components/ConfirmedChanges";
import { useEvidencePlayer } from "../../components/useEvidencePlayer";
import { formatDate, formatShortDate, formatStamp } from "../../lib/format";

type Answer = Exclude<SeriesChange["state"], "pending">;
type Player = ReturnType<typeof useEvidencePlayer<ChangeSource>>;
const status = { pending: "A conferir", confirmed: "Mudança confirmada", distinct: "Decisões distintas", later: "Revisar depois" };
const choices = { confirmed: "Confirmar mudança", distinct: "Decisões distintas", later: "Revisar depois" };

function useChanges(path: string) {
  const [rows, setRows] = useState<SeriesChange[]>([]);
  const [readError, setReadError] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [revision, setRevision] = useState(0);
  const reload = useCallback(() => setRevision((n) => n + 1), []);
  useEffect(() => {
    const ctrl = new AbortController();
    let timer: number;
    const schedule = () => { ctrl.abort(); clearTimeout(timer); timer = window.setTimeout(reload, 120); };
    const off = ["meetings.changed", "people.changed", "series.changed", "resync"].map((event) => onEvent(event, schedule));
    void api.get<{ changes: SeriesChange[] }>(path, { signal: ctrl.signal }).then(({ changes }) => {
      if (ctrl.signal.aborted) return;
      setReadError(false);
      setRows((prev) => JSON.stringify(prev) === JSON.stringify(changes) ? prev : changes);
    }).catch(() => {
      if (!ctrl.signal.aborted) { setRows([]); setReadError(true); }
    });
    return () => { ctrl.abort(); clearTimeout(timer); off.forEach((unsubscribe) => unsubscribe()); };
  }, [path, reload, revision]);
  async function answer({ id, version }: SeriesChange, state: Answer) {
    setBusy(true);
    setError("");
    try {
      await api.post(path, { id, version, state });
    } catch (e) {
      setError(e instanceof ApiError && e.status === 409
        ? "A comparação mudou. Confira as duas falas de novo." : "Não foi possível confirmar a resposta.");
    } finally {
      setBusy(false);
      reload();
    }
  }
  return { rows, busy, answer, error: readError ? "Não foi possível consultar as mudanças." : error, retry: () => { setError(""); reload(); } };
}

function Source({ item, label, player }: { item: ChangeSource; label: string; player: Player }) {
  const playing = player.playing === item;
  const Icon = playing ? Square : Play;
  return (
    <div className="min-w-0 space-y-1 break-words">
      <div className="text-[var(--text-secondary)]">{label} · {formatDate(item.started_at)} · {item.title}</div>
      <p className="font-medium">{item.text}</p>
      {item.owner !== undefined && <p>{item.owner || "Sem responsável"} · {formatShortDate(item.due)}</p>}
      <blockquote className="border-l-2 border-[var(--border)] pl-2 text-[var(--text-secondary)]">{item.quote}</blockquote>
      <Button size="sm" variant="secondary" data-meeting-id={item.meeting_id}
        aria-label={`${playing ? "Parar" : "Ouvir"} · ${label} · ${item.title} · ${formatStamp(item.t_ms)}`}
        onClick={() => void player.toggle(item)}>
        <Icon className="h-3.5 w-3.5" /> {playing ? "Parar" : "Ouvir"} · {formatStamp(item.t_ms)}
      </Button>
    </div>
  );
}

export function SeriesChanges({ mid }: { mid: number }) {
  const { rows, error, busy, answer, retry } = useChanges(`/api/meetings/${mid}/series-changes`);
  const player = useEvidencePlayer<ChangeSource>();
  const { stop } = player;
  useEffect(() => () => stop(), [rows, stop]);
  if (!rows.length && !error) return null;
  return (
    <section data-testid="series-changes" className="space-y-3 rounded-lg border border-[var(--stroke-card)] bg-[var(--bg-surface)] p-4 text-xs leading-5">
      <h3 className="text-sm font-semibold">Mudanças na série</h3>
      {error && <InlineError message={error} onRetry={retry} />}
      {player.error && <p role="alert">Não foi possível reproduzir o trecho.</p>}
      {rows.map((row) => (
        <article key={row.id} data-state={row.state} className="space-y-2 border-t border-[var(--border)] pt-2">
          <p className="font-semibold" role="status">
            {changeKinds[row.kind]} · {row.changed ? "Ata alterada, confira novamente" : status[row.state]}
          </p>
          <div className="grid gap-3 [grid-template-columns:repeat(auto-fit,minmax(min(100%,14rem),1fr))]">
            <Source label="Anterior" item={row.before} player={player} />
            <Source label="Atual" item={row.after} player={player} />
          </div>
          <div className="flex flex-wrap gap-1.5">
            {(Object.keys(choices) as Answer[]).map((state) => (
              <Button key={state} size="sm" variant={state === "confirmed" ? "primary" : "secondary"}
                disabled={busy || row.state === state} onClick={() => void answer(row, state)}>
                {choices[state]}
              </Button>
            ))}
          </div>
        </article>
      ))}
    </section>
  );
}
