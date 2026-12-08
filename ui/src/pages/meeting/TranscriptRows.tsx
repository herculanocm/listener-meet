import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AudioLines, Play, Share2, UserCheck } from "lucide-react";
import type { TranscriptRow } from "../../api/types";
import { roleInDisplayName } from "../../lib/speakerNames";
import { type PlayerTimeStore, useIsSegmentActive } from "./playerTimeStore";

export interface EnrollDraft {
  startSec: number;
  endSec: number;
  channel: "R" | "L";
}

export interface ClipDraft {
  startSec: number;
  endSec: number;
}

export interface ContextMenuState {
  x: number;
  y: number;
  row: TranscriptRow;
}

export interface TranscriptRowViewProps {
  row: TranscriptRow;
  displayName?: string;
  color: string;
  active: boolean;
  continued?: boolean;
  virtualIndex?: number;
  focusable?: boolean;
  identifiable?: boolean;
}

const ROW_VISIBILITY_STYLE: React.CSSProperties = {
  contentVisibility: "auto",
  containIntrinsicSize: "auto 48px",
  contain: "layout style",
};

const CONTINUED_ROW_VISIBILITY_STYLE: React.CSSProperties = {
  contentVisibility: "auto",
  containIntrinsicSize: "auto 24px",
  contain: "layout style",
};

export function buildEnrollDraft(row: TranscriptRow): EnrollDraft {
  const startSec = Math.max(0, Math.floor(row.t_start_ms / 1000));
  const endSec = Math.max(startSec + 1, Math.ceil(row.t_end_ms / 1000));
  return { startSec, endSec, channel: row.channel === "L" ? "L" : "R" };
}

export function buildClipDraft(row: TranscriptRow, durationMs?: number | null): ClipDraft {
  const startSec = Math.max(0, Math.floor(row.t_start_ms / 1000));
  const rawEnd = Math.max(startSec + 1, Math.ceil(row.t_end_ms / 1000));
  let endSec = rawEnd - startSec < 5 ? startSec + 5 : rawEnd;
  if (durationMs && durationMs > 0) {
    endSec = Math.min(endSec, Math.max(startSec + 1, Math.ceil(durationMs / 1000)));
  }
  return { startSec, endSec };
}

export function canIdentifyRow(row: TranscriptRow, reviewableClusterIds?: ReadonlySet<number>): boolean {
  if (row.cluster_id == null) return false;
  return reviewableClusterIds ? reviewableClusterIds.has(row.cluster_id) : row.channel !== "L";
}

function speakerTitle(identifiable: boolean, unnamed: boolean, fullHint?: string): string | undefined {
  if (!identifiable) return fullHint;
  if (unnamed) return "Clique para atribuir nome a esta voz";
  return fullHint
    ? `${fullHint} — Clique para alterar ou reidentificar esta voz`
    : "Clique para alterar ou reidentificar esta voz";
}

function TranscriptRowHeader({
  row, shownName, fullHint, color, identifiable,
}: {
  row: TranscriptRow; shownName: string; fullHint?: string; color: string; identifiable: boolean;
}) {
  const unnamed = row.person_id == null;
  const showRole = Boolean(row.role && !roleInDisplayName(shownName, row.role));
  return (
    <div className="flex items-center gap-1.5">
      <span className="h-2 w-2 shrink-0 rounded-full" style={{ background: color }} />
      <span
        data-speaker-action={identifiable ? "true" : undefined}
        title={speakerTitle(identifiable, unnamed, fullHint)}
        className={`shrink-0 text-xs leading-4 font-semibold ${
          identifiable
            ? `${unnamed ? "text-[var(--warning)]" : "text-[var(--text)]"} hover:underline hover:text-[var(--accent)]`
            : "text-[var(--text)]"
        }`}
      >
        {shownName}
      </span>
      {showRole && <span className="min-w-0 truncate text-xs leading-4 text-[var(--text-muted)]">· {row.role}</span>}
      <span className="ml-auto shrink-0 font-mono text-xs leading-4 text-[var(--text-muted)] tabular-nums">{row.stamp}</span>
    </div>
  );
}

