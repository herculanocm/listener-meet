import { ApiError } from "../api/client";
import { invalidateConnection, resolveConnection, shouldDiscardConnection } from "../api/connection";

const READ_METHODS = new Set(["GET", "HEAD"]);
const DEFAULT_GET_TIMEOUT_MS = 15_000;

export function downloadBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.style.display = "none";
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export async function copyTextWithHtml(plain: string, html?: string): Promise<void> {
  if (html && typeof ClipboardItem !== "undefined" && navigator.clipboard?.write) {
    try {
      const item = new ClipboardItem({
        "text/plain": new Blob([plain], { type: "text/plain" }),
        "text/html": new Blob([html], { type: "text/html" }),
      });
      await navigator.clipboard.write([item]);
      return;
    } catch {
      // fallback para texto puro quando o navegador bloquear ClipboardItem rico
    }
  }
  await navigator.clipboard.writeText(plain);
}

export async function copyImageBlob(blob: Blob, fallbackFilename: string): Promise<"copied" | "downloaded"> {
  if (typeof ClipboardItem !== "undefined" && navigator.clipboard?.write) {
    try {
      const mime = blob.type || "image/png";
      await navigator.clipboard.write([new ClipboardItem({ [mime]: blob })]);
      return "copied";
    } catch {
      // fallback automático para download quando o clipboard de imagem não estiver disponível (F6.13)
    }
  }
  downloadBlob(blob, fallbackFilename);
  return "downloaded";
}

export function parseContentDispositionFilename(header: string | null): string | null {
  if (!header) return null;
  const utf8Match = /filename\*\s*=\s*UTF-8''([^;]+)/i.exec(header);
  if (utf8Match?.[1]) {
    try { return decodeURIComponent(utf8Match[1].trim()); } catch { /* segue para filename= */ }
  }
  const plainMatch = /filename\s*=\s*"([^"]+)"|filename\s*=\s*([^;\s]+)/i.exec(header);
  return (plainMatch?.[1] || plainMatch?.[2] || "").trim() || null;
}

function readErrorMessage(text: string, status: number): string {
  try {
    const parsed = JSON.parse(text) as { error?: unknown };
    if (typeof parsed.error === "string" && parsed.error) return parsed.error;
  } catch { /* resposta não JSON */ }
  return `Erro HTTP ${status}`;
}

export interface FetchBlobInit {
  method?: string;
  body?: unknown;
  signal?: AbortSignal;
  timeoutMs?: number | null;
}

// Busca binária autenticada seguindo a regra F6.4: 15 s só em GET/HEAD e sem timeout curto em POST de exportação (F6.13)
export async function fetchAuthBlob(path: string, init: FetchBlobInit = {}): Promise<{ blob: Blob; filename: string | null }> {
  const method = (init.method ?? "GET").toUpperCase();
  const timeoutMs = init.timeoutMs !== undefined ? init.timeoutMs : (READ_METHODS.has(method) ? DEFAULT_GET_TIMEOUT_MS : null);
  const ctrl = new AbortController();
  const onAbort = () => ctrl.abort(init.signal?.reason);
  if (init.signal?.aborted) throw new DOMException("Requisição abortada", "AbortError");
  init.signal?.addEventListener("abort", onAbort, { once: true });
  const timer = timeoutMs === null ? null : window.setTimeout(
    () => ctrl.abort(new DOMException(`Tempo limite de ${Math.round(timeoutMs / 1000)} s excedido`, "TimeoutError")),
    timeoutMs,
  );
  try {
    const conn = await resolveConnection();
    const headers = new Headers();
    if (conn.token) headers.set("Authorization", `Bearer ${conn.token}`);
    let body: string | undefined;
    if (init.body !== undefined) {
      headers.set("Content-Type", "application/json");
      body = JSON.stringify(init.body);
    }
    const res = await fetch(`${conn.baseUrl}${path}`, { method, headers, body, signal: ctrl.signal });
    if (!res.ok) {
      const msg = readErrorMessage(await res.text(), res.status);
      if (shouldDiscardConnection({ httpStatus: res.status })) invalidateConnection();
      throw new ApiError(res.status, msg);
    }
    return { blob: await res.blob(), filename: parseContentDispositionFilename(res.headers.get("Content-Disposition")) };
  } catch (err) {
    if (shouldDiscardConnection({ error: err, aborted: ctrl.signal.aborted })) invalidateConnection();
    throw err;
  } finally {
    if (timer !== null) window.clearTimeout(timer);
    init.signal?.removeEventListener("abort", onAbort);
  }
}
