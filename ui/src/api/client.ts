export interface ServiceConnection {
  baseUrl: string;
  token: string;
}

export class ApiError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

declare global {
  interface Window {
    __TAURI_INTERNALS__?: {
      invoke: <T>(cmd: string, args?: Record<string, unknown>) => Promise<T>;
    };
  }
}

const DEFAULT_TIMEOUT_MS = 15_000;
const READ_METHODS = new Set(["GET", "HEAD"]);
// F6.4 (A): prazo padrão de 15 s só em leitura (GET/HEAD); escritas nascem sem prazo (`timeoutMs` explícito sempre vence).
export type ApiInit = RequestInit & { timeoutMs?: number | null };
const LOCK_NAME = "listener-sse";
const CHANNEL_NAME = "listener-events";
const BACKOFF_MS = [1000, 2000, 4000, 8000];
const OVERLAY_HIDDEN_CLOSE_MS = 5000;

// Eventos do barramento SSE único, incluindo os novos da F6.3 (0B.1, contrato 1)
const SSE_EVENT_NAMES = [
  "recording.state", "recording.tick", "recording.marker", "recording.stopped", "recording.cancelled",
  "screen.state", "live.caption", "live.state", "partial.state", "partial.updated",
  "suggest.screen", "suggest.option", "suggest.done", "suggest.rated", "suggest.state", "suggest.hint",
  "queue.changed", "queue.progress", "meetings.changed", "people.changed", "settings.changed",
  "toast", "call.detected", "call.dismissed", "hotkey.action", "export.progress", "models.prepare", "resync",
] as const;

let cachedConn: ServiceConnection | null = null;

function readHashToken(): { token: string | null; url: string | null } {
  const hash = window.location.hash || "";
  const match = hash.match(/token=([^&]+)/);
  const urlMatch = hash.match(/url=([^&]+)/);
  return {
    token: match ? decodeURIComponent(match[1]) : null,
    url: urlMatch ? decodeURIComponent(urlMatch[1]) : null,
  };
}

