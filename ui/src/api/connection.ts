// Conexão com o serviço local e regras puras de reconexão e deduplicação de avisos (F6.5, C).

export interface ServiceConnection {
  baseUrl: string;
  token: string;
}

export interface ConnectionStateEvent {
  connected: boolean;
  error?: string | null;
}

export interface DiscardConnectionInput {
  error?: unknown;
  httpStatus?: number;
  aborted?: boolean;
  sseDropped?: boolean;
}

export interface ToastDedupeState {
  epoch: number;
  seen: ReadonlySet<string>;
}

export class ServiceInfoError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "ServiceInfoError";
  }
}

declare global {
  interface Window {
    __TAURI_INTERNALS__?: {
      invoke: <T>(cmd: string, args?: Record<string, unknown>) => Promise<T>;
    };
  }
}

// F6.5 (C): 1 s na primeira tentativa após queda e 2 s nas seguintes (sem esperas de 4 s e 8 s).
export const SSE_RETRY_DELAYS_MS = [1000, 2000] as const;

export function nextSseRetryDelayMs(attempt: number): number {
  const idx = Math.max(0, Math.min(Math.floor(attempt), SSE_RETRY_DELAYS_MS.length - 1));
  return SSE_RETRY_DELAYS_MS[idx];
}

// F6.5 (C): descarta a conexão em falha de rede do fetch (não em aborto/prazo), HTTP 401 ou queda do SSE.
export function shouldDiscardConnection(input: DiscardConnectionInput): boolean {
  if (input.sseDropped) return true;
  if (input.httpStatus === 401) return true;
  if (input.httpStatus !== undefined) return false;
  if (input.aborted) return false;
  const err = input.error;
  if (!(err instanceof Error)) return false;
  if (err.name === "AbortError" || err.name === "TimeoutError" || err.name === "ApiError") return false;
  return err instanceof TypeError;
}

// F6.5 (C, critério 8): separa os ids de aviso por ciclo de conexão para não descartar id=1 de um processo novo.
export function createToastDedupeState(epoch = 0): ToastDedupeState {
  return { epoch, seen: new Set<string>() };
}

export function resetToastDedupe(state: ToastDedupeState): ToastDedupeState {
  return { epoch: state.epoch + 1, seen: new Set<string>() };
}

export function acceptToast(
  state: ToastDedupeState,
  rawId: unknown,
): { accepted: boolean; key: string; next: ToastDedupeState } {
  if (rawId == null || rawId === "") {
    return { accepted: true, key: `u-${state.epoch}-${Date.now()}-${Math.random()}`, next: state };
  }
  const key = `e${state.epoch}:t${String(rawId)}`;
  if (state.seen.has(key)) return { accepted: false, key, next: state };
  const nextSeen = new Set(state.seen);
  nextSeen.add(key);
  return { accepted: true, key, next: { epoch: state.epoch, seen: nextSeen } };
}

let cachedConn: ServiceConnection | null = null;
let inFlightTauriConn: Promise<ServiceConnection> | null = null;
let lastTauriError: string | null = null;
const tauriErrorListeners = new Set<(err: string | null) => void>();

export function isTauriShell(): boolean {
  return typeof window !== "undefined" && Boolean(window.__TAURI_INTERNALS__?.invoke);
}

export function getTauriServiceError(): string | null {
  return lastTauriError;
}

export function onTauriServiceError(listener: (err: string | null) => void): () => void {
  tauriErrorListeners.add(listener);
  return () => { tauriErrorListeners.delete(listener); };
}

function setTauriServiceError(next: string | null): void {
  if (lastTauriError === next) return;
  lastTauriError = next;
  for (const fn of [...tauriErrorListeners]) {
    try { fn(next); } catch { /* listener isolado */ }
  }
}

function normalizeTauriError(err: unknown): string {
  if (typeof err === "string" && err.trim()) return err.trim();
  if (err instanceof Error && err.message.trim()) return err.message.trim();
  return "Não foi possível conectar ao serviço local.";
}

async function invokeServiceCommand(cmd: "get_service_info" | "retry_service"): Promise<ServiceConnection> {
  const invoke = window.__TAURI_INTERNALS__?.invoke;
  if (!invoke) throw new ServiceInfoError("Casca Tauri indisponível.");
  try {
    const info = await invoke<{ url: string; token: string }>(cmd);
    if (!info?.url || !info?.token) {
      throw new ServiceInfoError("O serviço local retornou conexão incompleta.");
    }
    const conn: ServiceConnection = { baseUrl: info.url.replace(/\/$/, ""), token: info.token };
    cachedConn = conn;
    setTauriServiceError(null);
    return conn;
  } catch (err) {
    cachedConn = null;
    const msg = normalizeTauriError(err);
    setTauriServiceError(msg);
    throw err instanceof ServiceInfoError ? err : new ServiceInfoError(msg);
  }
}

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

  if (isTauriShell()) {
    // F6.5 (C): dentro da casca, conexão vem só de `get_service_info`, sem fallback nem cache em erro.
    if (!inFlightTauriConn) {
      inFlightTauriConn = invokeServiceCommand("get_service_info").finally(() => {
        inFlightTauriConn = null;
      });
    }
    return inFlightTauriConn;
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

export function invalidateConnection(): void {
  cachedConn = null;
}

export function setManualConnection(baseUrl: string, token: string): void {
  const clean = baseUrl.replace(/\/$/, "");
  sessionStorage.setItem("listener_url", clean);
  sessionStorage.setItem("listener_token", token);
  cachedConn = { baseUrl: clean, token };
}

export async function retryTauriService(): Promise<ServiceConnection> {
  cachedConn = null;
  return invokeServiceCommand("retry_service");
}
