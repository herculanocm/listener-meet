import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { MeetingItem } from "../../api/types";
import { isTypingTarget } from "../../lib/keyboard";

export function isMeetingSelectable(m: MeetingItem, activeRecordingId: number | null): boolean {
  return m.status !== "gravando" && m.status !== "pausada" && m.id !== activeRecordingId;
}

function applyRangeToggle(
  prev: Set<number>, id: number, shiftKey: boolean, anchorId: number | null,
  selectableIds: number[], selectableSet: Set<number>,
): Set<number> {
  const next = new Set(prev);
  if (shiftKey && anchorId !== null && selectableSet.has(anchorId)) {
    const a = selectableIds.indexOf(anchorId);
    const b = selectableIds.indexOf(id);
    if (a !== -1 && b !== -1) {
      const [lo, hi] = a <= b ? [a, b] : [b, a];
      for (let i = lo; i <= hi; i += 1) next.add(selectableIds[i]);
      return next;
    }
  }
  if (next.has(id)) next.delete(id);
  else next.add(id);
  return next;
}

function useSelectionShortcuts(active: boolean, clearSelection: () => void, onDelete: () => void): void {
  const cbRef = useRef(onDelete);
  cbRef.current = onDelete;
  useEffect(() => {
    if (!active) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (isTypingTarget(e.target)) return;
      if (e.key === "Escape") { e.preventDefault(); clearSelection(); }
      else if (e.key === "Delete") { e.preventDefault(); cbRef.current(); }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [active, clearSelection]);
}

function usePruneSelection(
  hasQuery: boolean,
  selectableSet: Set<number>,
  setSelectedIds: React.Dispatch<React.SetStateAction<Set<number>>>,
  anchorIdRef: React.MutableRefObject<number | null>,
): void {
  useEffect(() => {
    if (hasQuery) {
      setSelectedIds((prev) => (prev.size === 0 ? prev : new Set()));
      anchorIdRef.current = null;
      return;
    }
    setSelectedIds((prev) => {
      if (prev.size === 0) return prev;
      const next = new Set(Array.from(prev).filter((id) => selectableSet.has(id)));
      return next.size === prev.size ? prev : next;
    });
  }, [anchorIdRef, hasQuery, selectableSet, setSelectedIds]);
}

// Estado de seleção múltipla com Shift+Clique, poda em filtros e atalhos Esc/Delete (F6.15, U-231, CP3)
export function useMeetingsSelection(
  visibleMeetings: MeetingItem[],
  activeRecordingId: number | null,
  hasQuery: boolean,
  modalOpen: boolean,
  onRequestDeleteSelected: () => void,
) {
  const [selectedIds, setSelectedIds] = useState<Set<number>>(() => new Set());
  const anchorIdRef = useRef<number | null>(null);
  const selectableIds = useMemo(
    () => visibleMeetings.filter((m) => isMeetingSelectable(m, activeRecordingId)).map((m) => m.id),
    [visibleMeetings, activeRecordingId],
  );
  const selectableSet = useMemo(() => new Set(selectableIds), [selectableIds]);
  usePruneSelection(hasQuery, selectableSet, setSelectedIds, anchorIdRef);

  const clearSelection = useCallback(() => {
    setSelectedIds((prev) => (prev.size === 0 ? prev : new Set()));
    anchorIdRef.current = null;
  }, []);
  const toggleSelectAll = useCallback(() => {
    setSelectedIds((prev) => (selectableIds.length > 0 && prev.size === selectableIds.length ? new Set() : new Set(selectableIds)));
  }, [selectableIds]);
  const toggleOne = useCallback((id: number, shiftKey: boolean) => {
    if (!selectableSet.has(id)) return;
    setSelectedIds((prev) => applyRangeToggle(prev, id, shiftKey, anchorIdRef.current, selectableIds, selectableSet));
    anchorIdRef.current = id;
  }, [selectableIds, selectableSet]);
  const retainFailedIds = useCallback((failedIds: number[]) => {
    const allowed = failedIds.filter((id) => selectableSet.has(id));
    setSelectedIds(new Set(allowed));
    anchorIdRef.current = allowed[0] ?? null;
  }, [selectableSet]);

  useSelectionShortcuts(selectedIds.size > 0 && !modalOpen && !hasQuery, clearSelection, onRequestDeleteSelected);
  const selectedMeetings = useMemo(() => visibleMeetings.filter((m) => selectedIds.has(m.id)), [visibleMeetings, selectedIds]);

  return {
    selectedIds, selectedMeetings, selectableCount: selectableIds.length,
    allSelected: selectableIds.length > 0 && selectedIds.size === selectableIds.length,
    partiallySelected: selectedIds.size > 0 && selectedIds.size < selectableIds.length,
    toggleOne, toggleSelectAll, clearSelection, retainFailedIds,
  };
}
