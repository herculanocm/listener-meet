import { useCallback, useEffect, useRef, useState, type MutableRefObject, type RefObject } from "react";
import { onEvent } from "../api/client";
import { pushErrorToast } from "./actionError";

const SINK_STORAGE_KEY = "listener.player.sink_id";
const REBIND_DEBOUNCE_MS = 250;

type SinkableMediaElement = HTMLMediaElement & { sinkId?: string; setSinkId?: (sinkId: string) => Promise<void> };
export interface AudioOutputDevice { deviceId: string; label: string; }
export interface AudioOutputList { supported: boolean; needsPermission: boolean; devices: AudioOutputDevice[]; }
interface PendingReload { src: string; pos: number; rate: number; wasPlaying: boolean; cleanup: () => void; }
interface SinkApplyOutcome { ok: boolean; error?: unknown; }

const sinkListeners = new Set<(sinkId: string) => void>();
const clipEpochs = new WeakMap<HTMLAudioElement, number>();
const pendingReloads = new WeakMap<HTMLMediaElement, PendingReload>();
const sinkQueues = new WeakMap<HTMLMediaElement, Promise<void>>();
let storageBound = false, deviceChangeBound = false, deviceEpoch = 0;

const normalizeSinkId = (sinkId: string | null | undefined): string => ((sinkId || "").trim() === "default" ? "" : (sinkId || "").trim());

function ensureGlobalWatchers(): void {
  if (!storageBound && typeof window !== "undefined") {
    storageBound = true;
    window.addEventListener("storage", (ev) => {
      if (ev.key === SINK_STORAGE_KEY) { const next = normalizeSinkId(ev.newValue); sinkListeners.forEach((cb) => cb(next)); }
    });
  }
  if (!deviceChangeBound && typeof navigator !== "undefined" && navigator.mediaDevices?.addEventListener) {
    deviceChangeBound = true;
    navigator.mediaDevices.addEventListener("devicechange", () => { deviceEpoch += 1; });
  }
}

export function supportsAudioSinkSelection(): boolean {
  return typeof HTMLMediaElement !== "undefined" && typeof (HTMLMediaElement.prototype as SinkableMediaElement).setSinkId === "function";
}

export function getPreferredAudioSink(): string {
  try { return normalizeSinkId(window.localStorage.getItem(SINK_STORAGE_KEY)); } catch { return ""; }
}

export function setPreferredAudioSink(sinkId: string): void {
  const normalized = normalizeSinkId(sinkId);
  try {
    if (normalized) window.localStorage.setItem(SINK_STORAGE_KEY, normalized);
    else window.localStorage.removeItem(SINK_STORAGE_KEY);
  } catch { /* storage indisponível */ }
  sinkListeners.forEach((cb) => cb(normalized));
}

export function subscribeAudioSink(cb: (sinkId: string) => void): () => void {
  ensureGlobalWatchers();
  sinkListeners.add(cb);
  return () => { sinkListeners.delete(cb); };
}

function parseOutputDevices(raw: MediaDeviceInfo[]): { devices: AudioOutputDevice[]; needsPermission: boolean } {
  const outputs = raw.filter((d) => d.kind === "audiooutput");
  const hasAnyLabel = outputs.some((d) => d.label.trim().length > 0);
  const needsPermission = outputs.length > 0 ? !hasAnyLabel : raw.some((d) => d.kind === "audioinput" && !d.label.trim());
  const seenIds = new Set<string>(), seenLabels = new Set<string>();
  const devices: AudioOutputDevice[] = [];
  const ordered = [
    ...outputs.filter((d) => d.deviceId && d.deviceId !== "default" && d.deviceId !== "communications"),
    ...outputs.filter((d) => d.deviceId === "communications"),
  ];
  for (const d of ordered) {
    const label = d.label.trim();
    if (!label || seenIds.has(d.deviceId)) continue;
    const key = (d.deviceId === "communications" ? label.replace(/^(communications|comunica[çc][ãa]o|padr[ãa]o|default)\s*[-—:]\s*/i, "").trim() : label).toLowerCase();
    if (!key || seenLabels.has(key)) continue;
    seenIds.add(d.deviceId); seenLabels.add(key);
    devices.push({ deviceId: d.deviceId, label });
  }
  return { devices, needsPermission };
}