// Linha de fala com agrupamento visual de falas consecutivas preservando o invariante 1:1 de virtualização (F6.14, U-229)
export const TranscriptRowView = React.memo(function TranscriptRowView({
  row, displayName, color, active, continued = false, virtualIndex, focusable = true, identifiable = false,
}: TranscriptRowViewProps) {
  const shownName = displayName ?? row.display_name ?? row.name;
  const fullHint = shownName !== row.name ? row.name : undefined;
  const rowPadding = continued ? "px-2.5 py-0.5" : "px-2.5 pt-2 pb-1";
  const rowTone = active
    ? "border-[var(--accent)] bg-[var(--bg-selected)]"
    : "border-transparent hover:bg-[var(--bg-hover)]";
  const continuedTitle = continued ? `${fullHint ?? shownName} (${row.stamp})` : undefined;

  return (
    <div
      role="button" tabIndex={focusable ? 0 : -1}
      data-segment-id={row.segment_id} data-active={active ? "true" : "false"} data-virtual-index={virtualIndex}
      title={continuedTitle}
      style={continued ? CONTINUED_ROW_VISIBILITY_STYLE : ROW_VISIBILITY_STYLE}
      className={`block w-full rounded-[4px] border-l-2 ${rowPadding} text-left cursor-pointer ${rowTone}`}
    >
      {continued ? (
        <div className="flex items-start gap-2">
          <span className="sr-only">{shownName} às {row.stamp}: </span>
          <p className="m-0 flex-1 pl-3.5 text-sm leading-5 text-[var(--text-secondary)]">{row.text}</p>
          <span className="shrink-0 font-mono text-xs leading-5 text-[var(--text-muted)]/70 tabular-nums">{row.stamp}</span>
        </div>
      ) : (
        <>
          <TranscriptRowHeader row={row} shownName={shownName} fullHint={fullHint} color={color} identifiable={identifiable} />
          <p className="m-0 mt-0.5 text-sm leading-5 text-[var(--text-secondary)]">{row.text}</p>
        </>
      )}
    </div>
  );
});

// Linha compacta de transcrição em React.memo: mínimo de nós DOM e zero handlers por linha (F6.3, 1F.3, U-208)
export const TranscriptRowItem = React.memo(function TranscriptRowItem({
  row, color, timeStore,
}: {
  row: TranscriptRow; color: string; timeStore: PlayerTimeStore;
}) {
  const active = useIsSegmentActive(row.segment_id, timeStore);
  return <TranscriptRowView row={row} color={color} active={active} />;
});

function useContextDismiss(onClose: () => void): void {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("mousedown", onClose);
    window.addEventListener("keydown", onKey);
    return () => { window.removeEventListener("mousedown", onClose); window.removeEventListener("keydown", onKey); };
  }, [onClose]);
}

