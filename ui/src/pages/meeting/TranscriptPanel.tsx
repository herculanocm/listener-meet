import React, { useEffect, useMemo, useState } from "react";
import { Search } from "lucide-react";
import type { TranscriptRow } from "../../api/types";
import { InlineError, Skeleton } from "../../components/Primitives";
import {
  buildTranscriptDisplayNames,
  computeContinuedFlags,
  resolveSpeakerColor,
  speakerFilterKey,
  speakerFilterOptions,
  transcriptSpeakerLabel,
} from "../../lib/speakerNames";
import { playerTimeStore, type PlayerTimeStore, useActiveSegmentId } from "./playerTimeStore";
import {
  canIdentifyRow,
  type ClipDraft,
  type ContextMenuState,
  type EnrollDraft,
  TranscriptContextMenu,
  TranscriptHoverBar,
  TranscriptRowView,
  useTranscriptDelegation,
} from "./TranscriptRows";
import { useVirtualRows } from "./useVirtualRows";

export { buildClipDraft, TranscriptRowItem, type ClipDraft, type EnrollDraft } from "./TranscriptRows";

interface TranscriptListProps {
  rows: TranscriptRow[];
  speakerColors: Map<string, string>;
  displayNames?: ReadonlyMap<number, string>;
  durationMs?: number | null;
  reviewableClusterIds?: ReadonlySet<number>;
  timeStore?: PlayerTimeStore;
  onSeek: (tMs: number) => void;
  onEnroll: (draft: EnrollDraft) => void;
  onShareClip?: (draft: ClipDraft) => void;
  onIdentifyVoice?: (clusterId: number, openPicker: boolean) => void;
}

interface TranscriptPanelProps {
  transcript: TranscriptRow[];
  speakerColors: Map<string, string>;
  durationMs?: number | null;
  reviewableClusterIds?: ReadonlySet<number>;
  loading: boolean;
  error: Error | null;
  onRetry: () => void;
  onSeek: (tMs: number) => void;
  onEnroll: (draft: EnrollDraft) => void;
  onShareClip?: (draft: ClipDraft) => void;
  onIdentifyVoice?: (clusterId: number, openPicker: boolean) => void;
  timeStore?: PlayerTimeStore;
}

