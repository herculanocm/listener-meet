import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AudioLines, Play, Search, Share2 } from "lucide-react";
import type { TranscriptRow } from "../../api/types";
import { InlineError, Skeleton } from "../../components/Primitives";
import { playerTimeStore, type PlayerTimeStore, useActiveSegmentId, useIsSegmentActive } from "./playerTimeStore";
import { useVirtualRows } from "./useVirtualRows";

export interface EnrollDraft {
  startSec: number;
  endSec: number;
  channel: "R" | "L";
}

export interface ClipDraft {
  startSec: number;
  endSec: number;
}

interface ContextMenuState {
  x: number;
  y: number;
  row: TranscriptRow;
}

function buildEnrollDraft(row: TranscriptRow): EnrollDraft {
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

const ROW_VISIBILITY_STYLE: React.CSSProperties = {
  contentVisibility: "auto",
  containIntrinsicSize: "auto 48px",
  contain: "layout style",
};

const TranscriptRowView = React.memo(function TranscriptRowView({
  row, color, active, virtualIndex, focusable = true,
}: {
  row: TranscriptRow; color: string; active: boolean; virtualIndex?: number; focusable?: boolean;
}) {
  return (
    <div
      role="button" tabIndex={focusable ? 0 : -1} data-segment-id={row.segment_id} data-active={active ? "true" : "false"}
      data-virtual-index={virtualIndex} style={ROW_VISIBILITY_STYLE}
      className={`block w-full rounded-[4px] border-l-2 px-2.5 py-1.5 text-left cursor-pointer ${
        active ? "border-[var(--accent)] bg-[var(--bg-selected)]" : "border-transparent hover:bg-[var(--bg-hover)]"
      }`}
    >
      <div className="flex items-center gap-1.5">
        <span className="h-2 w-2 shrink-0 rounded-full" style={{ background: color }} />
        <span className="shrink-0 text-xs leading-4 font-semibold text-[var(--text)]">{row.name}</span>
        {row.role && <span className="min-w-0 truncate text-xs leading-4 text-[var(--text-muted)]">· {row.role}</span>}
        <span className="ml-auto shrink-0 font-mono text-xs leading-4 text-[var(--text-muted)] tabular-nums">{row.stamp}</span>
      </div>
      <p className="m-0 mt-0.5 text-sm leading-5 text-[var(--text-secondary)]">{row.text}</p>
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

function TranscriptContextMenu({
  menu, durationMs, onClose, onSeek, onEnroll, onShareClip,
}: {
  menu: ContextMenuState; durationMs?: number | null; onClose: () => void; onSeek: (tMs: number) => void;
  onEnroll: (draft: EnrollDraft) => void; onShareClip?: (draft: ClipDraft) => void;
}) {
  useContextDismiss(onClose);
  const left = Math.min(menu.x, Math.max(8, window.innerWidth - 236));
  const top = Math.min(menu.y, Math.max(8, window.innerHeight - 136));
  const itemCls = "flex w-full items-center gap-2 rounded-[4px] px-2.5 py-1.5 text-xs leading-4 text-[var(--text)] hover:bg-[var(--bg-hover)] cursor-pointer";
  return (
    <div
      role="menu" onMouseDown={(e) => e.stopPropagation()} style={{ left, top }}
      className="fixed z-40 w-56 rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-elevated)] p-1 shadow-[var(--shadow-md)]"
    >
      {onShareClip && (
        <button type="button" role="menuitem" data-testid="transcript-share-clip" onClick={() => { onShareClip(buildClipDraft(menu.row, durationMs)); onClose(); }} className={itemCls}>
          <Share2 className="h-3.5 w-3.5" /> Compartilhar / recortar trecho…
        </button>
      )}
      <button type="button" role="menuitem" onClick={() => { onEnroll(buildEnrollDraft(menu.row)); onClose(); }} className={itemCls}>
        <AudioLines className="h-3.5 w-3.5" /> Cadastrar voz deste trecho
      </button>
      <button type="button" role="menuitem" onClick={() => { onSeek(menu.row.play_from_ms); onClose(); }} className={itemCls}>
        <Play className="h-3.5 w-3.5" /> Tocar a partir de [{menu.row.stamp}]
      </button>
    </div>
  );
}

function TranscriptFilterBar({
  query, speakerFilter, speakers, onQueryChange, onSpeakerChange,
}: {
  query: string; speakerFilter: string; speakers: string[];
  onQueryChange: (q: string) => void; onSpeakerChange: (s: string) => void;
}) {
  return (
    <div className="flex items-center gap-2 border-b border-[var(--border)] px-4 py-2">
      <div className="relative min-w-0 flex-1">
        <Search className="pointer-events-none absolute left-2.5 top-2 h-4 w-4 text-[var(--text-muted)]" />
        <input
          value={query} onChange={(e) => onQueryChange(e.target.value)} placeholder="Filtrar falas…"
          className="h-8 w-full rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-surface)] pl-8 pr-2 text-xs leading-4 text-[var(--text)]"
        />
      </div>
      <select
        value={speakerFilter} onChange={(e) => onSpeakerChange(e.target.value)} aria-label="Filtrar por falante"
        className="h-8 max-w-44 rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-surface)] px-2 text-xs leading-4 text-[var(--text)]"
      >
        <option value="">Todos os falantes</option>
        {speakers.map((s) => <option key={s} value={s}>{s}</option>)}
      </select>
    </div>
  );
}

function findRowFromTarget(target: EventTarget | null, byId: Map<number, TranscriptRow>): TranscriptRow | undefined {
  const el = (target as HTMLElement | null)?.closest<HTMLElement>("[data-segment-id]");
  return el ? byId.get(Number(el.dataset.segmentId)) : undefined;
}

function useTranscriptHoverBar(
  byId: Map<number, TranscriptRow>, durationMs: number | null | undefined,
  onEnroll: (draft: EnrollDraft) => void, onShareClip?: (draft: ClipDraft) => void,
) {
  const hoveredIdRef = useRef<number | null>(null);
  const hoverBarRef = useRef<HTMLDivElement | null>(null);

  const onMouseOver = useCallback((e: React.MouseEvent<HTMLDivElement>) => {
    const rowEl = (e.target as HTMLElement).closest<HTMLElement>("[data-segment-id]");
    const bar = hoverBarRef.current;
    if (!rowEl || !bar) return;
    hoveredIdRef.current = Number(rowEl.dataset.segmentId);
    bar.style.top = `${rowEl.offsetTop + 4}px`;
    bar.style.display = "inline-flex";
  }, []);
  const onMouseLeave = useCallback(() => {
    hoveredIdRef.current = null;
    if (hoverBarRef.current) hoverBarRef.current.style.display = "none";
  }, []);
  const triggerHoverEnroll = useCallback((e: React.MouseEvent) => {
    e.stopPropagation();
    const row = hoveredIdRef.current != null ? byId.get(hoveredIdRef.current) : undefined;
    if (row) onEnroll(buildEnrollDraft(row));
  }, [byId, onEnroll]);
  const triggerHoverShare = useCallback((e: React.MouseEvent) => {
    e.stopPropagation();
    const row = hoveredIdRef.current != null ? byId.get(hoveredIdRef.current) : undefined;
    if (row && onShareClip) onShareClip(buildClipDraft(row, durationMs));
  }, [byId, durationMs, onShareClip]);

  return { hoverBarRef, onMouseOver, onMouseLeave, triggerHoverEnroll, triggerHoverShare };
}

function useTranscriptDelegation(
  rows: TranscriptRow[], durationMs: number | null | undefined, onSeek: (tMs: number) => void,
  onEnroll: (draft: EnrollDraft) => void, onShareClip?: (draft: ClipDraft) => void,
) {
  const [ctxMenu, setCtxMenu] = useState<ContextMenuState | null>(null);
  const byId = useMemo(() => new Map(rows.map((r) => [r.segment_id, r])), [rows]);
  const hover = useTranscriptHoverBar(byId, durationMs, onEnroll, onShareClip);

  const onClick = useCallback((e: React.MouseEvent<HTMLDivElement>) => {
    const row = findRowFromTarget(e.target, byId);
    if (row) onSeek(row.play_from_ms);
  }, [byId, onSeek]);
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

function buildIndexById(rows: readonly TranscriptRow[]): Map<number, number> {
  const map = new Map<number, number>();
  for (let i = 0; i < rows.length; i++) map.set(rows[i].segment_id, i);
  return map;
}

function TranscriptHoverBar({
  barRef, showShare, onEnroll, onShare,
}: {
  barRef: React.RefObject<HTMLDivElement | null>; showShare: boolean;
  onEnroll: (e: React.MouseEvent) => void; onShare: (e: React.MouseEvent) => void;
}) {
  const cls = "rounded-[4px] bg-[var(--bg-elevated)] px-1.5 py-0.5 text-xs leading-4 font-medium text-[var(--accent)] shadow-[var(--shadow-sm)] hover:bg-[var(--accent-soft)] cursor-pointer";
  return (
    <div ref={barRef} style={{ display: "none" }} className="absolute right-14 z-10 items-center gap-1">
      {showShare && (
        <button type="button" data-testid="transcript-hover-share" onClick={onShare} title="Compartilhar ou recortar este trecho" className={cls}>
          Compartilhar
        </button>
      )}
      <button type="button" onClick={onEnroll} title="Cadastrar voz deste trecho livre" className={cls}>
        Cadastrar voz
      </button>
    </div>
  );
}

// Lista de transcrição virtualizada sem biblioteca externa, com hover único e delegação (F6.3, F6.7 F, F6.13, CP14)
export const TranscriptList = React.memo(function TranscriptList({
  rows, speakerColors, durationMs, timeStore = playerTimeStore, onSeek, onEnroll, onShareClip,
}: {
  rows: TranscriptRow[]; speakerColors: Map<string, string>; durationMs?: number | null; timeStore?: PlayerTimeStore;
  onSeek: (tMs: number) => void; onEnroll: (draft: EnrollDraft) => void; onShareClip?: (draft: ClipDraft) => void;
}) {
  const [listEl, setListEl] = useState<HTMLDivElement | null>(null);
  const del = useTranscriptDelegation(rows, durationMs, onSeek, onEnroll, onShareClip);
  const activeSegmentId = useActiveSegmentId(timeStore);
  const virt = useVirtualRows(rows, listEl);
  const indexById = useMemo(() => buildIndexById(rows), [rows]);
  useEffect(() => { timeStore.setSegments(rows); }, [rows, timeStore]);

  if (rows.length === 0) {
    return <p className="p-4 text-center text-xs leading-4 text-[var(--text-muted)]">Nenhuma fala encontrada.</p>;
  }
  const visibleRows = virt.virtualized ? rows.slice(virt.start, virt.end) : rows;
  const activeIdx = activeSegmentId != null ? (indexById.get(activeSegmentId) ?? -1) : -1;
  const extraActive = virt.virtualized && activeIdx >= 0 && (activeIdx < virt.start || activeIdx >= virt.end) ? rows[activeIdx] : null;
  const padStyle = virt.virtualized ? { paddingTop: virt.paddingTop, paddingBottom: virt.paddingBottom } : undefined;

  return (
    <div
      ref={setListEl} style={padStyle} className="relative space-y-1"
      onMouseOver={del.onMouseOver} onMouseLeave={del.onMouseLeave}
      onClick={del.onClick} onKeyDown={del.onKeyDown} onContextMenu={del.onContextMenu}
    >
      {visibleRows.map((row, offset) => (
        <TranscriptRowView
          key={row.segment_id} row={row} color={speakerColors.get(row.name) ?? "var(--speaker-0)"}
          active={row.segment_id === activeSegmentId} virtualIndex={virt.virtualized ? virt.start + offset : undefined}
        />
      ))}
      {extraActive && (
        <div className="sr-only pointer-events-none" aria-hidden="true">
          <TranscriptRowView row={extraActive} color={speakerColors.get(extraActive.name) ?? "var(--speaker-0)"} active focusable={false} />
        </div>
      )}
      <TranscriptHoverBar barRef={del.hoverBarRef} showShare={Boolean(onShareClip)} onEnroll={del.triggerHoverEnroll} onShare={del.triggerHoverShare} />
      {del.ctxMenu && (
        <TranscriptContextMenu
          menu={del.ctxMenu} durationMs={durationMs} onClose={del.closeContext}
          onSeek={onSeek} onEnroll={onEnroll} onShareClip={onShareClip}
        />
      )}
    </div>
  );
});

// Painel completo da aba Transcrição com filtro, skeleton e erro (F6.3, 1F.1, 1F.3, 1F.5, F6.13)
export function TranscriptPanel(props: {
  transcript: TranscriptRow[]; speakerColors: Map<string, string>; durationMs?: number | null;
  loading: boolean; error: Error | null; onRetry: () => void; onSeek: (tMs: number) => void;
  onEnroll: (draft: EnrollDraft) => void; onShareClip?: (draft: ClipDraft) => void; timeStore?: PlayerTimeStore;
}) {
  const [trQuery, setTrQuery] = useState("");
  const [speakerFilter, setSpeakerFilter] = useState("");
  const speakers = useMemo(() => Array.from(new Set(props.transcript.map((r) => r.name))), [props.transcript]);
  const filtered = useMemo(() => {
    const q = trQuery.trim().toLowerCase();
    if (!q && !speakerFilter) return props.transcript;
    return props.transcript.filter((r) => (!speakerFilter || r.name === speakerFilter) && (!q || `${r.name} ${r.text}`.toLowerCase().includes(q)));
  }, [speakerFilter, trQuery, props.transcript]);

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <TranscriptFilterBar query={trQuery} speakerFilter={speakerFilter} speakers={speakers} onQueryChange={setTrQuery} onSpeakerChange={setSpeakerFilter} />
      <div className="min-h-0 flex-1 overflow-y-auto p-3">
        {props.loading && props.transcript.length === 0 ? (
          <Skeleton lines={6} />
        ) : props.error && props.transcript.length === 0 ? (
          <InlineError message={props.error.message || "Falha ao carregar transcrição."} onRetry={props.onRetry} />
        ) : (
          <TranscriptList
            rows={filtered} speakerColors={props.speakerColors} durationMs={props.durationMs}
            timeStore={props.timeStore ?? playerTimeStore} onSeek={props.onSeek}
            onEnroll={props.onEnroll} onShareClip={props.onShareClip}
          />
        )}
      </div>
    </div>
  );
}
