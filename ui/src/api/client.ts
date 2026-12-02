import {
  type ConnectionStateEvent, ServiceInfoError, type ServiceConnection, invalidateConnection,
  isTauriShell, nextSseRetryDelayMs, resolveConnection, retryTauriService, setManualConnection, shouldDiscardConnection,
} from "./connection";

export {
  ServiceInfoError, invalidateConnection, isTauriShell, resolveConnection, retryTauriService, setManualConnection,
  type ConnectionStateEvent, type ServiceConnection,
};

export class ApiError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

const DEFAULT_TIMEOUT_MS = 15_000;
const READ_METHODS = new Set(["GET", "HEAD"]);
// F6.4 (A): prazo padrão de 15 s só em leitura (GET/HEAD); escritas nascem sem prazo (`timeoutMs` explícito sempre vence).
export type ApiInit = RequestInit & { timeoutMs?: number | null };
const LOCK_NAME = "listener-sse";
const CHANNEL_NAME = "listener-events";
const OVERLAY_HIDDEN_CLOSE_MS = 5000;

// Eventos do barramento SSE único, incluindo os novos da F6.3 (0B.1, contrato 1), F6.5 (`connection.state`) e F6.6 (`recording.device`)
const SSE_EVENT_NAMES = [
  "recording.state", "recording.tick", "recording.marker", "recording.device", "recording.stopped", "recording.cancelled",
  "screen.state", "live.caption", "live.state", "partial.state", "partial.updated",
  "suggest.screen", "suggest.option", "suggest.done", "suggest.rated", "suggest.state", "suggest.hint",
  "queue.changed", "queue.progress", "meetings.changed", "people.changed", "settings.changed",
  "toast", "call.detected", "call.dismissed", "hotkey.action", "export.progress", "models.prepare",
  "resync", "connection.state",
] as const;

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
    if (!res.ok) {
      if (shouldDiscardConnection({ httpStatus: res.status })) invalidateConnection();
      throw new ApiError(res.status, typeof data.error === "string" && data.error ? data.error : `Erro HTTP ${res.status}`);
    }
    return (text ? data : {}) as T;
  } catch (err) {
    if (shouldDiscardConnection({ error: err, aborted: controller.signal.aborted })) invalidateConnection();
    throw err;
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
let activeReconnectNow: (() => void) | null = null;
let lastConnectionState: ConnectionStateEvent = { connected: true, error: null };

export function getConnectionState(): ConnectionStateEvent {
  return lastConnectionState;
}

export function reconnectEventsNow(): void {
  activeReconnectNow?.();
}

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
  if (name === "connection.state") {
    lastConnectionState = { connected: Boolean(data.connected), error: typeof data.error === "string" ? data.error : null };
    if (!lastConnectionState.connected) invalidateConnection();
  }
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
    if (name === "resync" || name === "connection.state") continue;
    es.addEventListener(name, (ev) => {
      try {
        onEventData(name, JSON.parse((ev as MessageEvent).data) as Record<string, unknown>);
      } catch {
        // ignora evento malformado
      }
    });
  }
}

function connectEventSourceOnce(
  url: string,
  emit: (name: string, data: Record<string, unknown>) => void,
  onOpened: () => void,
  onDropped: (current: EventSource) => void,
): EventSource {
  const current = new EventSource(url);
  let openedOnce = false;
  attachEventSource(
    current,
    () => { if (!openedOnce) { openedOnce = true; onOpened(); } },
    () => { current.close(); onDropped(current); },
    emit,
  );
  return current;
}

interface ManagedStreamState {
  closed: boolean; es: EventSource | null; retryTimer: number | null;
  attempt: number; pendingResync: boolean; reportedDisconnected: boolean;
}

function scheduleStreamRetry(
  st: ManagedStreamState, epoch: number, emit: (n: string, d: Record<string, unknown>) => void, errorMsg: string | null, retryFn: () => void,
): void {
  if (st.closed || epoch !== busEpoch) return;
  st.pendingResync = true;
  if (!st.reportedDisconnected || errorMsg) {
    st.reportedDisconnected = true;
    emit("connection.state", { connected: false, error: errorMsg });
  }
  const delay = nextSseRetryDelayMs(st.attempt++);
  st.retryTimer = window.setTimeout(() => { st.retryTimer = null; retryFn(); }, delay);
}

// Conexão SSE gerenciada com esperas de 1 s e 2 s, connection.state e resync (F6.3 0B.1, F6.5 C)
function openManagedEventSource(epoch: number, initialResync: boolean, emit: (n: string, d: Record<string, unknown>) => void): () => void {
  const st: ManagedStreamState = { closed: false, es: null, retryTimer: null, attempt: 0, pendingResync: initialResync, reportedDisconnected: false };
  const connect = async () => {
    if (st.closed || epoch !== busEpoch) return;
    let url: string;
    try { url = await authMediaUrl("/api/events"); } catch (err) {
      scheduleStreamRetry(st, epoch, emit, err instanceof ServiceInfoError ? err.message : null, () => void connect());
      return;
    }
    if (st.closed || epoch !== busEpoch) return;
    st.es = connectEventSourceOnce(url, emit, () => {
      if (st.closed) return;
      st.attempt = 0;
      if (st.reportedDisconnected) { st.reportedDisconnected = false; emit("connection.state", { connected: true, error: null }); }
      if (st.pendingResync) { st.pendingResync = false; emit("resync", {}); }
    }, (cur) => {
      if (st.es === cur) st.es = null;
      if (st.closed || epoch !== busEpoch) return;
      if (shouldDiscardConnection({ sseDropped: true })) invalidateConnection();
      scheduleStreamRetry(st, epoch, emit, null, () => void connect());
    });
  };
  const reconnectNow = () => {
    if (st.closed || epoch !== busEpoch || st.es) return;
    if (st.retryTimer !== null) { window.clearTimeout(st.retryTimer); st.retryTimer = null; }
    st.attempt = 0;
    void connect();
  };
  activeReconnectNow = reconnectNow;
  void connect();
  return () => {
    st.closed = true;
    if (activeReconnectNow === reconnectNow) activeReconnectNow = null;
    if (st.retryTimer !== null) window.clearTimeout(st.retryTimer);
    st.es?.close(); st.es = null;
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

  busStartPromise = resolveConnection()
    .catch(() => null)
    .then(() => {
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
