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
    const url = request?.url || "";
    const method = request?.method || "GET";
    if (matcher(method, url)) {
      hits += 1;
      void cdp.send("Fetch.fulfillRequest", {
        requestId,
        responseCode: 500,
        responseHeaders: [{ name: "Content-Type", value: "application/json" }],
        body: Buffer.from(JSON.stringify({ error: "falha simulada 500" }), "utf-8").toString("base64"),
      }, sessionId).catch(() => {});
      return;
    }
    void cdp.send("Fetch.continueRequest", { requestId }, sessionId).catch(() => {});
  });
  return { getHits: () => hits, off };
}

async function testIslandStop500(cdp, ctx) {
  const enc = encodeURIComponent(ctx.token);
  const tab = await cdp.openTab(`${ctx.url}/overlay.html#/overlay/island?token=${enc}`, 420, 260);
  await cdp.send("Fetch.enable", { patterns: [{ urlPattern: "*api/recording/stop*" }] }, tab.sessionId);
  const trap = attach500Trap(cdp, tab.sessionId, (method, url) => method === "POST" && url.includes("/api/recording/stop"));
  try {
    await waitFor(
      () => cdp.evalJs(tab.sessionId, `Boolean(document.querySelector('button[title="Parar e salvar"]'))`),
      3000, "botão Parar na ilha",
    );
    const t0 = Date.now();
    await cdp.evalJs(tab.sessionId, `document.querySelector('button[title="Parar e salvar"]')?.click()`);
    const info = await waitFor(
      () => cdp.evalJs(tab.sessionId, `(() => {
        const el = document.querySelector('[data-testid="island-action-error"]');
        if (!el) return null;
        return { text: (el.textContent || "").trim(), role: el.getAttribute("role"), hasRetry: (el.textContent || "").includes("Tentar de novo") };
      })()`),
      1000, "alerta de erro ao parar na ilha",
    );
    const elapsedMs = Date.now() - t0;
    if (trap.getHits() < 1) throw new Error("POST /api/recording/stop não foi interceptado");
    if (info.role !== "alert" || !info.text.includes("Não foi possível parar a gravação") || !info.hasRetry) {
      throw new Error(`Formato U-220 inválido na ilha: ${JSON.stringify(info)}`);
    }
    return { elapsed_ms: elapsedMs, hits: trap.getHits(), text: info.text };
  } finally {
    trap.off();
    await cdp.send("Fetch.disable", {}, tab.sessionId).catch(() => {});
    await cdp.closeTab(tab.targetId);
  }
}

async function testMeetingMinutesAndDelete500(cdp, ctx) {
  const enc = encodeURIComponent(ctx.token);
  const tab = await cdp.openTab(`${ctx.url}/#/meetings/1?token=${enc}`, 1100, 760);
  await cdp.send("Fetch.enable", {
    patterns: [
      { urlPattern: "*api/meetings/1/summaries/minutes*" },
      { urlPattern: "*api/meetings/1" },
    ],
  }, tab.sessionId);
  const trap = attach500Trap(
    cdp, tab.sessionId,
    (method, url) =>
      (method === "PUT" && url.includes("/api/meetings/1/summaries/minutes")) ||
      (method === "DELETE" && /\/api\/meetings\/1(\?|$)/.test(url)),
  );
  try {
    await waitFor(
      () => cdp.evalJs(tab.sessionId, `Array.from(document.querySelectorAll("button")).some((b) => (b.textContent || "").includes("Editar"))`),
      4000, "botão Editar ata na reunião",
    );

    // 1) Salvar a ata com HTTP 500
    await cdp.evalJs(tab.sessionId, `Array.from(document.querySelectorAll("button")).find((b) => (b.textContent || "").trim() === "Editar")?.click()`);
    await waitFor(() => cdp.evalJs(tab.sessionId, `Boolean(document.querySelector("textarea"))`), 2000, "textarea da ata");
    await cdp.evalJs(tab.sessionId, `(() => {
      const ta = document.querySelector("textarea");
      const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value").set;
      setter.call(ta, "Rascunho preservado em falha 500");
      ta.dispatchEvent(new Event("input", { bubbles: true }));
    })()`);
    const tMin = Date.now();
    await cdp.evalJs(tab.sessionId, `Array.from(document.querySelectorAll("button")).find((b) => (b.textContent || "").includes("Salvar ata"))?.click()`);
    const minErr = await waitFor(
      () => cdp.evalJs(tab.sessionId, `(() => {
        const el = document.querySelector('[data-testid="meeting-action-error"]');
        if (!el || !(el.textContent || "").includes("salvar a ata")) return null;
        return { text: (el.textContent || "").trim(), draft: document.querySelector("textarea")?.value || "" };
      })()`),
      1000, "alerta de erro ao salvar a ata",
    );
    const minutesMs = Date.now() - tMin;
    if (!minErr.text.includes("Tentar de novo") || minErr.draft !== "Rascunho preservado em falha 500") {
      throw new Error(`Erro ou rascunho inválido ao salvar ata: ${JSON.stringify(minErr)}`);
    }

    // 2) Excluir reunião com HTTP 500
    await cdp.evalJs(tab.sessionId, `window.confirm = () => true; document.querySelector('button[title="Mais ações"]')?.click();`);
    await waitFor(
      () => cdp.evalJs(tab.sessionId, `Array.from(document.querySelectorAll("button")).some((b) => (b.textContent || "").includes("Excluir reunião"))`),
      2000, "item Excluir reunião no menu",
    );
    const tDel = Date.now();
    await cdp.evalJs(tab.sessionId, `Array.from(document.querySelectorAll("button")).find((b) => (b.textContent || "").includes("Excluir reunião"))?.click()`);
    const delErr = await waitFor(
      () => cdp.evalJs(tab.sessionId, `(() => {
        const el = document.querySelector('[data-testid="meeting-action-error"]');
        if (!el || !(el.textContent || "").includes("excluir a reunião")) return null;
        const hasTitle = Boolean(document.querySelector('input[aria-label="Título da reunião"]'));
        return { text: (el.textContent || "").trim(), hasTitle };
      })()`),
      1000, "alerta de erro ao excluir reunião",
    );
    const deleteMs = Date.now() - tDel;
    if (!delErr.text.includes("Tentar de novo") || !delErr.hasTitle) {
      throw new Error(`Erro ou estado inválido ao excluir reunião: ${JSON.stringify(delErr)}`);
    }

    return {
      minutes_elapsed_ms: minutesMs,
      delete_elapsed_ms: deleteMs,
      hits: trap.getHits(),
      minutes_text: minErr.text,
      delete_text: delErr.text,
    };
  } finally {
    trap.off();
    await cdp.send("Fetch.disable", {}, tab.sessionId).catch(() => {});
    await cdp.closeTab(tab.targetId);
  }
}

export default async function run(cdp, ctx) {
  const stopRes = await testIslandStop500(cdp, ctx);
  const meetingRes = await testMeetingMinutesAndDelete500(cdp, ctx);
  return { ok: true, stop_500: stopRes, meeting_500: meetingRes };
}
