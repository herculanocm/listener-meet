import { useCallback, useEffect, useRef, useState } from "react";
import { api, authMediaUrl, subscribeEvents } from "../../api/client";
import type { ScreenChunkMeta, ScreenChunksResponse } from "../../api/types";
import { formatActionError, isAbortError } from "../../lib/actionError";
import { classifyMeetingsChanged } from "../../lib/meetingEvents";
import type { PlayerTimeStore } from "./playerTimeStore";

const PLAYING_DRIFT_SEC = 0.35;
const PAUSED_DRIFT_SEC = 0.08;

export interface ScreenViewState {
  activeChunk: ScreenChunkMeta | null;
  activeIndex: number;
  prev: ScreenChunkMeta | null;
  next: ScreenChunkMeta | null;
}

interface VideoSyncRef {
  appliedKey: string;
  loadingKey: string;
  appliedChunk: ScreenChunkMeta | null;
  activeSrc: string;
  requestSeq: number;
}

// Busca binária O(log n) do pedaço de tela que cobre `ms` (F6.8)
export function findScreenChunk(chunks: readonly ScreenChunkMeta[], ms: number): ScreenChunkMeta | null {
  const len = chunks.length;
  if (len === 0 || !Number.isFinite(ms) || ms < 0) return null;
  let lo = 0, hi = len - 1, candidate = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >>> 1;
    if (chunks[mid].t_start_ms <= ms) { candidate = mid; lo = mid + 1; } else hi = mid - 1;
  }
  if (candidate < 0) return null;
  const c = chunks[candidate];
  return ms < c.t_end_ms || (candidate === len - 1 && ms === c.t_end_ms) ? c : null;
}

// Localiza os pedaços vizinhos para pular buracos ou trechos com tela desligada (F6.8)
export function findAdjacentChunks(
  chunks: readonly ScreenChunkMeta[], ms: number,
): { prev: ScreenChunkMeta | null; next: ScreenChunkMeta | null } {
  const len = chunks.length;
  if (len === 0) return { prev: null, next: null };
  let lo = 0, hi = len;
  while (lo < hi) {
    const mid = (lo + hi) >>> 1;
    if (chunks[mid].t_start_ms <= ms) lo = mid + 1; else hi = mid;
  }
  const next = lo < len ? chunks[lo] : null;
  let prev: ScreenChunkMeta | null = null;
  for (let i = lo - 1; i >= 0; i--) { if (chunks[i].t_end_ms <= ms) { prev = chunks[i]; break; } }
  return { prev, next };
}

function clearVideoElement(el: HTMLVideoElement | null): void {
  if (!el) return;
  el.pause();
  el.src = "";
  el.removeAttribute("src");
  el.load();
}

function clampVideoSec(video: HTMLVideoElement, expectedSec: number): number {
  const safe = Math.max(0, expectedSec);
  return Number.isFinite(video.duration) && video.duration > 0 ? Math.min(safe, video.duration) : safe;
}

function cancelPendingLoad(st: VideoSyncRef): void {
  st.requestSeq += 1;
  st.loadingKey = "";
}

function resetSyncVideo(st: VideoSyncRef, video: HTMLVideoElement | null): void {
  cancelPendingLoad(st);
  st.appliedKey = "";
  st.appliedChunk = null;
  st.activeSrc = "";
  clearVideoElement(video);
}

function applySameChunkSync(
  video: HTMLVideoElement, chunk: ScreenChunkMeta, currentMs: number, playing: boolean, rate: number,
): void {
  video.playbackRate = rate;
  if (video.readyState === 0) return;
  const targetSec = clampVideoSec(video, (currentMs - chunk.t_start_ms) / 1000);
  if (playing) {
    if (Math.abs(video.currentTime - targetSec) > PLAYING_DRIFT_SEC) video.currentTime = targetSec;
    if (video.paused && !video.ended) video.play().catch(() => {});
  } else {
    if (!video.paused) video.pause();
    if (Math.abs(video.currentTime - targetSec) > PAUSED_DRIFT_SEC) video.currentTime = targetSec;
  }
}

