import React from "react";
import { AskBasePage } from "../../src/pages/AskBasePage";
import { SettingsPage } from "../../src/pages/SettingsPage";
import { ModelsCard } from "../../src/components/ModelsCard";
import type { BenchContext } from "../harness";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function setReactInputValue(el: HTMLInputElement, value: string): void {
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set;
  setter?.call(el, value);
  el.dispatchEvent(new Event("input", { bubbles: true }));
}

function createMockBundle() {
  return {
    settings: [
      { key: "capture.chunk_seconds", label: "Duração do pedaço de áudio (s)", category: "capture", type: "float", value: "60", default: "60", scope: "next_recording", low: 5, high: 600, choices: null, advanced: false },
      { key: "pipeline.threshold", label: "Limiar de identificação", category: "processing", type: "float", value: "0.6", default: "0.6", scope: "now", low: 0.45, high: 0.75, choices: null, advanced: true },
    ],
    languages: [{ code: "pt", label: "Português" }],
    providers: [
      { id: "openai", kind: "openai", api_key: "", fast_model: "gpt-4o-mini", strong_model: "gpt-4o", model: "gpt-4o-mini", base_url: "", is_active_llm: false, is_active_embed: false, tested_at: null, latency_ms: null },
    ],
    hf_token: "",
    prompts: [],
    presets: [],
    me: {},
    storage: { total_bytes: 1024, main_bytes: 512, audio_bytes: 512, screen_bytes: 0, projected_monthly_bytes: 2048, disk_free_bytes: 10000, disk_total_bytes: 20000, files: [{ name: "main.db", kind: "main", bytes: 512 }], schema_version: 12 },
  };
}

function createAskFetchMock() {
  let failPost = true;
  return async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
    const method = (init?.method || "GET").toUpperCase();
    if (url.endsWith("/api/ask/threads") && method === "GET") return jsonResponse({ threads: [] });
    if (url.endsWith("/api/ask/threads") && method === "POST") return jsonResponse({ id: 1 });
    if (url.includes("/api/ask/threads/1/messages") && method === "POST") {
      if (failPost) {
        failPost = false;
        return jsonResponse({ error: "Nenhum provedor de IA ativo." }, 400);
      }
      return jsonResponse({
        thread: {
          messages: [
            { id: 1, role: "user", text: "Quais ações estão pendentes?", citations: [] },
            {
              id: 2, role: "assistant", text: "Resumo das pendências encontradas nas reuniões.",
              model: "gpt-4o-mini", cost_usd: 0.001, citations: [],
              trace: { rodadas: [{ n: 1, itens: [{ tipo: "consulta", sql: "SELECT 1", status: "ok", linhas: 1 }] }] },
            },
          ],
        },
      });
    }
    if (url.endsWith("/api/ask/threads/1")) return jsonResponse({ messages: [] });
    return jsonResponse({ error: `Rota não simulada: ${url}` }, 404);
  };
}

async function runAskBaseCheck(ctx: BenchContext) {
  let askRenderMs = 0;
  const mounted = await ctx.mountProfiled("ask-base", () => React.createElement(AskBasePage, { onOpenMeeting: () => {} }));
  await ctx.flush();

  const input = ctx.rootEl.querySelector("input") as HTMLInputElement | null;
  if (!input) throw new Error("Input do AskBasePage não encontrado");
  setReactInputValue(input, "Quais ações estão pendentes?");
  await ctx.flush();

  const sendBtn = Array.from(ctx.rootEl.querySelectorAll("button")).find((b) => b.textContent?.includes("Perguntar"));
  if (!sendBtn) throw new Error("Botão Perguntar não encontrado");

  askRenderMs = await ctx.measureMs(async () => {
    sendBtn.click();
    await new Promise((r) => setTimeout(r, 40));
    await ctx.flush();
  });

  const pendingEl = ctx.rootEl.querySelector("[data-testid='ask-pending-attempt']");
  const alertEl = ctx.rootEl.querySelector("[role='alert']");
  if (!pendingEl?.textContent?.includes("Quais ações estão pendentes?")) {
    throw new Error("AskBasePage não preservou a pergunta na conversa após erro");
  }
  if (input.value !== "Quais ações estão pendentes?") {
    throw new Error(`Input foi limpo antes do envio ter sucesso: ${input.value}`);
  }
  if (!alertEl?.textContent?.includes("Nenhum provedor de IA ativo.")) {
    throw new Error("InlineError esperado não apareceu no AskBasePage");
  }

  const retryBtn = Array.from(ctx.rootEl.querySelectorAll("button")).find((b) => b.textContent?.includes("Tentar de novo"));
  if (!retryBtn) throw new Error("Botão Tentar de novo não encontrado");
  retryBtn.click();
  await new Promise((r) => setTimeout(r, 40));
  await ctx.flush();

  const proseBox = ctx.rootEl.querySelector(".max-w-\\[72ch\\]");
  const bodyText = ctx.rootEl.textContent || "";
  const renders = mounted.renders();
  mounted.unmount();

  if (!proseBox || !bodyText.includes("Resumo das pendências") || !bodyText.includes("1 linha")) {
    throw new Error("Retry do AskBasePage, largura 72ch ou plural('1 linha') falhou");
  }
  return { ask_render_ms: askRenderMs, ask_renders: renders, ask_question_preserved: 1, ask_inline_error_shown: 1, ask_retry_recovered: 1, ask_prose_max_w_ch: 1 };
}

