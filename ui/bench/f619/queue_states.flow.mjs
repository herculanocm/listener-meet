// Fluxo CDP da F6.19 (U-237 a U-241): request_states e escolha de modo na ata, revisão antecipada pós-match,
// seletor de idioma atômico com cancelamento, selo "cancelando…" na fila e cartão Índice da busca em Configurações.
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function waitFor(fn, timeoutMs = 6000, label = "condição") {
  const end = Date.now() + timeoutMs;
  while (Date.now() < end) {
    const val = await fn();
    if (val) return val;
    await sleep(60);
  }
  throw new Error(`Timeout aguardando ${label}`);
}

async function checkAtomicLanguageSwitch(cdp, sessionId) {
  await waitFor(
    () => cdp.evalJs(sessionId, `Boolean(document.querySelector('[data-testid="meeting-language-select"]'))`),
    6000, "seletor de idioma da reunião (U-239)",
  );
  await cdp.evalJs(sessionId, `(() => {
    const sel = document.querySelector('[data-testid="meeting-language-select"]');
    sel.value = 'en';
    sel.dispatchEvent(new Event('change', { bubbles: true }));
  })()`);
  await waitFor(
    () => cdp.evalJs(sessionId, `Boolean(document.querySelector('[data-testid="meeting-pending-language"]'))`),
    5000, "selo de idioma pendente (U-239)",
  );
  await cdp.evalJs(sessionId, `document.querySelector('[data-testid="meeting-cancel-language-btn"]').click()`);
  await waitFor(
    () => cdp.evalJs(sessionId, `!document.querySelector('[data-testid="meeting-pending-language"]')`),
    5000, "remoção do selo após cancelar troca de idioma",
  );
}

async function installMeetingMock(cdp, sessionId, baseDetail, getMode) {
  await cdp.send("Fetch.enable", {
    patterns: [{ urlPattern: "*://127.0.0.1:*/api/meetings/1" }, { urlPattern: "*://127.0.0.1:*/api/meetings/1/transcript*" }],
  }, sessionId);
  return cdp.onEvent(async (m) => {
    if (m.sessionId !== sessionId || m.method !== "Fetch.requestPaused") return;
    const { requestId, request } = m.params;
    const url = request.url || "";
    const mode = getMode();
    if (url.endsWith("/api/meetings/1")) {
      const custom = mode === "deferred_minutes"
        ? {
            ...baseDetail, pending_voices: 2, summaries: {},
            request_states: {
              minutes: { state: "pedido", when: null, error: "", reasons: [], custom: [] },
              summary: { state: "falhou", when: null, error: "timeout simulado", reasons: [], custom: ["executive"] },
            },
          }
        : { ...baseDetail, status: "gravada", total_voices: 3, pending_voices: 2 };
      await cdp.send("Fetch.fulfillRequest", {
        requestId, responseCode: 200, responseHeaders: [{ name: "Content-Type", value: "application/json" }],
        body: Buffer.from(JSON.stringify(custom), "utf-8").toString("base64"),
      }, sessionId);
    } else if (mode === "early_voices" && url.includes("/transcript")) {
      await cdp.send("Fetch.fulfillRequest", {
        requestId, responseCode: 200, responseHeaders: [{ name: "Content-Type", value: "application/json" }],
        body: Buffer.from(JSON.stringify({ meeting_id: 1, has_revised: false, rows: [] }), "utf-8").toString("base64"),
      }, sessionId);
    } else {
      await cdp.send("Fetch.continueRequest", { requestId }, sessionId);
    }
  });
}