function stripHashAuth(hash: string): string {
  const cleaned = hash
    .replace(/([#&?])(token|url)=[^&]+/g, (_, sep: string) => (sep === "?" ? "?" : ""))
    .replace(/\?&+/, "?")
    .replace(/\?$/, "")
    .replace(/^#&/, "#");
  return cleaned === "#" ? "" : cleaned;
}

export async function resolveConnection(): Promise<ServiceConnection> {
  if (cachedConn) return cachedConn;

  if (window.__TAURI_INTERNALS__?.invoke) {
    try {
      const info = await window.__TAURI_INTERNALS__.invoke<{ url: string; token: string }>("get_service_info");
      if (info?.url && info?.token) {
        cachedConn = { baseUrl: info.url.replace(/\/$/, ""), token: info.token };
        return cachedConn;
      }
    } catch {
      // fallback abaixo
    }
  }

  const fromHash = readHashToken();
  if (fromHash.token) {
    sessionStorage.setItem("listener_token", fromHash.token);
    if (fromHash.url) sessionStorage.setItem("listener_url", fromHash.url);
    window.history.replaceState(null, "", window.location.pathname + stripHashAuth(window.location.hash));
  }

  const envUrl = (import.meta.env.VITE_SERVICE_URL as string | undefined) || "";
  const envToken = (import.meta.env.VITE_SERVICE_TOKEN as string | undefined) || "";
  const baseUrl = (sessionStorage.getItem("listener_url") || envUrl || window.location.origin).replace(/\/$/, "");
  const token = sessionStorage.getItem("listener_token") || envToken || "";
  cachedConn = { baseUrl, token };
  return cachedConn;
}

export function setManualConnection(baseUrl: string, token: string): void {
  const clean = baseUrl.replace(/\/$/, "");
  sessionStorage.setItem("listener_url", clean);
  sessionStorage.setItem("listener_token", token);
  cachedConn = { baseUrl: clean, token };
}

function safeJsonParse(text: string): Record<string, unknown> {
  if (!text) return {};
  try {
    return JSON.parse(text) as Record<string, unknown>;
  } catch {
    return {};
  }
}

function abortError(signal: AbortSignal): Error {
  const reason: unknown = signal.reason;
  if (reason instanceof Error) return reason;
  return new DOMException(typeof reason === "string" ? reason : "Requisição abortada", "AbortError");
}

// Requisição HTTP com timeout padrão de 15 s só em leitura (GET/HEAD) e sem prazo nas escritas (F6.4 A, F6.3 contrato 2)
export async function apiRequest<T>(path: string, apiInit: ApiInit = {}): Promise<T> {
  const { timeoutMs, ...init } = apiInit;
  const method = (init.method ?? "GET").toUpperCase();
  const effectiveTimeoutMs = timeoutMs !== undefined ? timeoutMs : (READ_METHODS.has(method) ? DEFAULT_TIMEOUT_MS : null);
  const controller = new AbortController();
  const external = init.signal;
  if (external?.aborted) throw abortError(external);
  const onExternalAbort = () => controller.abort(external?.reason);
  external?.addEventListener("abort", onExternalAbort, { once: true });
  const timeoutError = () => new DOMException(`Tempo limite de ${Math.round((effectiveTimeoutMs ?? 0) / 1000)} s excedido`, "TimeoutError");
  const timer = effectiveTimeoutMs === null ? null : window.setTimeout(() => controller.abort(timeoutError()), effectiveTimeoutMs);

  try {
    const conn = await resolveConnection();
    if (controller.signal.aborted) throw abortError(controller.signal);
    const headers = new Headers(init.headers);
    if (conn.token) headers.set("Authorization", `Bearer ${conn.token}`);
    if (init.body && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
    const res = await fetch(`${conn.baseUrl}${path}`, { ...init, headers, signal: controller.signal });
    const text = await res.text();
    if (controller.signal.aborted) throw abortError(controller.signal);
    const data = safeJsonParse(text);
    if (!res.ok) throw new ApiError(res.status, typeof data.error === "string" && data.error ? data.error : `Erro HTTP ${res.status}`);
    return (text ? data : {}) as T;
  } finally {
    if (timer !== null) window.clearTimeout(timer);
    external?.removeEventListener("abort", onExternalAbort);
  }
}

export const api = {
  get: <T>(path: string, init?: ApiInit) => apiRequest<T>(path, { ...init, method: "GET" }),
  post: <T>(path: string, body?: unknown, init?: ApiInit) =>
    apiRequest<T>(path, { ...init, method: "POST", body: body !== undefined ? JSON.stringify(body) : "{}" }),
  patch: <T>(path: string, body: unknown, init?: ApiInit) =>
    apiRequest<T>(path, { ...init, method: "PATCH", body: JSON.stringify(body) }),
  put: <T>(path: string, body: unknown, init?: ApiInit) =>
    apiRequest<T>(path, { ...init, method: "PUT", body: JSON.stringify(body) }),
  del: <T>(path: string, init?: ApiInit) => apiRequest<T>(path, { ...init, method: "DELETE" }),
};

export async function authMediaUrl(path: string): Promise<string> {
  const conn = await resolveConnection();
  const sep = path.includes("?") ? "&" : "?";
  return `${conn.baseUrl}${path}${sep}token=${encodeURIComponent(conn.token)}`;
}

type WildcardHandler = (name: string, data: Record<string, unknown>) => void;
type NamedHandler = (data: Record<string, unknown>) => void;

const wildcardListeners = new Set<WildcardHandler>();
const namedListeners = new Map<string, Set<NamedHandler>>();
let busEpoch = 0;
let busStarted = false;
let busStartPromise: Promise<void> | null = null;
let stopTimer: number | null = null;
let activeChannel: BroadcastChannel | null = null;
let activeCleanup: (() => void) | null = null;

function totalSubscribers(): number {
  let count = wildcardListeners.size;
  for (const set of namedListeners.values()) count += set.size;
  return count;
}

// Um handler com erro não pode tirar o evento dos outros nem das outras janelas (F6.3, correção 0.22.1)
function safeCall(fn: () => void, name: string): void {
  try { fn(); } catch (err) { console.error(`listener: handler de "${name}" falhou`, err); }
}

function dispatchLocal(name: string, data: Record<string, unknown>): void {
  for (const cb of [...wildcardListeners]) safeCall(() => cb(name, data), name);
  for (const cb of [...(namedListeners.get(name) ?? [])]) safeCall(() => cb(data), name);
}

function publishEvent(name: string, data: Record<string, unknown>): void {
  try {
    activeChannel?.postMessage({ name, data });
  } catch {
    // canal já fechado durante encerramento: as outras janelas reconectam e recebem `resync`
  }
  dispatchLocal(name, data);
}

function attachEventSource(
  es: EventSource,
  onOpen: () => void,
  onError: () => void,
  onEventData: (name: string, data: Record<string, unknown>) => void,
): void {
  es.onopen = onOpen;
  es.onerror = onError;
  es.addEventListener("ready", onOpen);
  for (const name of SSE_EVENT_NAMES) {
    if (name === "resync") continue;
    es.addEventListener(name, (ev) => {
      try {
        onEventData(name, JSON.parse((ev as MessageEvent).data) as Record<string, unknown>);
      } catch {
        // ignora evento malformado
      }
    });
  }
}

// Conexão SSE gerenciada com reconexão exponencial (1s, 2s, 4s, 8s) e evento sintético resync (0B.1)
function openManagedEventSource(
  epoch: number,
  initialResync: boolean,
  emit: (name: string, data: Record<string, unknown>) => void,
): () => void {
  let closed = false;
  let es: EventSource | null = null;
  let retryTimer: number | null = null;
  let attempt = 0;
  let pendingResync = initialResync;

  const connect = async () => {
    if (closed || epoch !== busEpoch) return;
    const url = await authMediaUrl("/api/events");
    if (closed || epoch !== busEpoch) return;
    const current = new EventSource(url);
    es = current;
    let openedOnce = false;
    const handleOpen = () => {
      if (closed || openedOnce) return;
      openedOnce = true;
      attempt = 0;
      if (pendingResync) { pendingResync = false; emit("resync", {}); }
    };
    const handleError = () => {
      current.close();
      if (es === current) es = null;
      if (closed || epoch !== busEpoch) return;
      pendingResync = true;
      const delay = BACKOFF_MS[Math.min(attempt, BACKOFF_MS.length - 1)];
      attempt += 1;
      retryTimer = window.setTimeout(() => { retryTimer = null; void connect(); }, delay);
    };
    attachEventSource(current, handleOpen, handleError, emit);
  };

  void connect();
  return () => {
    closed = true;
    if (retryTimer !== null) window.clearTimeout(retryTimer);
    es?.close();
    es = null;
  };
}

function startLockLeaderBus(epoch: number): () => void {
  const bc = new BroadcastChannel(CHANNEL_NAME);
  activeChannel = bc;
  bc.onmessage = (ev: MessageEvent<{ name?: string; data?: Record<string, unknown> }>) => {
    if (epoch === busEpoch && ev.data?.name) dispatchLocal(ev.data.name, ev.data.data || {});
  };

  let stopLeader: (() => void) | null = null;
  let releaseLock: (() => void) | null = null;
  let stopped = false;

  const holdLock = (tookOver: boolean) =>
    new Promise<void>((resolve) => {
      if (stopped || epoch !== busEpoch) { resolve(); return; }
      releaseLock = resolve;
      stopLeader = openManagedEventSource(epoch, tookOver, publishEvent);
    });

  const onUnload = () => {
    stopLeader?.(); stopLeader = null;
    releaseLock?.(); releaseLock = null;
  };
  window.addEventListener("pagehide", onUnload);

  void navigator.locks.request(LOCK_NAME, { ifAvailable: true }, async (lock) => {
    if (stopped || epoch !== busEpoch) return;
    if (lock) return holdLock(false);
    // Assumiu liderança após queda/fechamento da janela líder (F6.3, 0B.1)
    await navigator.locks.request(LOCK_NAME, () => holdLock(true));
  });

  return () => {
    stopped = true;
    window.removeEventListener("pagehide", onUnload);
    onUnload();
    if (activeChannel === bc) activeChannel = null;
    bc.close();
  };
}

function startFallbackBus(epoch: number): () => void {
  let stopEs: (() => void) | null = openManagedEventSource(epoch, false, dispatchLocal);
  let hideTimer: number | null = null;
  let closedByHidden = false;
  const clearHideTimer = () => {
    if (hideTimer !== null) { window.clearTimeout(hideTimer); hideTimer = null; }
  };
  const onVisibility = () => {
    if (epoch !== busEpoch || !window.location.hash.includes("/overlay/")) return;
    if (document.visibilityState === "hidden") {
      clearHideTimer();
      hideTimer = window.setTimeout(() => {
        hideTimer = null;
        if (document.visibilityState === "hidden" && stopEs) { stopEs(); stopEs = null; closedByHidden = true; }
      }, OVERLAY_HIDDEN_CLOSE_MS);
    } else if (document.visibilityState === "visible") {
      clearHideTimer();
      if (closedByHidden && !stopEs) { closedByHidden = false; stopEs = openManagedEventSource(epoch, true, dispatchLocal); }
    }
  };
  document.addEventListener("visibilitychange", onVisibility);
  if (window.location.hash.includes("/overlay/") && document.visibilityState === "hidden") {
    onVisibility();
  }
  return () => {
    document.removeEventListener("visibilitychange", onVisibility);
    clearHideTimer();
    stopEs?.();
    stopEs = null;
  };
}

function ensureBusStarted(): Promise<void> {
  if (stopTimer !== null) {
    window.clearTimeout(stopTimer);
    stopTimer = null;
  }
  if (busStarted && busStartPromise) return busStartPromise;

  busStarted = true;
  const epoch = ++busEpoch;
  const hasSharedSupport =
    typeof navigator !== "undefined" && Boolean(navigator.locks?.request) && typeof BroadcastChannel !== "undefined";

  busStartPromise = resolveConnection().then(() => {
    if (epoch !== busEpoch || !busStarted) return;
    activeCleanup = hasSharedSupport ? startLockLeaderBus(epoch) : startFallbackBus(epoch);
  });
  return busStartPromise;
}

function scheduleBusTeardownIfIdle(): void {
  if (totalSubscribers() > 0 || stopTimer !== null) return;
  // Pequena folga evita reconectar durante unmount/remount síncrono do React StrictMode
  stopTimer = window.setTimeout(() => {
    stopTimer = null;
    if (totalSubscribers() > 0) return;
    busEpoch += 1;
    busStarted = false;
    busStartPromise = null;
    activeCleanup?.();
    activeCleanup = null;
  }, 200);
}

export function onEvent(name: string, handler: NamedHandler): () => void {
  let set = namedListeners.get(name);
  if (!set) {
    set = new Set<NamedHandler>();
    namedListeners.set(name, set);
  }
  set.add(handler);
  void ensureBusStarted();
  return () => {
    set?.delete(handler);
    if (set && set.size === 0) namedListeners.delete(name);
    scheduleBusTeardownIfIdle();
  };
}

export async function subscribeEvents(onEventCb: WildcardHandler): Promise<() => void> {
  wildcardListeners.add(onEventCb);
  await ensureBusStarted();
  return () => {
    wildcardListeners.delete(onEventCb);
    scheduleBusTeardownIfIdle();
  };
}

export async function invokeTauri<T>(cmd: string, args?: Record<string, unknown>): Promise<T | null> {
  if (!window.__TAURI_INTERNALS__?.invoke) return null;
  return window.__TAURI_INTERNALS__.invoke<T>(cmd, args);
}
