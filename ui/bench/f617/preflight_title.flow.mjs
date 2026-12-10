// Fluxo CDP da F6.17 (U-233): sugestão automática do título pela janela do Teams no Pré-voo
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

function makeDevicesPayload(suggestedTitle) {
  return JSON.stringify({
    mics: [{ id: "mic-1", name: "Mic Teste", channels: 1, sample_rate: 16000, is_default: true }],
    outputs: [{ id: "out-1", name: "Fone Teste", is_default: true }],
    apps: [
      {
        pid: 4242,
        exe: "ms-teams.exe",
        title: `${suggestedTitle} | Microsoft Teams`,
        suggested_title: suggestedTitle,
        is_meeting: true,
        level: 0.42,
      },
    ],
    monitors: [{ key: "mon-1", label: "Monitor 1", width: 1920, height: 1080, primary: true }],
  });
}

function attachDevicesMock(cdp, sessionId, state) {
  const off = cdp.onEvent(async (m) => {
    if (m.sessionId !== sessionId || m.method !== "Fetch.requestPaused") return;
    const { requestId, request } = m.params;
    const url = request.url || "";
    if (url.includes("/api/devices")) {
      await cdp.send("Fetch.fulfillRequest", {
        requestId,
        responseCode: 200,
        responseHeaders: [{ name: "Content-Type", value: "application/json" }],
        body: Buffer.from(makeDevicesPayload(state.suggestedTitle), "utf-8").toString("base64"),
      }, sessionId);
    } else {
      await cdp.send("Fetch.continueRequest", { requestId }, sessionId);
    }
  });
  return off;
}

async function setTitleInput(cdp, sessionId, value) {
  await cdp.evalJs(sessionId, `(() => {
    const el = Array.from(document.querySelectorAll('input')).find((i) => (i.placeholder || '').includes('Alinhamento semanal'));
    if (!el) throw new Error('Input de Título não encontrado');
    const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
    set.call(el, ${JSON.stringify(value)});
    el.dispatchEvent(new Event('input', { bubbles: true }));
  })()`);
}

async function readTitleValue(cdp, sessionId) {
  return await cdp.evalJs(sessionId, `(() => {
    const el = Array.from(document.querySelectorAll('input')).find((i) => (i.placeholder || '').includes('Alinhamento semanal'));
    return el ? el.value : null;
  })()`);
}

async function clickRefreshDevices(cdp, sessionId) {
  await cdp.evalJs(sessionId, `(() => {
    const btn = Array.from(document.querySelectorAll('button')).find((b) => b.textContent?.includes('Atualizar'));
    if (btn) btn.click();
  })()`);
}

