// Fluxo F6.7 (Critério 2 e U-220): HTTP 500 em parar (ilha), salvar a ata e excluir reunião mostra erro em <= 1 s.
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function waitFor(fn, timeoutMs, label) {
  const deadline = Date.now() + timeoutMs;
  let last;
  while (Date.now() < deadline) {
    last = await fn();
    if (last) return last;
    await sleep(30);
  }
  throw new Error(`Timeout aguardando ${label} (último valor: ${JSON.stringify(last)})`);
}

function attach500Trap(cdp, sessionId, matcher) {
  let hits = 0;
  const off = cdp.onEvent((m) => {
    if (m.sessionId !== sessionId || m.method !== "Fetch.requestPaused") return;
    const { requestId, request } = m.params;
    if (matcher(request?.method || "GET", request?.url || "")) {
      hits += 1;
      void cdp.send("Fetch.fulfillRequest", {
        requestId, responseCode: 500, responseHeaders: [{ name: "Content-Type", value: "application/json" }],
        body: Buffer.from(JSON.stringify({ error: "falha simulada 500" }), "utf-8").toString("base64"),
      }, sessionId).catch(() => {});
      return;
    }
    void cdp.send("Fetch.continueRequest", { requestId }, sessionId).catch(() => {});
  });
  return { getHits: () => hits, off };
}

async function testIslandStop500(cdp, ctx) {
  const tab = await cdp.openTab(`${ctx.url}/overlay.html#/overlay/island?token=${encodeURIComponent(ctx.token)}`, 420, 260);
  await cdp.send("Fetch.enable", { patterns: [{ urlPattern: "*api/recording/stop*" }] }, tab.sessionId);
  const trap = attach500Trap(cdp, tab.sessionId, (method, url) => method === "POST" && url.includes("/api/recording/stop"));
  try {
    await waitFor(() => cdp.evalJs(tab.sessionId, `Boolean(document.querySelector('button[title="Parar e salvar"]'))`), 3000, "botão Parar na ilha");
    const t0 = Date.now();
    await cdp.evalJs(tab.sessionId, `document.querySelector('button[title="Parar e salvar"]')?.click()`);
    const info = await waitFor(
      () => cdp.evalJs(tab.sessionId, `(() => {
        const el = document.querySelector('[data-testid="island-action-error"]');
        return el ? { text: (el.textContent || "").trim(), role: el.getAttribute("role"), hasRetry: (el.textContent || "").includes("Tentar de novo") } : null;
      })()`),
      1000, "alerta de erro ao parar na ilha",
    );
    if (trap.getHits() < 1 || info.role !== "alert" || !info.text.includes("Não foi possível parar a gravação") || !info.hasRetry) {
      throw new Error(`Formato U-220 inválido na ilha: ${JSON.stringify(info)}`);
    }
    return { elapsed_ms: Date.now() - t0, hits: trap.getHits(), text: info.text };
  } finally {
    trap.off();
    await cdp.send("Fetch.disable", {}, tab.sessionId).catch(() => {});
    await cdp.closeTab(tab.targetId);
  }
}

async function runMinutes500Step(cdp, sessionId) {
  await cdp.evalJs(sessionId, `Array.from(document.querySelectorAll("button")).find((b) => (b.textContent || "").trim() === "Editar")?.click()`);
  await waitFor(() => cdp.evalJs(sessionId, `Boolean(document.querySelector("textarea"))`), 2000, "textarea da ata");
  await cdp.evalJs(sessionId, `(() => {
    const ta = document.querySelector("textarea");
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value").set.call(ta, "Rascunho preservado em falha 500");
    ta.dispatchEvent(new Event("input", { bubbles: true }));
  })()`);
  const t0 = Date.now();
  await cdp.evalJs(sessionId, `Array.from(document.querySelectorAll("button")).find((b) => (b.textContent || "").includes("Salvar ata"))?.click()`);
  const res = await waitFor(
    () => cdp.evalJs(sessionId, `(() => {
      const el = document.querySelector('[data-testid="meeting-action-error"]');
      return el && (el.textContent || "").includes("salvar a ata") ? { text: (el.textContent || "").trim(), draft: document.querySelector("textarea")?.value || "" } : null;
    })()`),
    1000, "alerta de erro ao salvar a ata",
  );
  if (!res.text.includes("Tentar de novo") || res.draft !== "Rascunho preservado em falha 500") {
    throw new Error(`Erro ou rascunho inválido ao salvar ata: ${JSON.stringify(res)}`);
  }
  return { minutes_elapsed_ms: Date.now() - t0, minutes_text: res.text };
}