export function TranscriptContextMenu({
  menu, durationMs, identifiable, onClose, onSeek, onEnroll, onShareClip, onIdentifyVoice,
}: {
  menu: ContextMenuState; durationMs?: number | null; identifiable: boolean; onClose: () => void; onSeek: (tMs: number) => void;
  onEnroll: (draft: EnrollDraft) => void; onShareClip?: (draft: ClipDraft) => void;
  onIdentifyVoice?: (clusterId: number, openPicker: boolean) => void;
}) {
  useContextDismiss(onClose);
  const left = Math.min(menu.x, Math.max(8, window.innerWidth - 248));
  const top = Math.min(menu.y, Math.max(8, window.innerHeight - 172));
  const itemCls = "flex w-full items-center gap-2 rounded-[4px] px-2.5 py-1.5 text-xs leading-4 text-[var(--text)] hover:bg-[var(--bg-hover)] cursor-pointer";
  const unnamed = menu.row.person_id == null;
  return (
    <div
      role="menu" onMouseDown={(e) => e.stopPropagation()} style={{ left, top }}
      className="fixed z-40 w-60 rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-elevated)] p-1 shadow-[var(--shadow-md)]"
    >
      {onIdentifyVoice && identifiable && menu.row.cluster_id != null && (
        <button
          type="button" role="menuitem" data-testid="transcript-identify-voice"
          onClick={() => { onIdentifyVoice(menu.row.cluster_id!, unnamed); onClose(); }} className={itemCls}
        >
          <UserCheck className="h-3.5 w-3.5" /> {unnamed ? "Atribuir nome a esta voz…" : "Alterar ou reidentificar voz…"}
        </button>
      )}
      {onShareClip && (
        <button type="button" role="menuitem" data-testid="transcript-share-clip" onClick={() => { onShareClip(buildClipDraft(menu.row, durationMs)); onClose(); }} className={itemCls}>
          <Share2 className="h-3.5 w-3.5" /> Compartilhar / recortar trecho…
        </button>
      )}
      <button type="button" role="menuitem" onClick={() => { onEnroll(buildEnrollDraft(menu.row)); onClose(); }} className={itemCls}>
        <AudioLines className="h-3.5 w-3.5" /> Cadastrar amostra deste trecho
      </button>
      <button type="button" role="menuitem" onClick={() => { onSeek(menu.row.play_from_ms); onClose(); }} className={itemCls}>
        <Play className="h-3.5 w-3.5" /> Tocar a partir de [{menu.row.stamp}]
      </button>
    </div>
  );
}

export function TranscriptHoverBar({
  barRef, identifyBtnRef, showShare, showIdentify, onIdentify, onShare,
}: {
  barRef: React.RefObject<HTMLDivElement | null>; identifyBtnRef: React.RefObject<HTMLButtonElement | null>;
  showShare: boolean; showIdentify: boolean;
  onIdentify: (e: React.MouseEvent) => void; onShare: (e: React.MouseEvent) => void;
}) {
  const cls = "rounded-[4px] bg-[var(--bg-elevated)] px-1.5 py-0.5 text-xs leading-4 font-medium text-[var(--accent)] shadow-[var(--shadow-sm)] hover:bg-[var(--accent-soft)] cursor-pointer";
  return (
    <div ref={barRef} style={{ display: "none" }} className="absolute right-14 z-10 items-center gap-1">
      {showIdentify && (
        <button
          ref={identifyBtnRef} type="button" data-testid="transcript-hover-identify" onClick={onIdentify}
          title="Atribuir nome ou reidentificar esta voz na reunião" className={cls}
        >
          Atribuir nome
        </button>
      )}
      {showShare && (
        <button type="button" data-testid="transcript-hover-share" onClick={onShare} title="Compartilhar ou recortar este trecho" className={cls}>
          Compartilhar
        </button>
      )}
    </div>
  );
}

function findRowFromTarget(target: EventTarget | null, byId: Map<number, TranscriptRow>): TranscriptRow | undefined {
  const el = (target as HTMLElement | null)?.closest<HTMLElement>("[data-segment-id]");
  return el ? byId.get(Number(el.dataset.segmentId)) : undefined;
}