function loadChunkSource(
  st: VideoSyncRef, meetingId: number, chunk: ScreenChunkMeta, key: string,
  videoRef: React.RefObject<HTMLVideoElement | null>, rateRef: React.RefObject<number>,
  isAlive: () => boolean, onFail: () => void,
): void {
  st.loadingKey = key;
  if (videoRef.current && !videoRef.current.paused) videoRef.current.pause();
  const seq = ++st.requestSeq;
  void authMediaUrl(`/api/meetings/${meetingId}/screen/chunks/${chunk.idx}`).then((url) => {
    const el = videoRef.current;
    if (!isAlive() || st.requestSeq !== seq || !el) {
      if (st.loadingKey === key) st.loadingKey = "";
      return;
    }
    st.loadingKey = "";
    st.appliedKey = key;
    st.appliedChunk = chunk;
    st.activeSrc = url;
    const same = el.getAttribute("src") === url;
    el.playbackRate = rateRef.current;
    el.src = url;
    if (same) el.load();
  }).catch(() => {
    if (st.loadingKey === key) st.loadingKey = "";
    if (isAlive() && st.requestSeq === seq) onFail();
  });
}

interface SyncFrameArgs {
  st: VideoSyncRef; meetingId: number; chunks: readonly ScreenChunkMeta[]; urlNonce: number;
  timeStore: PlayerTimeStore; videoRef: React.RefObject<HTMLVideoElement | null>; rateRef: React.RefObject<number>;
  isAlive: () => boolean;
  setView: React.Dispatch<React.SetStateAction<ScreenViewState>>;
  setDecodeError: React.Dispatch<React.SetStateAction<boolean>>;
}

function updateScreenView(
  chunks: readonly ScreenChunkMeta[], currentMs: number, setView: React.Dispatch<React.SetStateAction<ScreenViewState>>,
): ScreenChunkMeta | null {
  const chunk = findScreenChunk(chunks, currentMs);
  const adj = chunk ? { prev: null, next: null } : findAdjacentChunks(chunks, currentMs);
  const activeIndex = chunk ? chunks.indexOf(chunk) : -1;
  setView((c) => (c.activeChunk === chunk && c.activeIndex === activeIndex && c.prev === adj.prev && c.next === adj.next
    ? c : { activeChunk: chunk, activeIndex, prev: adj.prev, next: adj.next }));
  return chunk;
}

function syncScreenFrame(a: SyncFrameArgs): void {
  const { currentMs, playing } = a.timeStore.get();
  const chunk = updateScreenView(a.chunks, currentMs, a.setView);
  const video = a.videoRef.current;
  if (!video) return;
  if (a.chunks.length === 0 || chunk?.codec === "mpeg4") { resetSyncVideo(a.st, video); a.setDecodeError(false); return; }
  if (!chunk) { cancelPendingLoad(a.st); if (!video.paused) video.pause(); return; }
  const key = `${a.meetingId}:${chunk.idx}:${a.urlNonce}`;
  if (a.st.appliedKey === key && a.st.activeSrc) {
    cancelPendingLoad(a.st);
    applySameChunkSync(video, chunk, currentMs, playing, a.rateRef.current);
    return;
  }
  if (a.st.loadingKey === key) return;
  a.setDecodeError(false);
  loadChunkSource(a.st, a.meetingId, chunk, key, a.videoRef, a.rateRef, a.isAlive, () => a.setDecodeError(true));
}