async function runDelete500Step(cdp, sessionId) {
  await cdp.evalJs(sessionId, `document.querySelector('button[title="Mais ações"]')?.click();`);
  await waitFor(() => cdp.evalJs(sessionId, `Array.from(document.querySelectorAll("button")).some((b) => (b.textContent || "").includes("Excluir reunião"))`), 2000, "item Excluir reunião");
  await cdp.evalJs(sessionId, `Array.from(document.querySelectorAll("button")).find((b) => (b.textContent || "").includes("Excluir reunião"))?.click()`);
  await waitFor(() => cdp.evalJs(sessionId, `Boolean(document.querySelector('[data-testid="confirm-action-modal"] [data-confirm-accept="true"]'))`), 2000, "modal de confirmação de exclusão");
  const t0 = Date.now();
  await cdp.evalJs(sessionId, `document.querySelector('[data-testid="confirm-action-modal"] [data-confirm-accept="true"]')?.click()`);
  const res = await waitFor(
    () => cdp.evalJs(sessionId, `(() => {
      const el = document.querySelector('[data-testid="meeting-action-error"]');
      return el && (el.textContent || "").includes("excluir a reunião")
        ? { text: (el.textContent || "").trim(), hasTitle: Boolean(document.querySelector('input[aria-label="Título da reunião"]')) } : null;
    })()`),
    1000, "alerta de erro ao excluir reunião",
  );
  if (!res.text.includes("Tentar de novo") || !res.hasTitle) {
    throw new Error(`Erro ou estado inválido ao excluir reunião: ${JSON.stringify(res)}`);
  }
  return { delete_elapsed_ms: Date.now() - t0, delete_text: res.text };
}

async function testMeetingMinutesAndDelete500(cdp, ctx) {
  const tab = await cdp.openTab(`${ctx.url}/#/meetings/1?token=${encodeURIComponent(ctx.token)}`, 1100, 760);
  await cdp.send("Fetch.enable", { patterns: [{ urlPattern: "*api/meetings/1/summaries/minutes*" }, { urlPattern: "*api/meetings/1" }] }, tab.sessionId);
  const trap = attach500Trap(
    cdp, tab.sessionId,
    (method, url) => (method === "PUT" && url.includes("/api/meetings/1/summaries/minutes")) || (method === "DELETE" && /\/api\/meetings\/1(\?|$)/.test(url)),
  );
  try {
    await waitFor(() => cdp.evalJs(tab.sessionId, `Array.from(document.querySelectorAll("button")).some((b) => (b.textContent || "").includes("Editar"))`), 4000, "botão Editar ata");
    const minRes = await runMinutes500Step(cdp, tab.sessionId);
    const delRes = await runDelete500Step(cdp, tab.sessionId);
    return { ...minRes, ...delRes, hits: trap.getHits() };
  } finally {
    trap.off();
    await cdp.send("Fetch.disable", {}, tab.sessionId).catch(() => {});
    await cdp.closeTab(tab.targetId);
  }
}

export default async function run(cdp, ctx) {
  return { ok: true, stop_500: await testIslandStop500(cdp, ctx), meeting_500: await testMeetingMinutesAndDelete500(cdp, ctx) };
}