async function testLanguageAndRequestStates(cdp, ctx) {
  const enc = encodeURIComponent(ctx.token);
  const tab = await cdp.openTab(`${ctx.url}/#/meeting/1?token=${enc}`, 1280, 820);
  try {
    await checkAtomicLanguageSwitch(cdp, tab.sessionId);
    const realRes = await fetch(`${ctx.url}/api/meetings/1`, { headers: { Authorization: `Bearer ${ctx.token}` } });
    const baseDetail = await realRes.json();
    let mode = "deferred_minutes";
    const off = await installMeetingMock(cdp, tab.sessionId, baseDetail, () => mode);
    try {
      await cdp.evalJs(tab.sessionId, `window.location.hash = '#/meetings?token=${enc}'`);
      await sleep(120);
      await cdp.evalJs(tab.sessionId, `window.location.hash = '#/meeting/1?token=${enc}'`);
      await waitFor(
        () => cdp.evalJs(tab.sessionId, `Boolean(document.querySelector('[data-testid="request-force-now-minutes"]') && document.querySelector('[data-testid="request-retry-summary"]') && document.querySelector('[data-testid="minutes-generate-wait-btn"]') && document.querySelector('[data-testid="minutes-generate-now-btn"]'))`),
        5000, "banners request_states e botões de modo da ata (U-237)",
      );
      mode = "early_voices";
      await cdp.evalJs(tab.sessionId, `window.location.hash = '#/meetings?token=${enc}'`);
      await sleep(120);
      await cdp.evalJs(tab.sessionId, `window.location.hash = '#/meeting/1?token=${enc}'`);
      await waitFor(
        () => cdp.evalJs(tab.sessionId, `Boolean(document.querySelector('[data-testid="early-voice-review-banner"]') && document.querySelector('[data-testid="early-voice-review-btn"]'))`),
        5000, "banner de revisão antecipada pós-match (U-238)",
      );
    } finally {
      off();
      await cdp.send("Fetch.disable", {}, tab.sessionId).catch(() => {});
    }
    return { u237_u238_u239_ok: true };
  } finally {
    await cdp.closeTab(tab.targetId);
  }
}

async function checkCancellingRow(cdp, sessionId, enc) {
  await cdp.send("Fetch.enable", { patterns: [{ urlPattern: "*://127.0.0.1:*/api/queue" }] }, sessionId);
  const off = cdp.onEvent(async (m) => {
    if (m.sessionId !== sessionId || m.method !== "Fetch.requestPaused") return;
    const payload = {
      paused_manual: true, active_count: 1, index_active_count: 0,
      jobs: [{
        id: 901, meeting_id: 1, meeting_title: "Reunião em cancelamento", kind: "meeting",
        kind_label: "Processamento", status: "rodando", step: "transcribe_r",
        step_label: "transcrevendo a reunião", progress: 0.62, cancel_requested: true,
        error: null, attempts: 0, created_at: new Date().toISOString(),
      }],
    };
    await cdp.send("Fetch.fulfillRequest", {
      requestId: m.params.requestId, responseCode: 200,
      responseHeaders: [{ name: "Content-Type", value: "application/json" }],
      body: Buffer.from(JSON.stringify(payload), "utf-8").toString("base64"),
    }, sessionId);
  });
  try {
    await cdp.evalJs(sessionId, `window.location.hash = '#/activity?token=${enc}'`);
    await waitFor(
      () => cdp.evalJs(sessionId, `(() => {
        const badge = document.querySelector('[data-testid="job-cancelling-901"]');
        const btn = document.querySelector('[data-testid="job-cancel-btn-901"]');
        return Boolean(badge && badge.textContent?.includes('cancelando') && btn && btn.disabled);
      })()`),
      5000, "selo cancelando… e botão Cancelar desabilitado (U-240)",
    );
  } finally {
    off();
    await cdp.send("Fetch.disable", {}, sessionId).catch(() => {});
  }
}

async function testActivityCancellingAndRagCard(cdp, ctx) {
  const enc = encodeURIComponent(ctx.token);
  const tab = await cdp.openTab(`${ctx.url}/#/settings?token=${enc}`, 1280, 820);
  try {
    await waitFor(
      () => cdp.evalJs(tab.sessionId, `Boolean(document.querySelector('[data-settings-cat="search"]'))`),
      6000, "categoria Busca & Banco",
    );
    await cdp.evalJs(tab.sessionId, `document.querySelector('[data-settings-cat="search"]').click()`);
    await waitFor(
      () => cdp.evalJs(tab.sessionId, `Boolean(document.querySelector('[data-testid="rag-index-card"]') && document.querySelector('[data-testid="rag-complete-btn"]') && document.querySelector('[data-testid="rag-reindex-btn"]'))`),
      5000, "cartão Índice da busca (U-241)",
    );
    await cdp.evalJs(tab.sessionId, `document.querySelector('[data-testid="rag-complete-btn"]').click()`);
    await sleep(250);
    await checkCancellingRow(cdp, tab.sessionId, enc);
    return { u240_u241_ok: true };
  } finally {
    await cdp.closeTab(tab.targetId);
  }
}

export default async function flow(cdp, ctx) {
  const m = await testLanguageAndRequestStates(cdp, ctx);
  const q = await testActivityCancellingAndRagCard(cdp, ctx);
  return { ok: true, ...m, ...q };
}
