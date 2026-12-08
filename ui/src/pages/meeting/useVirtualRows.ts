import type React from "react";
import { useEffect, useMemo, useRef, useState } from "react";

const VIRTUAL_THRESHOLD = 80;
const OVERSCAN = 10;

interface VirtualRange {
  start: number;
  end: number;
}

interface RowModel {
  heights: number[];
  prefix: Float64Array;
}

export interface VirtualWindow {
  virtualized: boolean;
  start: number;
  end: number;
  paddingTop: number;
  paddingBottom: number;
}

function estimateRowHeight(text: string, continued = false): number {
  const lines = Math.max(1, Math.ceil(Math.max(1, text.length) / 48));
  return Math.min(420, (continued ? 8 : 28) + lines * 20);
}

function buildRowModel(rows: readonly { text: string }[], continuedFlags?: readonly boolean[]): RowModel {
  const n = rows.length;
  const heights = new Array<number>(n);
  const prefix = new Float64Array(n + 1);
  let acc = 0;
  for (let i = 0; i < n; i++) {
    const h = estimateRowHeight(rows[i].text, Boolean(continuedFlags?.[i]));
    heights[i] = h;
    acc += h;
    prefix[i + 1] = acc;
  }
  return { heights, prefix };
}

function findIndexAtOffset(prefix: Float64Array, total: number, offset: number): number {
  if (total <= 0 || offset <= 0) return 0;
  let lo = 0;
  let hi = total - 1;
  while (lo < hi) {
    const mid = (lo + hi) >>> 1;
    if (prefix[mid + 1] <= offset) lo = mid + 1;
    else hi = mid;
  }
  return lo;
}

function computeRangeFromPrefix(prefix: Float64Array, total: number, offset: number, viewportH: number): VirtualRange {
  if (total <= VIRTUAL_THRESHOLD) return { start: 0, end: total };
  const clampedOffset = Math.max(0, offset);
  const safeVp = Math.max(200, viewportH);
  const firstVis = findIndexAtOffset(prefix, total, clampedOffset);
  const lastVis = findIndexAtOffset(prefix, total, clampedOffset + safeVp);
  const start = Math.max(0, firstVis - OVERSCAN);
  const end = clampedOffset + safeVp >= prefix[total] - 2 ? total : Math.min(total, lastVis + 1 + OVERSCAN);
  return { start, end };
}

function findScrollContainer(el: HTMLElement): HTMLElement | null {
  let cur = el.parentElement;
  while (cur && cur !== document.body && cur !== document.documentElement) {
    const ov = getComputedStyle(cur).overflowY;
    if (ov === "auto" || ov === "scroll") return cur;
    cur = cur.parentElement;
  }
  return null;
}

function readScrollMetrics(listEl: HTMLElement, scroller: HTMLElement | null): { offset: number; viewportH: number } {
  const listRect = listEl.getBoundingClientRect();
  if (scroller) {
    const scRect = scroller.getBoundingClientRect();
    return { offset: Math.max(0, scRect.top - listRect.top), viewportH: scroller.clientHeight || window.innerHeight || 800 };
  }
  return { offset: Math.max(0, -listRect.top), viewportH: window.innerHeight || 800 };
}

function syncMeasuredHeights(listEl: HTMLElement, scroller: HTMLElement | null, model: RowModel, firstVis: number): boolean {
  const nodes = listEl.querySelectorAll<HTMLElement>("[data-virtual-index]");
  let minChanged = model.heights.length;
  let deltaAbove = 0;
  for (let i = 0; i < nodes.length; i++) {
    const node = nodes[i];
    const idx = Number(node.dataset.virtualIndex);
    if (!Number.isInteger(idx) || idx < 0 || idx >= model.heights.length) continue;
    const measured = Math.round(node.offsetHeight);
    if (measured < 16 || Math.abs(measured - model.heights[idx]) < 1) continue;
    if (idx < firstVis) deltaAbove += measured - model.heights[idx];
    model.heights[idx] = measured;
    if (idx < minChanged) minChanged = idx;
  }
  if (minChanged >= model.heights.length) return false;
  let acc = model.prefix[minChanged];
  for (let i = minChanged; i < model.heights.length; i++) {
    acc += model.heights[i];
    model.prefix[i + 1] = acc;
  }
  if (deltaAbove !== 0 && scroller && scroller.scrollTop > 0) scroller.scrollTop += deltaAbove;
  return true;
}

function attachVirtualScroll(
  listEl: HTMLDivElement,
  total: number,
  model: RowModel,
  setRange: React.Dispatch<React.SetStateAction<VirtualRange>>,
  bumpLayout: () => void,
): () => void {
  const scroller = findScrollContainer(listEl);
  let raf = 0;

  const update = (measure: boolean) => {
    const metrics = readScrollMetrics(listEl, scroller);
    const firstVis = findIndexAtOffset(model.prefix, total, metrics.offset);
    const changed = measure && syncMeasuredHeights(listEl, scroller, model, firstVis);
    const post = changed ? readScrollMetrics(listEl, scroller) : metrics;
    const next = computeRangeFromPrefix(model.prefix, total, post.offset, post.viewportH);
    setRange((prev) => (prev.start === next.start && prev.end === next.end ? prev : next));
    if (changed) bumpLayout();
  };

  const onScroll = () => {
    if (raf) return;
    raf = window.requestAnimationFrame(() => { raf = 0; update(true); });
  };

  update(false);
  const target: EventTarget = scroller ?? window;
  target.addEventListener("scroll", onScroll, { passive: true });
  window.addEventListener("resize", onScroll, { passive: true });
  return () => {
    if (raf) window.cancelAnimationFrame(raf);
    target.removeEventListener("scroll", onScroll);
    window.removeEventListener("resize", onScroll);
  };
}

// Janela própria com alturas por índice, prefix-sum e busca binária O(log n), sem biblioteca externa (F6.7 F, F6.14, CP14)
export function useVirtualRows(
  rows: readonly { text: string }[],
  listEl: HTMLDivElement | null,
  continuedFlags?: readonly boolean[],
): VirtualWindow {
  const total = rows.length;
  const virtualized = total > VIRTUAL_THRESHOLD;
  const model = useMemo(() => buildRowModel(rows, continuedFlags), [rows, continuedFlags]);
  const [, setLayoutTick] = useState(0);
  const bumpRef = useRef(() => setLayoutTick((n) => n + 1));
  const [range, setRange] = useState<VirtualRange>(() =>
    computeRangeFromPrefix(model.prefix, total, 0, typeof window !== "undefined" ? window.innerHeight || 800 : 800),
  );

  useEffect(() => {
    if (!virtualized) {
      setRange((prev) => (prev.start === 0 && prev.end === total ? prev : { start: 0, end: total }));
      return;
    }
    if (!listEl) return;
    return attachVirtualScroll(listEl, total, model, setRange, bumpRef.current);
  }, [listEl, model, total, virtualized]);

  const start = virtualized ? Math.min(range.start, total) : 0;
  const end = virtualized ? Math.min(range.end, total) : total;
  return {
    virtualized, start, end,
    paddingTop: virtualized ? model.prefix[start] : 0,
    paddingBottom: virtualized ? Math.max(0, model.prefix[total] - model.prefix[end]) : 0,
  };
}