export function useTranscriptHoverBar(
  byId: Map<number, TranscriptRow>, durationMs: number | null | undefined,
  reviewableClusterIds: ReadonlySet<number> | undefined,
  onShareClip?: (draft: ClipDraft) => void,
  onIdentifyVoice?: (clusterId: number, openPicker: boolean) => void,
) {
  const hoveredIdRef = useRef<number | null>(null);
  const hoverBarRef = useRef<HTMLDivElement | null>(null);
  const identifyBtnRef = useRef<HTMLButtonElement | null>(null);

  const onMouseOver = useCallback((e: React.MouseEvent<HTMLDivElement>) => {
    const rowEl = (e.target as HTMLElement).closest<HTMLElement>("[data-segment-id]");
    const bar = hoverBarRef.current;
    if (!rowEl || !bar) return;
    const id = Number(rowEl.dataset.segmentId);
    hoveredIdRef.current = id;
    const row = byId.get(id);
    const idBtn = identifyBtnRef.current;
    if (idBtn && row) {
      const showId = Boolean(onIdentifyVoice && canIdentifyRow(row, reviewableClusterIds));
      idBtn.style.display = showId ? "inline-flex" : "none";
      if (showId) idBtn.textContent = row.person_id == null ? "Atribuir nome" : "Alterar voz";
    }
    bar.style.top = `${rowEl.offsetTop + (rowEl.offsetHeight < 32 ? 2 : 4)}px`;
    bar.style.display = "inline-flex";
  }, [byId, onIdentifyVoice, reviewableClusterIds]);
  const onMouseLeave = useCallback(() => {
    hoveredIdRef.current = null;
    if (hoverBarRef.current) hoverBarRef.current.style.display = "none";
  }, []);
  const triggerHoverIdentify = useCallback((e: React.MouseEvent) => {
    e.stopPropagation();
    const row = hoveredIdRef.current != null ? byId.get(hoveredIdRef.current) : undefined;
    if (row && onIdentifyVoice && row.cluster_id != null && canIdentifyRow(row, reviewableClusterIds)) {
      onIdentifyVoice(row.cluster_id, row.person_id == null);
    }
  }, [byId, onIdentifyVoice, reviewableClusterIds]);
  const triggerHoverShare = useCallback((e: React.MouseEvent) => {
    e.stopPropagation();
    const row = hoveredIdRef.current != null ? byId.get(hoveredIdRef.current) : undefined;
    if (row && onShareClip) onShareClip(buildClipDraft(row, durationMs));
  }, [byId, durationMs, onShareClip]);

  return { hoverBarRef, identifyBtnRef, onMouseOver, onMouseLeave, triggerHoverIdentify, triggerHoverShare };
}

export function useTranscriptDelegation(
  rows: TranscriptRow[], durationMs: number | null | undefined,
  reviewableClusterIds: ReadonlySet<number> | undefined,
  onSeek: (tMs: number) => void, onShareClip?: (draft: ClipDraft) => void,
  onIdentifyVoice?: (clusterId: number, openPicker: boolean) => void,
) {
  const [ctxMenu, setCtxMenu] = useState<ContextMenuState | null>(null);
  const byId = useMemo(() => new Map(rows.map((r) => [r.segment_id, r])), [rows]);
  const hover = useTranscriptHoverBar(byId, durationMs, reviewableClusterIds, onShareClip, onIdentifyVoice);

  const onClick = useCallback((e: React.MouseEvent<HTMLDivElement>) => {
    const row = findRowFromTarget(e.target, byId);
    if (!row) return;
    if (onIdentifyVoice && (e.target as HTMLElement | null)?.closest("[data-speaker-action]") && row.cluster_id != null && canIdentifyRow(row, reviewableClusterIds)) {
      onIdentifyVoice(row.cluster_id, row.person_id == null);
      return;
    }
    onSeek(row.play_from_ms);
  }, [byId, onIdentifyVoice, onSeek, reviewableClusterIds]);
  const onKeyDown = useCallback((e: React.KeyboardEvent<HTMLDivElement>) => {
    if (e.key !== "Enter") return;
    const row = findRowFromTarget(e.target, byId);
    if (row) onSeek(row.play_from_ms);
  }, [byId, onSeek]);
  const onContextMenu = useCallback((e: React.MouseEvent<HTMLDivElement>) => {
    const row = findRowFromTarget(e.target, byId);
    if (!row) return;
    e.preventDefault();
    setCtxMenu({ x: e.clientX, y: e.clientY, row });
  }, [byId]);

  return { ...hover, ctxMenu, closeContext: useCallback(() => setCtxMenu(null), []), onClick, onKeyDown, onContextMenu };
}
