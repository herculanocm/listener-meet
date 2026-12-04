// Fluxo F6.10 (Critério 4): seletor de modelo de ata no Pré-voo, regeneração na reunião e edição/reset nas Configurações (U-224).
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function waitFor(fn, timeoutMs, label) {
  const deadline = Date.now() + timeoutMs;
  let last;
  while (Date.now() < deadline) {
    last = await fn();
    if (last) return last;
    await sleep(40);
  }
  throw new Error(`Timeout aguardando ${label} (último valor: ${JSON.stringify(last)})`);
}

function fulfillJson(cdp, sessionId, requestId, obj) {
  return cdp.send("Fetch.fulfillRequest", {
    requestId, responseCode: 200, responseHeaders: [{ name: "Content-Type", value: "application/json" }],
    body: Buffer.from(JSON.stringify(obj), "utf-8").toString("base64"),
  }, sessionId).catch(() => {});
}

export default async function run(cdp, ctx) {
  const tab = await cdp.openTab(`${ctx.url}/#/preflight?token=${encodeURIComponent(ctx.token)}`, 1100, 740);
  const state = { generateBody: null };
  await cdp.send("Fetch.enable", { patterns: [{ urlPattern: "*://127.0.0.1:*/api/meetings/1/generate*" }] }, tab.sessionId);
  const off = cdp.onEvent((m) => {
    if (m.sessionId !== tab.sessionId || m.method !== "Fetch.requestPaused") return;
    state.generateBody = JSON.parse(m.params.request.postData || "{}");
    void fulfillJson(cdp, tab.sessionId, m.params.requestId, { request_id: 1, job_id: 1, waiting: false, outcome: "queued", refused: "" });
  });

  try {
    // 1. Pré-voo: seletor de modelo de ata
    await waitFor(() => cdp.evalJs(tab.sessionId, `Boolean(document.querySelector('[data-testid="preflight-minutes-template"]'))`), 6000, "seletor no Pré-voo");
    const preflightVal = await cdp.evalJs(tab.sessionId, `(() => {
      const s = document.querySelector('[data-testid="preflight-minutes-template"]');
      const setter = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value").set;
      setter.call(s, "one_on_one");
      s.dispatchEvent(new Event("change", { bubbles: true }));
      return s.value;
    })()`);

    // 2. Reunião aberta: trocar para "tecnica" e acionar "Gerar de novo" (ou gerar)
    await cdp.evalJs(tab.sessionId, `window.location.hash = "#/meetings/1";`);
    await waitFor(() => cdp.evalJs(tab.sessionId, `Boolean(document.querySelector('[data-testid="meeting-minutes-template"]'))`), 6000, "seletor na reunião");
    await cdp.evalJs(tab.sessionId, `(() => {
      const s = document.querySelector('[data-testid="meeting-minutes-template"]');
      const setter = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value").set;
      setter.call(s, "tecnica");
      s.dispatchEvent(new Event("change", { bubbles: true }));
    })()`);
    await cdp.evalJs(tab.sessionId, `(document.querySelector('[data-testid="minutes-regenerate-btn"]') || document.querySelector('[data-testid="minutes-generate-btn"]'))?.click();`);
    await waitFor(() => Promise.resolve(state.generateBody), 5000, "POST /api/meetings/1/generate");

    // 3. Configurações -> Prompts -> Ata e ações: editar e restaurar modelo real contra o serviço
    await cdp.evalJs(tab.sessionId, `window.location.hash = "#/settings";`);
    await waitFor(() => cdp.evalJs(tab.sessionId, `Array.from(document.querySelectorAll("button")).some((b) => (b.textContent || "").includes("Prompts"))`), 6000, "aba Prompts");
    await cdp.evalJs(tab.sessionId, `Array.from(document.querySelectorAll("button")).find((b) => (b.textContent || "").includes("Prompts"))?.click();`);
    await waitFor(() => cdp.evalJs(tab.sessionId, `Array.from(document.querySelectorAll("button")).some((b) => (b.textContent || "").includes("Ata e ações"))`), 6000, "prompt Ata e ações");
    await cdp.evalJs(tab.sessionId, `Array.from(document.querySelectorAll("button")).find((b) => (b.textContent || "").includes("Ata e ações"))?.click();`);
    await waitFor(() => cdp.evalJs(tab.sessionId, `Boolean(document.querySelector('[data-testid="tpl-tab-tecnica"]'))`), 6000, "card Modelos de ata");
    await cdp.evalJs(tab.sessionId, `document.querySelector('[data-testid="tpl-tab-tecnica"]')?.click();`);
    await cdp.evalJs(tab.sessionId, `(() => {
      const t = document.querySelector('[data-testid="tpl-guidance-input"]');
      const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value").set;
      setter.call(t, "Foco custom F6.10 em ADRs.");
      t.dispatchEvent(new Event("input", { bubbles: true }));
    })()`);
    await cdp.evalJs(tab.sessionId, `document.querySelector('[data-testid="tpl-save-btn"]')?.click();`);
    await waitFor(() => cdp.evalJs(tab.sessionId, `Boolean(document.querySelector('[data-testid="tpl-reset-btn"]:not(:disabled)'))`), 5000, "botão Restaurar padrão habilitado");
    await cdp.evalJs(tab.sessionId, `document.querySelector('[data-testid="tpl-reset-btn"]')?.click();`);
    await waitFor(() => cdp.evalJs(tab.sessionId, `Boolean(document.querySelector('[data-testid="tpl-reset-btn"]')?.disabled)`), 5000, "restauração concluída");

    if (preflightVal !== "one_on_one" || state.generateBody?.template !== "tecnica") {
      throw new Error(`Modelo divergente: preflight=${preflightVal}, generate=${JSON.stringify(state.generateBody)}`);
    }
    return { ok: true, preflight_template: preflightVal, generate_template: state.generateBody.template, settings_save_and_reset: true };
  } finally {
    off();
    await cdp.closeTab(tab.targetId);
  }
}
