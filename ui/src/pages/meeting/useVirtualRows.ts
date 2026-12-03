import type React from "react";
import { useEffect, useRef, useState } from "react";

const VIRTUAL_THRESHOLD = 80;
const ESTIMATED_ROW_H = 56;
const OVERSCAN = 10;

interface VirtualRange {
  start: number;
  end: number;
}

export interface VirtualWindow {
  virtualized: boolean;
  start: number;
  end: number;
  rowHeight: number;
  paddingTop: number;
  paddingBottom: number;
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

function computeRange(total: number, scrollOffset: number, viewportH: number, rowH: number): VirtualRange {
  if (total <= VIRTUAL_THRESHOLD) return { start: 0, end: total };
  const safeH = Math.max(24, rowH);
  const start = Math.max(0, Math.floor(Math.max(0, scrollOffset) / safeH) - OVERSCAN);
  const end = Math.min(total, Math.ceil((Math.max(0, scrollOffset) + Math.max(200, viewportH)) / safeH) + OVERSCAN);
  return { start, end };
}

function readScrollMetrics(listEl: HTMLElement, scroller: HTMLElement | null): { offset: number; viewportH: number } {
  if (scroller) {
    const scRect = scroller.getBoundingClientRect();
    const listRect = listEl.getBoundingClientRect();
    const offset = Math.max(0, scRect.top - listRect.top);
    return { offset, viewportH: scroller.clientHeight || window.innerHeight || 800 };
  }
  const listRect = listEl.getBoundingClientRect();
  return { offset: Math.max(0, -listRect.top), viewportH: window.innerHeight || 800 };
}

function measureAverageRowHeight(listEl: HTMLElement, fallback: number): number {
  const rows = listEl.querySelectorAll<HTMLElement>("[data-virtual-row='true']");
  if (rows.length < 3) return fallback;
  let sum = 0;
  const count = Math.min(rows.length, 12);
  for (let i = 0; i < count; i++) sum += rows[i].offsetHeight + 4;
  const avg = Math.round(sum / count);
  return avg >= 32 && avg <= 240 ? avg : fallback;
}

function attachVirtualScroll(
  listEl: HTMLDivElement,
  total: number,
  rowHeightRef: React.RefObject<number>,
  setRange: React.Dispatch<React.SetStateAction<VirtualRange>>,
): () => void {
  const scroller = findScrollContainer(listEl);
  let raf = 0;

  const update = (measure: boolean) => {
    if (measure) rowHeightRef.current = measureAverageRowHeight(listEl, rowHeightRef.current);
    const { offset, viewportH } = readScrollMetrics(listEl, scroller);
    const next = computeRange(total, offset, viewportH, rowHeightRef.current);
    setRange((prev) => (prev.start === next.start && prev.end === next.end ? prev : next));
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

// Janela própria de virtualização sem biblioteca externa (F6.7 F, CP14, D-128)
export function useVirtualRows(total: number, listEl: HTMLDivElement | null): VirtualWindow {
  const virtualized = total > VIRTUAL_THRESHOLD;
  const rowHeightRef = useRef(ESTIMATED_ROW_H);
  const [range, setRange] = useState<VirtualRange>(() =>
    computeRange(total, 0, typeof window !== "undefined" ? window.innerHeight || 800 : 800, ESTIMATED_ROW_H),
  );

  useEffect(() => {
    if (!virtualized) {
      setRange((prev) => (prev.start === 0 && prev.end === total ? prev : { start: 0, end: total }));
      return;
    }
    if (!listEl) return;
    return attachVirtualScroll(listEl, total, rowHeightRef, setRange);
  }, [listEl, total, virtualized]);

  const rowHeight = rowHeightRef.current;
  const start = virtualized ? Math.min(range.start, total) : 0;
  const end = virtualized ? Math.min(range.end, total) : total;
  return {
    virtualized, start, end, rowHeight,
    paddingTop: virtualized ? start * rowHeight : 0,
    paddingBottom: virtualized ? Math.max(0, (total - end) * rowHeight) : 0,
  };
}
