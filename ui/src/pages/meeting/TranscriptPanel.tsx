import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AudioLines, Play, Search, Share2, UserCheck } from "lucide-react";
import type { TranscriptRow } from "../../api/types";
import { InlineError, Skeleton } from "../../components/Primitives";
import { buildTranscriptDisplayNames, speakerFilterKey, speakerFilterOptions, transcriptSpeakerLabel } from "../../lib/speakerNames";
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

function canIdentifyRow(row: TranscriptRow, reviewableClusterIds?: ReadonlySet<number>): boolean {
  if (row.cluster_id == null) return false;
  return reviewableClusterIds ? reviewableClusterIds.has(row.cluster_id) : row.channel !== "L";
}

const TranscriptRowView = React.memo(function TranscriptRowView({
  row, displayName, color, active, virtualIndex, focusable = true, identifiable = false,
}: {
  row: TranscriptRow; displayName?: string; color: string; active: boolean; virtualIndex?: number; focusable?: boolean; identifiable?: boolean;
}) {
  const unnamed = row.person_id == null;
  const shownName = displayName ?? row.display_name ?? row.name;
  const fullHint = shownName !== row.name ? row.name : undefined;
  const title = identifiable
    ? (unnamed ? "Clique para atribuir nome a esta voz" : (fullHint ? `${fullHint} — Clique para alterar ou reidentificar esta voz` : "Clique para alterar ou reidentificar esta voz"))
    : fullHint;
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
        <span
          data-speaker-action={identifiable ? "true" : undefined}
          title={title}
          className={`shrink-0 text-xs leading-4 font-semibold ${
            identifiable
              ? `${unnamed ? "text-[var(--warning)]" : "text-[var(--text)]"} hover:underline hover:text-[var(--accent)]`
              : "text-[var(--text)]"
          }`}
        >
          {shownName}
        </span>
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

function TranscriptFilterBar({
  query, speakerFilter, speakers, onQueryChange, onSpeakerChange,
}: {
  query: string; speakerFilter: string; speakers: { key: string; label: string }[];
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
        {speakers.map((s) => <option key={s.key} value={s.key}>{s.label}</option>)}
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
    bar.style.top = `${rowEl.offsetTop + 4}px`;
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

function useTranscriptDelegation(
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

function buildIndexById(rows: readonly TranscriptRow[]): Map<number, number> {
  const map = new Map<number, number>();
  for (let i = 0; i < rows.length; i++) map.set(rows[i].segment_id, i);
  return map;
}

function TranscriptHoverBar({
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

// Lista de transcrição virtualizada sem biblioteca externa, com hover único e delegação (F6.3, F6.7 F, F6.13, CP14)
export const TranscriptList = React.memo(function TranscriptList({
  rows, speakerColors, displayNames, durationMs, reviewableClusterIds, timeStore = playerTimeStore, onSeek, onEnroll, onShareClip, onIdentifyVoice,
}: {
  rows: TranscriptRow[]; speakerColors: Map<string, string>; displayNames?: ReadonlyMap<number, string>; durationMs?: number | null;
  reviewableClusterIds?: ReadonlySet<number>; timeStore?: PlayerTimeStore;
  onSeek: (tMs: number) => void; onEnroll: (draft: EnrollDraft) => void;
  onShareClip?: (draft: ClipDraft) => void; onIdentifyVoice?: (clusterId: number, openPicker: boolean) => void;
}) {
  const [listEl, setListEl] = useState<HTMLDivElement | null>(null);
  const del = useTranscriptDelegation(rows, durationMs, reviewableClusterIds, onSeek, onShareClip, onIdentifyVoice);
  const activeSegmentId = useActiveSegmentId(timeStore);
  const virt = useVirtualRows(rows, listEl);
  const indexById = useMemo(() => buildIndexById(rows), [rows]);
  const fallbackNames = useMemo(() => (displayNames ? null : buildTranscriptDisplayNames(rows)), [displayNames, rows]);
  const nameMap = displayNames ?? fallbackNames;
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
          key={row.segment_id} row={row} displayName={transcriptSpeakerLabel(row, nameMap)}
          color={speakerColors.get(row.name) ?? "var(--speaker-0)"}
          active={row.segment_id === activeSegmentId} virtualIndex={virt.virtualized ? virt.start + offset : undefined}
          identifiable={Boolean(onIdentifyVoice && canIdentifyRow(row, reviewableClusterIds))}
        />
      ))}
      {extraActive && (
        <div className="sr-only pointer-events-none" aria-hidden="true">
          <TranscriptRowView row={extraActive} displayName={transcriptSpeakerLabel(extraActive, nameMap)} color={speakerColors.get(extraActive.name) ?? "var(--speaker-0)"} active focusable={false} />
        </div>
      )}
      <TranscriptHoverBar
        barRef={del.hoverBarRef} identifyBtnRef={del.identifyBtnRef}
        showShare={Boolean(onShareClip)} showIdentify={Boolean(onIdentifyVoice)}
        onIdentify={del.triggerHoverIdentify} onShare={del.triggerHoverShare}
      />
      {del.ctxMenu && (
        <TranscriptContextMenu
          menu={del.ctxMenu} durationMs={durationMs}
          identifiable={Boolean(onIdentifyVoice && canIdentifyRow(del.ctxMenu.row, reviewableClusterIds))}
          onClose={del.closeContext} onSeek={onSeek} onEnroll={onEnroll} onShareClip={onShareClip} onIdentifyVoice={onIdentifyVoice}
        />
      )}
    </div>
  );
});

// Painel completo da aba Transcrição com filtro, skeleton e erro (F6.3, 1F.1, 1F.3, 1F.5, F6.13)
export function TranscriptPanel(props: {
  transcript: TranscriptRow[]; speakerColors: Map<string, string>; durationMs?: number | null;
  reviewableClusterIds?: ReadonlySet<number>;
  loading: boolean; error: Error | null; onRetry: () => void; onSeek: (tMs: number) => void;
  onEnroll: (draft: EnrollDraft) => void; onShareClip?: (draft: ClipDraft) => void;
  onIdentifyVoice?: (clusterId: number, openPicker: boolean) => void; timeStore?: PlayerTimeStore;
}) {
  const [trQuery, setTrQuery] = useState("");
  const [speakerFilter, setSpeakerFilter] = useState("");
  const displayNames = useMemo(() => buildTranscriptDisplayNames(props.transcript), [props.transcript]);
  const speakers = useMemo(() => speakerFilterOptions(props.transcript, displayNames), [props.transcript, displayNames]);
  const filtered = useMemo(() => {
    const q = trQuery.trim().toLowerCase();
    if (!q && !speakerFilter) return props.transcript;
    return props.transcript.filter((r) => (!speakerFilter || speakerFilterKey(r) === speakerFilter)
      && (!q || `${r.name} ${transcriptSpeakerLabel(r, displayNames)} ${r.text}`.toLowerCase().includes(q)));
  }, [speakerFilter, trQuery, props.transcript, displayNames]);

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
            rows={filtered} speakerColors={props.speakerColors} displayNames={displayNames} durationMs={props.durationMs}
            reviewableClusterIds={props.reviewableClusterIds}
            timeStore={props.timeStore ?? playerTimeStore} onSeek={props.onSeek}
            onEnroll={props.onEnroll} onShareClip={props.onShareClip} onIdentifyVoice={props.onIdentifyVoice}
          />
        )}
      </div>
    </div>
  );
}
