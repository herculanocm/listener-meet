import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Images, RotateCw } from "lucide-react";
import { api, authMediaUrl } from "../../api/client";
import type { ScreenChapterItem, ScreenChaptersResponse } from "../../api/types";
import { Button } from "../../components/Primitives";
import { formatActionError, isAbortError } from "../../lib/actionError";
import { formatStamp } from "../../lib/format";
import type { PlayerTimeStore } from "./playerTimeStore";

const CHAPTERS_TIMEOUT_MS = 120_000;

// Índice do último capítulo cujo `t_ms <= currentMs` (F6.9, U-226)
export function findActiveChapter(chapters: readonly ScreenChapterItem[], currentMs: number): number {
  if (chapters.length === 0 || !Number.isFinite(currentMs) || currentMs < 0) return -1;
  let active = -1;
  for (let i = 0; i < chapters.length; i++) {
    if (chapters[i].t_ms <= currentMs) active = i;
    else break;
  }
  return active;
}

interface ChapterEntry {
  item: ScreenChapterItem;
  thumbUrl: string;
}

function useScreenChapters(meetingId: number, urlNonce: number) {
  const [entries, setEntries] = useState<ChapterEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [retryTick, setRetryTick] = useState(0);
  const acRef = useRef<AbortController | null>(null);
  const prevMeetingRef = useRef<number>(meetingId);

  const reload = useCallback(() => setRetryTick((n) => n + 1), []);

  useEffect(() => {
    acRef.current?.abort();
    const ac = new AbortController();
    acRef.current = ac;
    if (prevMeetingRef.current !== meetingId) {
      prevMeetingRef.current = meetingId;
      setEntries([]);
    }
    setLoading(true);
    setError(null);
    api.get<ScreenChaptersResponse>(`/api/meetings/${meetingId}/screen/chapters`, {
      signal: ac.signal,
      timeoutMs: CHAPTERS_TIMEOUT_MS,
    })
      .then(async (res) => {
        if (ac.signal.aborted) return;
        const list = res.chapters || [];
        const urls = await Promise.all(
          list.map((ch) => authMediaUrl(`/api/meetings/${meetingId}/screen/chapters/${ch.idx}/thumb?v=${urlNonce}`)),
        );
        if (ac.signal.aborted) return;
        setEntries(list.map((item, i) => ({ item, thumbUrl: urls[i] })));
        setLoading(false);
      })
      .catch((err) => {
        if (ac.signal.aborted || isAbortError(err)) return;
        setError(formatActionError("carregar os capítulos da tela", err));
        setLoading(false);
      });
    return () => ac.abort();
  }, [meetingId, urlNonce, retryTick]);

  return { entries, loading, error, reload };
}

function useActiveChapterIndex(chapters: readonly ScreenChapterItem[], timeStore: PlayerTimeStore): number {
  const [activeIdx, setActiveIdx] = useState(() => findActiveChapter(chapters, timeStore.get().currentMs));

  useEffect(() => {
    const sync = () => {
      const next = findActiveChapter(chapters, timeStore.get().currentMs);
      setActiveIdx((prev) => (prev === next ? prev : next));
    };
    sync();
    return timeStore.subscribe(sync);
  }, [chapters, timeStore]);

  return activeIdx;
}

function ChapterThumbButton({
  item, thumbUrl, active, onSeek,
}: {
  item: ScreenChapterItem; thumbUrl: string; active: boolean; onSeek: (tMs: number) => void;
}) {
  return (
    <button
      type="button"
      data-testid={`screen-chapter-${item.idx}`}
      aria-current={active ? "true" : undefined}
      onClick={() => onSeek(item.t_ms)}
      className={`group relative w-28 shrink-0 overflow-hidden rounded-[6px] border text-left transition-colors cursor-pointer ${
        active
          ? "border-[var(--accent)] ring-1 ring-[var(--accent)]"
          : "border-[var(--border)] hover:border-[var(--stroke-control)]"
      }`}
    >
      <div className="aspect-video w-full bg-[var(--bg-app)]">
        <img
          src={thumbUrl}
          alt={`Tela em ${formatStamp(item.t_ms)}`}
          loading="lazy"
          className="h-full w-full object-cover"
        />
      </div>
      <span
        className={`block px-1.5 py-0.5 font-mono text-[11px] leading-4 tabular-nums ${
          active ? "bg-[var(--bg-selected)] font-medium text-[var(--accent)]" : "bg-[var(--bg-layer)] text-[var(--text-secondary)]"
        }`}
      >
        [{formatStamp(item.t_ms)}]
      </span>
    </button>
  );
}

// Faixa horizontal rolável de capítulos visuais clicáveis da tela gravada (F6.9, U-226)
export function ScreenChaptersStrip({
  meetingId, urlNonce, timeStore, onSeek,
}: {
  meetingId: number; urlNonce: number; timeStore: PlayerTimeStore; onSeek: (tMs: number) => void;
}) {
  const { entries, loading, error, reload } = useScreenChapters(meetingId, urlNonce);
  const items = useMemo(() => entries.map((e) => e.item), [entries]);
  const activeIdx = useActiveChapterIndex(items, timeStore);

  if (loading && entries.length === 0) {
    return (
      <div className="flex items-center gap-2 border-t border-[var(--border)] bg-[var(--bg-surface)] px-3 py-2 text-xs leading-4 text-[var(--text-muted)]">
        <Images className="h-3.5 w-3.5 shrink-0" />
        <span>Carregando capítulos da tela…</span>
      </div>
    );
  }
  if (error && entries.length === 0) {
    return (
      <div data-testid="screen-chapters-error" className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--border)] bg-[var(--bg-surface)] px-3 py-2 text-xs leading-4 text-[var(--danger-text)]">
        <span>{error}</span>
        <Button size="sm" variant="secondary" onClick={reload}>
          <RotateCw className="h-3.5 w-3.5" /> Tentar novamente
        </Button>
      </div>
    );
  }
  if (entries.length === 0) return null;

  return (
    <nav
      data-testid="screen-chapters-strip"
      aria-label="Capítulos da tela"
      className="border-t border-[var(--border)] bg-[var(--bg-surface)] px-3 py-2"
    >
      <div className="mb-1.5 flex items-center justify-between gap-2 text-[11px] leading-4 text-[var(--text-muted)]">
        <span className="inline-flex items-center gap-1.5 font-medium text-[var(--text-secondary)]">
          <Images className="h-3.5 w-3.5" />
          Capítulos ({entries.length})
        </span>
        <span>Clique para ir ao instante</span>
      </div>
      <div className="flex gap-2 overflow-x-auto pb-1">
        {entries.map(({ item, thumbUrl }, i) => (
          <ChapterThumbButton key={item.idx} item={item} thumbUrl={thumbUrl} active={i === activeIdx} onSeek={onSeek} />
        ))}
      </div>
    </nav>
  );
}