function buildIndexById(rows: readonly TranscriptRow[]): Map<number, number> {
  const map = new Map<number, number>();
  for (let i = 0; i < rows.length; i++) map.set(rows[i].segment_id, i);
  return map;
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

function TranscriptListOverlays(props: {
  hoverBarRef: React.RefObject<HTMLDivElement | null>;
  identifyBtnRef: React.RefObject<HTMLButtonElement | null>;
  ctxMenu: ContextMenuState | null;
  durationMs?: number | null;
  reviewableClusterIds?: ReadonlySet<number>;
  onIdentifyHover: (e: React.MouseEvent) => void;
  onShareHover: (e: React.MouseEvent) => void;
  onCloseContext: () => void;
  onSeek: (tMs: number) => void;
  onEnroll: (draft: EnrollDraft) => void;
  onShareClip?: (draft: ClipDraft) => void;
  onIdentifyVoice?: (clusterId: number, openPicker: boolean) => void;
}) {
  return (
    <>
      <TranscriptHoverBar
        barRef={props.hoverBarRef} identifyBtnRef={props.identifyBtnRef}
        showShare={Boolean(props.onShareClip)} showIdentify={Boolean(props.onIdentifyVoice)}
        onIdentify={props.onIdentifyHover} onShare={props.onShareHover}
      />
      {props.ctxMenu && (
        <TranscriptContextMenu
          menu={props.ctxMenu} durationMs={props.durationMs}
          identifiable={Boolean(props.onIdentifyVoice && canIdentifyRow(props.ctxMenu.row, props.reviewableClusterIds))}
          onClose={props.onCloseContext} onSeek={props.onSeek} onEnroll={props.onEnroll}
          onShareClip={props.onShareClip} onIdentifyVoice={props.onIdentifyVoice}
        />
      )}
    </>
  );
}

function useTranscriptListState(
  rows: TranscriptRow[],
  displayNames: ReadonlyMap<number, string> | undefined,
  timeStore: PlayerTimeStore,
) {
  const continuedFlags = useMemo(() => computeContinuedFlags(rows), [rows]);
  const indexById = useMemo(() => buildIndexById(rows), [rows]);
  const fallbackNames = useMemo(() => (displayNames ? null : buildTranscriptDisplayNames(rows)), [displayNames, rows]);
  useEffect(() => { timeStore.setSegments(rows); }, [rows, timeStore]);
  return { continuedFlags, indexById, nameMap: displayNames ?? fallbackNames };
}

function ExtraActiveRow({
  row, nameMap, speakerColors, continued,
}: {
  row: TranscriptRow; nameMap: ReadonlyMap<number, string> | null;
  speakerColors: Map<string, string>; continued: boolean;
}) {
  return (
    <div className="sr-only pointer-events-none" aria-hidden="true">
      <TranscriptRowView
        row={row} displayName={transcriptSpeakerLabel(row, nameMap)}
        color={resolveSpeakerColor(speakerColors, row.person_id, row.name)}
        active continued={continued} focusable={false}
      />
    </div>
  );
}

// Lista de transcrição virtualizada sem biblioteca externa, com agrupamento, hover único e delegação (F6.3, F6.7 F, F6.13, F6.14, CP14)
export const TranscriptList = React.memo(function TranscriptList(props: TranscriptListProps) {
  const {
    rows, speakerColors, displayNames, durationMs, reviewableClusterIds,
    timeStore = playerTimeStore, onSeek, onEnroll, onShareClip, onIdentifyVoice,
  } = props;
  const [listEl, setListEl] = useState<HTMLDivElement | null>(null);
  const del = useTranscriptDelegation(rows, durationMs, reviewableClusterIds, onSeek, onShareClip, onIdentifyVoice);
  const activeSegmentId = useActiveSegmentId(timeStore);
  const { continuedFlags, indexById, nameMap } = useTranscriptListState(rows, displayNames, timeStore);
  const virt = useVirtualRows(rows, listEl, continuedFlags);

  if (rows.length === 0) {
    return <p className="p-4 text-center text-xs leading-4 text-[var(--text-muted)]">Nenhuma fala encontrada.</p>;
  }
  const visibleRows = virt.virtualized ? rows.slice(virt.start, virt.end) : rows;
  const activeIdx = activeSegmentId != null ? (indexById.get(activeSegmentId) ?? -1) : -1;
  const extraActive = virt.virtualized && activeIdx >= 0 && (activeIdx < virt.start || activeIdx >= virt.end) ? rows[activeIdx] : null;
  const padStyle = virt.virtualized ? { paddingTop: virt.paddingTop, paddingBottom: virt.paddingBottom } : undefined;

  return (
    <div
      ref={setListEl} style={padStyle} className="relative"
      onMouseOver={del.onMouseOver} onMouseLeave={del.onMouseLeave}
      onClick={del.onClick} onKeyDown={del.onKeyDown} onContextMenu={del.onContextMenu}
    >
      {visibleRows.map((row, offset) => {
        const globalIdx = virt.virtualized ? virt.start + offset : offset;
        return (
          <TranscriptRowView
            key={row.segment_id} row={row} displayName={transcriptSpeakerLabel(row, nameMap)}
            color={resolveSpeakerColor(speakerColors, row.person_id, row.name)}
            active={row.segment_id === activeSegmentId} continued={continuedFlags[globalIdx]}
            virtualIndex={virt.virtualized ? globalIdx : undefined}
            identifiable={Boolean(onIdentifyVoice && canIdentifyRow(row, reviewableClusterIds))}
          />
        );
      })}
      {extraActive && <ExtraActiveRow row={extraActive} nameMap={nameMap} speakerColors={speakerColors} continued={continuedFlags[activeIdx]} />}
      <TranscriptListOverlays
        hoverBarRef={del.hoverBarRef} identifyBtnRef={del.identifyBtnRef} ctxMenu={del.ctxMenu}
        durationMs={durationMs} reviewableClusterIds={reviewableClusterIds}
        onIdentifyHover={del.triggerHoverIdentify} onShareHover={del.triggerHoverShare}
        onCloseContext={del.closeContext} onSeek={onSeek} onEnroll={onEnroll}
        onShareClip={onShareClip} onIdentifyVoice={onIdentifyVoice}
      />
    </div>
  );
});

// Painel completo da aba Transcrição com filtro, skeleton e erro (F6.3, 1F.1, 1F.3, 1F.5, F6.13, F6.14)
export function TranscriptPanel(props: TranscriptPanelProps) {
  const [trQuery, setTrQuery] = useState("");
  const [speakerFilter, setSpeakerFilter] = useState("");
  const displayNames = useMemo(() => buildTranscriptDisplayNames(props.transcript), [props.transcript]);
  const speakers = useMemo(() => speakerFilterOptions(props.transcript, displayNames), [props.transcript, displayNames]);
  const hasSelectedSpeaker = Boolean(speakerFilter && speakers.some((s) => s.key === speakerFilter));
  const effectiveSpeakerFilter = hasSelectedSpeaker ? speakerFilter : "";

  useEffect(() => {
    if (speakerFilter && (!props.loading || props.transcript.length > 0) && !hasSelectedSpeaker) {
      setSpeakerFilter("");
    }
  }, [hasSelectedSpeaker, props.loading, props.transcript.length, speakerFilter]);

  const filtered = useMemo(() => {
    const q = trQuery.trim().toLowerCase();
    if (!q && !effectiveSpeakerFilter) return props.transcript;
    return props.transcript.filter((r) => (!effectiveSpeakerFilter || speakerFilterKey(r) === effectiveSpeakerFilter)
      && (!q || `${r.name} ${transcriptSpeakerLabel(r, displayNames)} ${r.text}`.toLowerCase().includes(q)));
  }, [effectiveSpeakerFilter, trQuery, props.transcript, displayNames]);

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <TranscriptFilterBar
        query={trQuery} speakerFilter={effectiveSpeakerFilter} speakers={speakers}
        onQueryChange={setTrQuery} onSpeakerChange={setSpeakerFilter}
      />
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
