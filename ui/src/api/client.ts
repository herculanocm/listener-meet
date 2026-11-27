export interface ServiceConnection {
  baseUrl: string;
  token: string;
}

declare global {
  interface Window {
    __TAURI_INTERNALS__?: {
      invoke: <T>(cmd: string, args?: Record<string, unknown>) => Promise<T>;
    };
  }
}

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
    const cleanHash = window.location.hash.replace(/([#&])(token|url)=[^&]+/g, "").replace(/^#&/, "#");
    window.history.replaceState(null, "", window.location.pathname + (cleanHash === "#" ? "" : cleanHash));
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

export async function apiRequest<T>(path: string, init: RequestInit = {}): Promise<T> {
  const conn = await resolveConnection();
  const headers = new Headers(init.headers);
  if (conn.token) headers.set("Authorization", `Bearer ${conn.token}`);
  if (init.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const res = await fetch(`${conn.baseUrl}${path}`, { ...init, headers });
  const text = await res.text();
  const data = text ? JSON.parse(text) : {};
  if (!res.ok) {
    throw new Error(data?.error || `Erro HTTP ${res.status}`);
  }
  return data as T;
}

export const api = {
  get: <T>(path: string) => apiRequest<T>(path, { method: "GET" }),
  post: <T>(path: string, body?: unknown) =>
    apiRequest<T>(path, { method: "POST", body: body !== undefined ? JSON.stringify(body) : "{}" }),
  patch: <T>(path: string, body: unknown) =>
    apiRequest<T>(path, { method: "PATCH", body: JSON.stringify(body) }),
  put: <T>(path: string, body: unknown) =>
    apiRequest<T>(path, { method: "PUT", body: JSON.stringify(body) }),
  del: <T>(path: string) => apiRequest<T>(path, { method: "DELETE" }),
};

export async function authMediaUrl(path: string): Promise<string> {
  const conn = await resolveConnection();
  const sep = path.includes("?") ? "&" : "?";
  return `${conn.baseUrl}${path}${sep}token=${encodeURIComponent(conn.token)}`;
}

export async function subscribeEvents(onEvent: (name: string, data: Record<string, unknown>) => void): Promise<() => void> {
  const url = await authMediaUrl("/api/events");
  const es = new EventSource(url);
  const names = [
    "recording.state",
    "recording.tick",
    "recording.marker",
    "recording.stopped",
    "recording.cancelled",
    "screen.state",
    "live.caption",
    "live.state",
    "partial.state",
    "partial.updated",
    "suggest.screen",
    "suggest.option",
    "suggest.done",
    "suggest.rated",
    "suggest.state",
    "suggest.hint",
    "queue.changed",
    "meetings.changed",
    "settings.changed",
    "toast",
    "call.detected",
    "call.dismissed",
    "hotkey.action",
    "export.progress",
    "models.prepare",
  ];
  for (const name of names) {
    es.addEventListener(name, (ev) => {
      try {
        onEvent(name, JSON.parse((ev as MessageEvent).data));
      } catch {
        // ignora evento malformado
      }
    });
  }
  return () => es.close();
}

export async function invokeTauri<T>(cmd: string, args?: Record<string, unknown>): Promise<T | null> {
  if (!window.__TAURI_INTERNALS__?.invoke) return null;
  return window.__TAURI_INTERNALS__.invoke<T>(cmd, args);
}