// Carga dos metadados de pedaços de tela com AbortController, resync e meetings.changed (F6.8)
export function useScreenChunks(meetingId: number) {
  const [chunks, setChunks] = useState<ScreenChunkMeta[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [urlNonce, setUrlNonce] = useState(0);
  const acRef = useRef<AbortController | null>(null);

  const loadChunks = useCallback((silent: boolean) => {
    acRef.current?.abort();
    const ac = new AbortController();
    acRef.current = ac;
    if (!silent) setLoading(true);
    setError(null);
    api.get<ScreenChunksResponse>(`/api/meetings/${meetingId}/screen/chunks`, { signal: ac.signal })
      .then((res) => { if (!ac.signal.aborted) { setChunks(res.chunks || []); setLoading(false); } })
      .catch((err) => {
        if (ac.signal.aborted || isAbortError(err)) return;
        setError(formatActionError("carregar os trechos de tela", err));
        setLoading(false);
      });
  }, [meetingId]);

  useEffect(() => {
    setChunks([]);
    loadChunks(false);
    let alive = true, unsub: (() => void) | null = null;
    void subscribeEvents((name, data) => {
      if (!alive) return;
      if (name === "resync") { setUrlNonce((n) => n + 1); loadChunks(true); }
      else if (name === "meetings.changed") {
        const eff = classifyMeetingsChanged(meetingId, data);
        if (eff === "deleted") setChunks([]);
        else if (eff === "changed") loadChunks(true);
      }
    }).then((fn) => (alive ? (unsub = fn) : fn()));
    return () => { alive = false; acRef.current?.abort(); unsub?.(); };
  }, [loadChunks, meetingId]);

  const bumpUrlNonce = useCallback(() => setUrlNonce((n) => n + 1), []);
  return { chunks, loading, error, urlNonce, reload: () => loadChunks(false), bumpUrlNonce };
}

export function useFullscreen(containerRef: React.RefObject<HTMLDivElement | null>) {
  const [isFullscreen, setIsFullscreen] = useState(false);
  useEffect(() => {
    const onChange = () => setIsFullscreen(document.fullscreenElement === containerRef.current);
    document.addEventListener("fullscreenchange", onChange);
    return () => document.removeEventListener("fullscreenchange", onChange);
  }, [containerRef]);
  const toggle = useCallback(() => {
    const el = containerRef.current;
    if (!el) return;
    if (document.fullscreenElement === el) {
      if (typeof document.exitFullscreen === "function") void Promise.resolve(document.exitFullscreen()).catch(() => {});
    } else if (typeof el.requestFullscreen === "function") {
      void Promise.resolve(el.requestFullscreen()).catch(() => {});
    }
  }, [containerRef]);
  return { isFullscreen, toggle };
}

function applyLoadedMetadata(
  video: HTMLVideoElement | null, st: VideoSyncRef, chunks: readonly ScreenChunkMeta[],
  timeStore: PlayerTimeStore, rate: number,
): void {
  if (!video || !st.appliedChunk) return;
  const { currentMs, playing } = timeStore.get();
  const cur = findScreenChunk(chunks, currentMs);
  if (!cur || cur.idx !== st.appliedChunk.idx) { video.pause(); return; }
  video.playbackRate = rate;
  video.currentTime = clampVideoSec(video, (currentMs - cur.t_start_ms) / 1000);
  if (playing) video.play().catch(() => {}); else video.pause();
}

// Sincronia imperativa do <video> com playerTimeStore sem re-renders extras em timeupdate (F6.8)
export function useScreenVideoSync(
  meetingId: number, chunks: readonly ScreenChunkMeta[], playbackRate: number,
  urlNonce: number, timeStore: PlayerTimeStore,
) {
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const [view, setView] = useState<ScreenViewState>({ activeChunk: null, activeIndex: -1, prev: null, next: null });
  const [decodeError, setDecodeError] = useState(false);
  const rateRef = useRef(playbackRate);
  const chunksRef = useRef(chunks);
  chunksRef.current = chunks;
  const syncRef = useRef<VideoSyncRef>({ appliedKey: "", loadingKey: "", appliedChunk: null, activeSrc: "", requestSeq: 0 });

  const onVideoRef = useCallback((el: HTMLVideoElement | null) => {
    if (!el && videoRef.current) resetSyncVideo(syncRef.current, videoRef.current);
    videoRef.current = el;
  }, []);

  useEffect(() => {
    rateRef.current = playbackRate;
    if (videoRef.current && syncRef.current.activeSrc) videoRef.current.playbackRate = playbackRate;
  }, [playbackRate]);
  useEffect(() => () => resetSyncVideo(syncRef.current, videoRef.current), [meetingId]);

  useEffect(() => {
    let alive = true;
    const syncNow = () => syncScreenFrame({
      st: syncRef.current, meetingId, chunks, urlNonce, timeStore, videoRef, rateRef,
      isAlive: () => alive, setView, setDecodeError,
    });
    syncNow();
    const unsubTime = timeStore.subscribe(syncNow);
    const unsubPlay = timeStore.subscribePlaying(syncNow);
    return () => { alive = false; cancelPendingLoad(syncRef.current); unsubTime(); unsubPlay(); };
  }, [chunks, meetingId, timeStore, urlNonce]);

  const onLoadedMetadata = useCallback(
    () => applyLoadedMetadata(videoRef.current, syncRef.current, chunksRef.current, timeStore, rateRef.current),
    [timeStore],
  );
  const onError = useCallback(() => { if (syncRef.current.activeSrc) setDecodeError(true); }, []);
  return { view, decodeError, setDecodeError, onVideoRef, onLoadedMetadata, onError };
}
