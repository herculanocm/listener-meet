import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { Check, Play, RefreshCw, Sparkles, X } from "lucide-react";
import { api, authMediaUrl } from "../api/client";
import type { RetroactiveMatchItem, RetroactivePreviewResponse } from "../api/types";
import { playAudioClip } from "../lib/audioOutput";
import { formatDuration, plural } from "../lib/format";
import { useDialogA11y } from "../lib/keyboard";
import { useResource } from "../lib/useResource";
import { Badge, Button, EmptyState, InlineError, Skeleton } from "./Primitives";

interface RetroRowProps {
  item: RetroactiveMatchItem;
  checked: boolean;
  onToggle: (cid: number) => void;
  onPlay: (meetingId: number, clusterId: number) => void;
  onOpenMeeting: (meetingId: number) => void;
}

function RetroRow({ item, checked, onToggle, onPlay, onOpenMeeting }: RetroRowProps) {
  const pct = Math.round(item.similarity * 100);
  return (
    <div className="flex items-center justify-between gap-2 rounded-[4px] px-2.5 py-2 hover:bg-[var(--bg-hover)]">
      <label className="flex min-w-0 flex-1 items-start gap-2.5 text-xs cursor-pointer">
        <input
          type="checkbox"
          checked={checked}
          onChange={() => onToggle(item.cluster_id)}
          className="mt-0.5 h-4 w-4 accent-[var(--accent)]"
        />
        <span className="min-w-0 flex-1">
          <span className="flex flex-wrap items-center gap-1.5">
            <strong className="text-[var(--text)]">{item.suggested_person_name}</strong>
            <Badge tone={item.above_threshold ? "success" : "warning"}>
              {item.above_threshold ? `Alta afinidade · ${pct}%` : `Sugestão · ${pct}%`}
            </Badge>
          </span>
          <span className="mt-0.5 block truncate text-[var(--text-muted)]">
            {item.meeting_title} · {formatDuration(item.speech_ms)}
          </span>
        </span>
      </label>
      <div className="flex items-center gap-1">
        <Button size="sm" variant="ghost" onClick={() => onPlay(item.meeting_id, item.cluster_id)}>
          <Play className="h-3.5 w-3.5" /> Ouvir
        </Button>
        <Button size="sm" variant="ghost" onClick={() => onOpenMeeting(item.meeting_id)}>
          Abrir
        </Button>
      </div>
    </div>
  );
}

function useModalSamplePlayer(onError: (msg: string) => void) {
  const audioRef = useRef<HTMLAudioElement | null>(null);
  useEffect(() => () => audioRef.current?.pause(), []);
  return useCallback(async (meetingId: number, clusterId: number) => {
    onError("");
    try {
      const url = await authMediaUrl(`/api/meetings/${meetingId}/review/sample/${clusterId}`);
      await playAudioClip(audioRef, url);
    } catch {
      onError("Não foi possível reproduzir a amostra de voz.");
    }
  }, [onError]);
}

function useRetroactiveState(onDone: (msg: string) => void) {
  const res = useResource<RetroactivePreviewResponse>("people:retroactive", (signal) =>
    api.get<RetroactivePreviewResponse>("/api/people/retroactive", { signal }),
  );
  const [selected, setSelected] = useState<number[]>([]);
  const [learn, setLearn] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const initializedRef = useRef(false);
  const matches = useMemo(() => res.data?.matches ?? [], [res.data]);

  // Só inicializa após a primeira carga fresca desta montagem (evita seleção fantasma de cache, B1/C6-r2)
  useEffect(() => {
    if (!res.loading && !res.error && res.data && !initializedRef.current) {
      initializedRef.current = true;
      setSelected(res.data.matches.filter((m) => m.above_threshold).map((m) => m.cluster_id));
    }
  }, [res.loading, res.error, res.data]);

  const validSelected = useMemo(() => {
    const ids = new Set(matches.map((m) => m.cluster_id));
    return selected.filter((id) => ids.has(id));
  }, [matches, selected]);

  const toggle = (cid: number) => setSelected((prev) => (prev.includes(cid) ? prev.filter((x) => x !== cid) : [...prev, cid]));
  const playClip = useModalSamplePlayer(setErr);

  const runAction = async (fn: () => Promise<string>, fallback: string) => {
    setBusy(true); setErr("");
    try { onDone(await fn()); }
    catch (e) { setErr(e instanceof Error ? e.message : fallback); }
    finally { setBusy(false); }
  };

  const refreshOnly = () => runAction(async () => {
    const r = await api.post<{ updated: number; meetings_touched: number }>("/api/people/retroactive/refresh", {});
    return `${plural(r.updated, "sugestão atualizada", "sugestões atualizadas")} em ${plural(r.meetings_touched, "reunião", "reuniões")}.`;
  }, "Não foi possível atualizar as sugestões.");

  const confirmSelected = () => {
    const items = matches.filter((m) => validSelected.includes(m.cluster_id)).map((m) => ({ cluster_id: m.cluster_id, person_id: m.suggested_person_id }));
    if (items.length === 0) return;
    void runAction(async () => {
      const r = await api.post<{ confirmed: number; affected_meetings: number[] }>("/api/people/retroactive/confirm", { items, learn });
      return `${plural(r.confirmed, "voz confirmada", "vozes confirmadas")} em ${plural(r.affected_meetings.length, "reunião", "reuniões")}.`;
    }, "Não foi possível confirmar as vozes selecionadas.");
  };

  return { res, matches, validSelected, learn, setLearn, busy, err, toggle, playClip, refreshOnly, confirmSelected };
}