export default async function flow(cdp, ctx) {
  const enc = encodeURIComponent(ctx.token);
  const tab = await cdp.openTab(`${ctx.url}/#/about?token=${enc}`, 1200, 820);
  const state = { suggestedTitle: "Alinhamento semanal de produto" };
  await waitFor(() => cdp.evalJs(tab.sessionId, `Boolean(document.body.innerText.trim())`), 6000, "shell inicial carregado");
  await cdp.send("Fetch.enable", { patterns: [{ urlPattern: "*://127.0.0.1:*/api/devices*" }] }, tab.sessionId);
  const off = attachDevicesMock(cdp, tab.sessionId, state);
  try {
    await cdp.evalJs(tab.sessionId, `window.location.hash = '#/preflight?token=${enc}'`);
    await waitFor(() => cdp.evalJs(tab.sessionId, `document.body.innerText.includes("ms-teams.exe")`), 6000, "lista ms-teams.exe");

    // 1) Sistema inteiro: chip visível -> clique preenche + hint + Limpar
    await waitFor(() => cdp.evalJs(tab.sessionId, `Boolean(document.querySelector('[data-testid="preflight-window-title-chip"]'))`), 4000, "chip de título");
    await cdp.evalJs(tab.sessionId, `document.querySelector('[data-testid="preflight-window-title-chip"]').click()`);
    await waitFor(async () => (await readTitleValue(cdp, tab.sessionId)) === state.suggestedTitle, 3000, "título pelo chip");
    const hintShown = await cdp.evalJs(tab.sessionId, `Boolean(document.querySelector('[data-testid="preflight-auto-title-hint"]'))`);
    if (!hintShown) throw new Error("Indicação discreta não apareceu após aplicar chip");
    await cdp.evalJs(tab.sessionId, `document.querySelector('[data-testid="preflight-auto-title-clear"]').click()`);
    await waitFor(async () => (await readTitleValue(cdp, tab.sessionId)) === "", 3000, "limpeza do título");

    // 2) Clique no app ms-teams.exe com campo vazio -> preenchimento automático
    await cdp.evalJs(tab.sessionId, `(() => {
      const btn = Array.from(document.querySelectorAll('button')).find((b) => b.textContent?.includes('ms-teams.exe'));
      if (!btn) throw new Error('Botão ms-teams.exe ausente');
      btn.click();
    })()`);
    await waitFor(async () => (await readTitleValue(cdp, tab.sessionId)) === state.suggestedTitle, 3000, "título ao selecionar app");

    // 3) Digitação manual preservada mesmo após novo /api/devices com outro título
    await setTitleInput(cdp, tab.sessionId, "Meu título manual");
    state.suggestedTitle = "Outro assunto";
    await clickRefreshDevices(cdp, tab.sessionId);
    await waitFor(
      () => cdp.evalJs(tab.sessionId, `document.querySelector('[data-testid="preflight-window-title-chip"]')?.textContent?.includes('Outro assunto')`),
      5000, "chip atualizado sem sobrescrever texto manual",
    );
    const manualPreserved = (await readTitleValue(cdp, tab.sessionId)) === "Meu título manual";
    if (!manualPreserved) throw new Error("Título manual foi sobrescrito!");

    // 4) sourceHint (F5.7 hotkey.action) com campo vazio e Sistema inteiro -> seleciona Teams e preenche título
    await cdp.evalJs(tab.sessionId, `(() => {
      const btn = Array.from(document.querySelectorAll('button')).find((b) => b.textContent?.includes('Sistema inteiro'));
      if (btn) btn.click();
    })()`);
    await setTitleInput(cdp, tab.sessionId, "");
    await waitFor(async () => (await readTitleValue(cdp, tab.sessionId)) === "", 2000, "limpeza antes do sourceHint");
    const tabSender = await cdp.openTab(`${ctx.url}/#token=${enc}`, 640, 480);
    try {
      await cdp.evalJs(tabSender.sessionId, `new BroadcastChannel("listener-events").postMessage({
        name: "hotkey.action",
        data: { action: "start", source_exe: "ms-teams.exe", source_label: "Teams" }
      })`);
      try {
        await waitFor(async () => (await readTitleValue(cdp, tab.sessionId)) === "Outro assunto", 5000, "título via sourceHint");
      } catch (err) {
        const diag = await cdp.evalJs(tab.sessionId, `(() => {
          const el = Array.from(document.querySelectorAll('input')).find((i) => (i.placeholder || '').includes('Alinhamento semanal'));
          const selApp = Array.from(document.querySelectorAll('button')).find((b) => b.className.includes('bg-[var(--bg-selected)]'))?.textContent;
          return { title: el?.value, selApp, hasChip: Boolean(document.querySelector('[data-testid="preflight-window-title-chip"]')) };
        })()`);
        throw new Error(`${err.message} | diag=${JSON.stringify(diag)}`);
      }
    } finally {
      await cdp.closeTab(tabSender.targetId);
    }

    return { ok: true, chip_and_clear: true, click_app_autofill: true, manual_preserved: manualPreserved, source_hint_autofill: true };
  } finally {
    off();
    await cdp.send("Fetch.disable", {}, tab.sessionId).catch(() => {});
    await cdp.closeTab(tab.targetId);
  }
}