export async function listAudioOutputs(opts?: { requestPermission?: boolean }): Promise<AudioOutputList> {
  const supported = supportsAudioSinkSelection();
  const md = typeof navigator !== "undefined" ? navigator.mediaDevices : undefined;
  if (!md?.enumerateDevices) return { supported, needsPermission: false, devices: [] };
  try {
    let parsed = parseOutputDevices(await md.enumerateDevices());
    if (opts?.requestPermission && parsed.needsPermission && md.getUserMedia) {
      let stream: MediaStream | null = null;
      try { stream = await md.getUserMedia({ audio: true }); } catch { /* permissão negada */ }
      finally { stream?.getTracks().forEach((t) => t.stop()); }
      parsed = parseOutputDevices(await md.enumerateDevices());
    }
    return { supported, ...parsed };
  } catch { return { supported, needsPermission: false, devices: [] }; }
}

function enqueueSinkOp<T>(el: HTMLMediaElement, op: () => Promise<T>): Promise<T> {
  const prev = sinkQueues.get(el) ?? Promise.resolve();
  const next = prev.catch(() => {}).then(op);
  sinkQueues.set(el, next.then(() => {}, () => {}));
  return next;
}

async function applyAudioSinkInner(el: HTMLMediaElement, sinkId: string): Promise<SinkApplyOutcome> {
  const media = el as SinkableMediaElement;
  if (typeof media.setSinkId !== "function") return { ok: false };
  const target = normalizeSinkId(sinkId);
  if (normalizeSinkId(media.sinkId) === target) return { ok: true };
  try { await media.setSinkId(target); return { ok: true }; } catch (err) {
    const name = err instanceof DOMException || err instanceof Error ? err.name : "";
    if (target && (name === "NotFoundError" || name === "OverconstrainedError")) {
      try { await media.setSinkId(""); return { ok: true }; } catch (e2) { return { ok: false, error: e2 }; }
    }
    return { ok: false, error: err };
  }
}

export function applyAudioSink(el: HTMLMediaElement, sinkId: string): Promise<boolean> {
  return enqueueSinkOp(el, async () => (await applyAudioSinkInner(el, sinkId)).ok);
}

// Recarrega suavemente sem perder ponto, velocidade nem estado de reprodução ao seguir o padrão do Windows
function softReloadAudio(el: HTMLMediaElement): void {
  if (!el.src || el.readyState === 0) return;
  const prev = pendingReloads.get(el);
  if (prev) prev.cleanup();
  const savedSrc = el.src;
  const sameSrc = prev?.src === savedSrc;
  const pos = sameSrc ? prev.pos : el.currentTime;
  const rate = sameSrc ? prev.rate : el.playbackRate;
  const wasPlaying = sameSrc ? prev.wasPlaying : (!el.paused && !el.ended);
  const onLoaded = () => {
    pendingReloads.delete(el);
    if (el.src !== savedSrc) return;
    el.playbackRate = rate;
    if (pos > 0 && Number.isFinite(pos)) el.currentTime = Math.min(pos, Number.isFinite(el.duration) && el.duration > 0 ? el.duration : pos);
    if (wasPlaying) void el.play().catch(() => {});
  };
  el.addEventListener("loadedmetadata", onLoaded, { once: true });
  pendingReloads.set(el, { src: savedSrc, pos, rate, wasPlaying, cleanup: () => el.removeEventListener("loadedmetadata", onLoaded) });
  el.load();
  el.playbackRate = rate;
}

async function resolveEffectiveSink(sinkId: string): Promise<string> {
  const target = normalizeSinkId(sinkId);
  if (!target || typeof navigator === "undefined" || !navigator.mediaDevices?.enumerateDevices) return target;
  try {
    const outputs = (await navigator.mediaDevices.enumerateDevices()).filter((d) => d.kind === "audiooutput");
    const hasDetails = outputs.some((d) => Boolean(d.label.trim()) || (Boolean(d.deviceId) && d.deviceId !== "default"));
    return hasDetails && !outputs.some((d) => d.deviceId === target) ? "" : target;
  } catch { return target; }
}

