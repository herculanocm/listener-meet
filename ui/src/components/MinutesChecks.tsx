import { useCallback, useEffect, useRef, useState } from "react";
import { api, onEvent } from "../api/client";
import { formatStamp, plural } from "../lib/format";
import { Badge, Button, InlineError } from "./Primitives";
import { useEvidencePlayer } from "./useEvidencePlayer";

const labels = {
  evidence: "Sem evidência válida", identity: "Identidade incerta", owner: "Responsável ambíguo",
  date: "Data indefinida", contradiction: "Possível contradição",
};

interface Source {
  meeting_id: number; t_ms: number; quote: string; cluster_id?: number | null;
  title?: string; text?: string; owner?: string; due?: string;
}

interface Alert {
  token: string; key: string; kind: keyof typeof labels; text: string; owner: string | null; due: string | null;
  speech: Source | null; before?: Source; confirmed: boolean;
}

export interface Checks {
  version: string; minutes_version: string; pending_review: boolean; alerts: Alert[];
}

export const checksPath = (mid: number) => `/api/meetings/${mid}/minutes-checks`;
export const alertTitle = (a: Alert) => `${labels[a.kind]} · ${a.text}`;

function useChecks(mid: number) {
  const [report, setReport] = useState<Checks>();
  const [revision, setRevision] = useState(0);
  const [failed, setFailed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const reload = useCallback(() => setRevision((n) => n + 1), []);
  useEffect(() => {
    const ctrl = new AbortController();
    let timer: number;
    const schedule = () => { ctrl.abort(); clearTimeout(timer); timer = window.setTimeout(reload, 120); };
    const off = ["meetings.changed", "people.changed", "series.changed", "resync"].map((event) => onEvent(event, schedule));
    void api.get<Checks>(checksPath(mid), { signal: ctrl.signal }).then((data) => {
      if (ctrl.signal.aborted) return;
      setFailed(false);
      setReport((prev) => prev?.version === data.version ? prev : data);
    }).catch(() => {
      if (!ctrl.signal.aborted) { setReport(undefined); setFailed(true); }
    });
    return () => { ctrl.abort(); clearTimeout(timer); off.forEach((unsubscribe) => unsubscribe()); };
  }, [mid, revision, reload]);
  async function confirm(token: string) {
    setBusy(true);
    setError("");
    try { await api.post(checksPath(mid), { token }); }
    catch (e) { setError(e instanceof Error ? e.message : "Não foi possível confirmar o alerta."); }
    finally { reload(); setBusy(false); }
  }
  return { report, busy, confirm, error: failed ? "Não foi possível conferir a ata." : error, retry: () => { setError(""); reload(); } };
}

interface Actions {
  onVoice: (id: number) => void;
  onCorrect: (key: string) => void;
}

type Player = ReturnType<typeof useEvidencePlayer<Source>>;

function Speech({ source, player }: { source: Source; player: Player }) {
  const playing = player.playing === source;
  return (
    <div className="space-y-1 border-l-2 border-[var(--border)] pl-2 text-[var(--text-secondary)]">
      {source.title && <p>{[source.title, source.text, source.owner, source.due].filter(Boolean).join(" · ")}</p>}
      <blockquote>{source.quote}</blockquote>
      <Button size="sm" onClick={() => void player.toggle(source)}>
        {playing ? "Parar" : "Ouvir"} · {formatStamp(source.t_ms)}
      </Button>
    </div>
  );
}

function CheckRow({ alert: a, actions, player, busy, confirm }: {
  alert: Alert; actions: Actions; player: Player; busy: boolean; confirm: (token: string) => Promise<void>;
}) {
  const cluster = a.speech?.cluster_id;
  return (
    <li className="space-y-2 break-words py-3" data-check={a.kind}>
      <div className="font-semibold">{labels[a.kind]}</div>
      <p>{[a.text, a.owner, a.due].filter(Boolean).join(" · ")}</p>
      {a.before && <Speech source={a.before} player={player} />}
      {a.speech && <Speech source={a.speech} player={player} />}
      {a.before && <p>Confira a comparação em Mudanças na série. Confirmar aqui vale só para a revisão desta ata.</p>}
      {a.confirmed ? <Badge>Confirmado manualmente</Badge> : (
        <div className="flex flex-wrap gap-2">
          {a.kind === "identity" && cluster != null && (
            <Button size="sm" onClick={() => { player.stop(); actions.onVoice(cluster); }}>Revisar voz</Button>
          )}
          <Button size="sm" onClick={() => actions.onCorrect(a.key)}>Corrigir</Button>
          <Button size="sm" variant="ghost" disabled={busy} onClick={() => void confirm(a.token)}>Confirmar manualmente</Button>
        </div>
      )}
    </li>
  );
}

export function MinutesChecks({ mid, version, reveal, ...actions }: Actions & { mid: number; version: string; reveal: number }) {
  const { report, confirm, busy, error, retry } = useChecks(mid);
  const player = useEvidencePlayer<Source>();
  useEffect(() => { player.stop(); }, [report?.version, player.stop]);
  const alerts = report?.minutes_version === version ? report.alerts : [];
  const pending = alerts.filter((a) => !a.confirmed);
  const accepted = alerts.filter((a) => a.confirmed);
  const render = (a: Alert) => (
    <CheckRow key={a.token} alert={a} player={player} busy={busy} confirm={confirm} actions={actions} />
  );
  const details = useRef<HTMLDetailsElement>(null);
  const shown = useRef(0);
  useEffect(() => {
    if (!details.current || shown.current === reveal) return;
    shown.current = reveal;
    details.current.open = true;
    details.current.querySelector("summary")?.focus();
  }, [reveal, pending.length]);
  if (!alerts.length && !error) return null;
  return (
    <section className="space-y-2 rounded-lg border border-[var(--border)] p-3 text-xs leading-5" data-testid="minutes-checks">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-semibold">Revisão da ata</h3>
        {!!pending.length && <Badge tone="warning">{plural(pending.length, "alerta", "alertas")}</Badge>}
      </div>
      {error && <InlineError message={error} onRetry={retry} />}
      {player.error && <InlineError message="Não foi possível ouvir a fala." />}
      {!!pending.length && (
        <details ref={details} onToggle={(e) => { if (!e.currentTarget.open) player.stop(); }}>
          <summary className="cursor-pointer font-medium text-[var(--accent)]">Conferir pontos antes de compartilhar</summary>
          <p className="mt-2">Confira se as falas sustentam a ata. Você pode deixar alertas pendentes ao exportar.</p>
          <ul className="divide-y divide-[var(--border)]">{pending.map(render)}</ul>
        </details>
      )}
      {!!accepted.length && (
        <details onToggle={(e) => { if (!e.currentTarget.open) player.stop(); }}>
          <summary className="cursor-pointer">Confirmações manuais ({accepted.length})</summary>
          <ul>{accepted.map(render)}</ul>
        </details>
      )}
    </section>
  );
}