async function runSettingsCheck(ctx: BenchContext) {
  const bundle = createMockBundle();
  window.fetch = (async (input: RequestInfo | URL) => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
    if (url.endsWith("/api/settings")) return jsonResponse(bundle);
    if (url.endsWith("/api/about")) {
      return jsonResponse({ name: "listener-meet", version: "0.22.0", version_label: "v0.22.0", tagline: "Teste", author: "A", repository: "https://example.com", license: "MIT", donation_email: "a@b.c", pix_amount: "10", paypal_amount: "5", paypal_url: "https://example.com", python: "3.12", system: "linux", credits: [] });
    }
    return jsonResponse({ error: "Falha simulada" }, 500);
  }) as typeof fetch;

  const sMount = await ctx.mount(React.createElement(SettingsPage, { onThemeChange: () => {} }));
  await new Promise((r) => setTimeout(r, 40));
  await ctx.flush();

  const keysText = ctx.rootEl.textContent || "";
  if (!keysText.includes("OpenAI") || keysText.includes("Openai")) throw new Error("Nome OpenAI incorreto");
  if (keysText.includes("(CP5)") || keysText.includes("(CP8)") || keysText.includes("capture.chunk_seconds")) {
    throw new Error("Jargão técnico ou chave visível antes de abrir Avançado");
  }

  const captureBtn = Array.from(ctx.rootEl.querySelectorAll("button")).find((b) => b.textContent?.includes("Captura & Tela"));
  captureBtn?.click();
  await ctx.flush();
  const beforeAdv = ctx.rootEl.textContent || "";
  if (beforeAdv.includes("capture.chunk_seconds")) throw new Error("Chave capture.chunk_seconds visível antes de expandir Avançado");

  const advBtn = Array.from(ctx.rootEl.querySelectorAll("button")).find((b) => b.textContent?.includes("Avançado"));
  advBtn?.click();
  await ctx.flush();
  const afterAdv = ctx.rootEl.textContent || "";
  sMount.unmount();
  if (!afterAdv.includes("capture.chunk_seconds")) throw new Error("Chave capture.chunk_seconds não apareceu após expandir Avançado");

  const mMount = await ctx.mount(React.createElement(ModelsCard, {}));
  await new Promise((r) => setTimeout(r, 40));
  await ctx.flush();
  const modelsAlert = ctx.rootEl.querySelector("[role='alert']");
  mMount.unmount();
  if (!modelsAlert) throw new Error("ModelsCard não exibiu InlineError quando /api/models/status falhou");

  return { settings_jargon_hidden: 1, settings_advanced_reveals_key: 1, models_error_shown: 1 };
}

// Bench 1K: valida preservação da pergunta + InlineError no AskBasePage, U-214 e U-215 (F6.3, 1K.1, 1K.2)
export default async function run(ctx: BenchContext): Promise<Record<string, number>> {
  const origFetch = window.fetch;
  try {
    window.fetch = createAskFetchMock() as typeof fetch;
    const askMetrics = await runAskBaseCheck(ctx);
    const settingsMetrics = await runSettingsCheck(ctx);
    return { ...askMetrics, ...settingsMetrics };
  } finally {
    window.fetch = origFetch;
  }
}