export function rebindAudioElement(
  el: HTMLMediaElement, sinkId: string, opts?: { forceReloadOnDefault?: boolean; reportError?: boolean },
): Promise<boolean> {
  return enqueueSinkOp(el, async () => {
    const effective = await resolveEffectiveSink(sinkId);
    const outcome = await applyAudioSinkInner(el, effective);
    if (!outcome.ok && outcome.error && opts?.reportError) {
      setPreferredAudioSink("");
      pushErrorToast("trocar a saída de áudio", outcome.error);
      return false;
    }
    if (effective === "" && opts?.forceReloadOnDefault) softReloadAudio(el);
    return outcome.ok || !supportsAudioSinkSelection();
  });
}

function subscribeDeviceRebind(audioRef: RefObject<HTMLAudioElement | null>): () => void {
  ensureGlobalWatchers();
  let timer: number | null = null;
  let boundEl: HTMLAudioElement | null = audioRef.current;
  const scheduleRebind = () => {
    deviceEpoch += 1;
    if (timer !== null) window.clearTimeout(timer);
    timer = window.setTimeout(() => {
      timer = null;
      const el = audioRef.current;
      if (el) { boundEl = el; void rebindAudioElement(el, getPreferredAudioSink(), { forceReloadOnDefault: true }); }
    }, REBIND_DEBOUNCE_MS);
  };
  const md = typeof navigator !== "undefined" ? navigator.mediaDevices : undefined;
  md?.addEventListener?.("devicechange", scheduleRebind);
  const offDevices = onEvent("devices.changed", scheduleRebind);
  const offRecDev = onEvent("recording.device", (d) => { if (d.channel === "R") scheduleRebind(); });
  return () => {
    if (timer !== null) window.clearTimeout(timer);
    const target = audioRef.current ?? boundEl;
    if (target) { pendingReloads.get(target)?.cleanup(); pendingReloads.delete(target); }
    md?.removeEventListener?.("devicechange", scheduleRebind);
    offDevices(); offRecDev();
  };
}

export function useAudioOutputSync(audioRef: RefObject<HTMLAudioElement | null>) {
  const [sinkId, setSinkId] = useState<string>(() => getPreferredAudioSink());
  const [rebindNonce, setRebindNonce] = useState(0);
  const prevSinkRef = useRef(sinkId);
  useEffect(() => subscribeAudioSink(setSinkId), []);
  useEffect(() => {
    const el = audioRef.current;
    const prev = prevSinkRef.current;
    prevSinkRef.current = sinkId;
    if (!el) return;
    const forceDefault = sinkId === "" && (rebindNonce > 0 || prev !== "");
    void rebindAudioElement(el, sinkId, { forceReloadOnDefault: forceDefault, reportError: prev !== sinkId });
    const onLoad = () => { void applyAudioSink(el, getPreferredAudioSink()); };
    el.addEventListener("loadstart", onLoad); el.addEventListener("loadedmetadata", onLoad);
    return () => { el.removeEventListener("loadstart", onLoad); el.removeEventListener("loadedmetadata", onLoad); };
  }, [audioRef, rebindNonce, sinkId]);
  useEffect(() => subscribeDeviceRebind(audioRef), [audioRef]);

  const selectSink = useCallback((id: string) => {
    const normalized = normalizeSinkId(id);
    if (normalized === getPreferredAudioSink()) { if (normalized === "") setRebindNonce((n) => n + 1); return; }
    setPreferredAudioSink(normalized);
  }, []);
  const rebindNow = useCallback(() => { deviceEpoch += 1; setRebindNonce((n) => n + 1); }, []);
  return { sinkId, selectSink, rebindNow };
}

// Reproduz clipes curtos de voz respeitando a saída escolhida e recriando a instância após troca de fone no WebView2
export async function playAudioClip(audioRef: MutableRefObject<HTMLAudioElement | null>, url: string): Promise<void> {
  ensureGlobalWatchers();
  let el = audioRef.current;
  if (el && clipEpochs.get(el) !== deviceEpoch) { el.pause(); el.removeAttribute("src"); el = null; }
  if (!el) { el = new Audio(); clipEpochs.set(el, deviceEpoch); audioRef.current = el; }
  el.pause();
  await applyAudioSink(el, getPreferredAudioSink());
  el.src = url;
  await el.play();
}