function RetroModalHeader({ titleId, onClose }: { titleId: string; onClose: () => void }) {
  return (
    <div className="flex items-start justify-between gap-3">
      <div>
        <h2 id={titleId} className="type-subtitle m-0 flex items-center gap-2 text-[var(--text)]">
          <Sparkles className="h-4 w-4 text-[var(--accent)]" /> Reaplicar vozes nas reuniões pendentes
        </h2>
        <p className="type-caption mt-0.5 mb-0 text-[var(--text-muted)]">
          Compara os perfis atuais com vozes sem nome em reuniões antigas; nada muda sem a sua confirmação.
        </p>
      </div>
      <Button size="icon" variant="ghost" onClick={onClose} title="Fechar" aria-label="Fechar">
        <X className="h-4 w-4" />
      </Button>
    </div>
  );
}

function RetroModalFooter({
  busy, hasMatches, selectedCount, onRefresh, onClose, onConfirm,
}: {
  busy: boolean; hasMatches: boolean; selectedCount: number;
  onRefresh: () => void; onClose: () => void; onConfirm: () => void;
}) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border)] pt-3">
      <Button variant="ghost" disabled={busy || !hasMatches} onClick={onRefresh}>
        <RefreshCw className="h-3.5 w-3.5" /> Só atualizar sugestões
      </Button>
      <div className="flex items-center gap-2">
        <Button variant="ghost" onClick={onClose}>Cancelar</Button>
        <Button variant="primary" data-testid="retroactive-confirm-btn" disabled={busy || selectedCount === 0} onClick={onConfirm}>
          <Check className="h-4 w-4" /> {busy ? "Aplicando…" : `Confirmar selecionadas (${selectedCount})`}
        </Button>
      </div>
    </div>
  );
}

interface RetroactiveVoiceModalProps {
  onOpenMeeting: (meetingId: number) => void;
  onDone: (msg: string) => void;
  onClose: () => void;
}

// Modal de re-identificação retroativa de vozes pendentes em reuniões antigas (F6.12, U-222, CP3, CP11)
export function RetroactiveVoiceModal({ onOpenMeeting, onDone, onClose }: RetroactiveVoiceModalProps) {
  const titleId = useId();
  const dialogRef = useRef<HTMLDivElement | null>(null);
  useDialogA11y(dialogRef, onClose);
  const st = useRetroactiveState(onDone);

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-[var(--scrim)] p-4 backdrop-blur-xs">
      <div
        ref={dialogRef} role="dialog" aria-modal="true" aria-labelledby={titleId} tabIndex={-1}
        data-testid="retroactive-voice-modal"
        className="w-full max-w-2xl space-y-4 rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-surface)] p-5 shadow-[var(--shadow-float)]"
      >
        <RetroModalHeader titleId={titleId} onClose={onClose} />
        {st.res.error && <InlineError message={st.res.error.message} onRetry={st.res.reload} />}
        {st.err && <InlineError message={st.err} />}
        <div className="max-h-72 space-y-1 overflow-y-auto rounded-[8px] border border-[var(--border)] bg-[var(--bg-app)] p-2">
          {st.res.loading && !st.res.data ? (
            <Skeleton lines={4} className="p-2" />
          ) : st.matches.length === 0 ? (
            <EmptyState
              icon={<Sparkles className="h-4 w-4" />}
              title="Nenhuma correspondência nova"
              description="Todas as vozes pendentes já foram avaliadas ou ainda não têm perfil compatível."
            />
          ) : (
            st.matches.map((m) => (
              <RetroRow
                key={m.cluster_id} item={m} checked={st.validSelected.includes(m.cluster_id)}
                onToggle={st.toggle} onPlay={(mid, cid) => void st.playClip(mid, cid)}
                onOpenMeeting={(mid) => { onClose(); onOpenMeeting(mid); }}
              />
            ))
          )}
        </div>
        {st.matches.length > 0 && (
          <label className="flex items-center gap-2 text-xs text-[var(--text-secondary)] cursor-pointer">
            <input type="checkbox" checked={st.learn} onChange={(e) => st.setLearn(e.target.checked)} className="h-4 w-4 accent-[var(--accent)]" />
            Reforçar os perfis de voz com as amostras confirmadas (opcional)
          </label>
        )}
        <RetroModalFooter
          busy={st.busy} hasMatches={st.matches.length > 0} selectedCount={st.validSelected.length}
          onRefresh={() => void st.refreshOnly()} onClose={onClose} onConfirm={st.confirmSelected}
        />
      </div>
    </div>
  );
}
