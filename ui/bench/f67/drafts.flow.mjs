// Fluxo F6.7 (Critério 4, U-221 e regressão B3): rascunho nas Configurações sobrevive à recarga, PATCH envia só o alterado, memorando não deixa ponto U-221 preso, e Pré-voo guarda rascunho.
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

function attachSettingsPatchSpy(cdp, sessionId) {
  const patches = [];
  const off = cdp.onEvent((m) => {
    if (m.sessionId !== sessionId || m.method !== "Fetch.requestPaused") return;
    const { requestId, request } = m.params;
    if (request?.method === "PATCH" && (request?.url || "").includes("/api/settings")) {
      try { patches.push(JSON.parse(request.postData || "{}")); } catch { patches.push({ raw: request.postData }); }
    }
    void cdp.send("Fetch.continueRequest", { requestId }, sessionId).catch(() => {});
  });
  return { patches, off };
}

async function verifyMemoSaveNoStuckDot(cdp, sessionId) {
  await cdp.evalJs(sessionId, `document.querySelector('[data-settings-cat="prompts"]')?.click()`);
  await waitFor(
    () => cdp.evalJs(sessionId, `Array.from(document.querySelectorAll("section button")).some((b) => (b.textContent || "").includes("Ata"))`),
    3000, "item Ata na lista de prompts",
  );
  await cdp.evalJs(sessionId, `Array.from(document.querySelectorAll("section button")).find((b) => (b.textContent || "").includes("Ata"))?.click()`);
  await waitFor(
    () => cdp.evalJs(sessionId, `Array.from(document.querySelectorAll("button")).some((b) => (b.textContent || "").includes("Salvar memorando"))`),
    3000, "botão Salvar memorando",
  );
  await cdp.evalJs(sessionId, `document.querySelector('button[role="switch"]')?.click()`);
  await sleep(60);
  await cdp.evalJs(sessionId, `Array.from(document.querySelectorAll("button")).find((b) => (b.textContent || "").includes("Salvar memorando"))?.click()`);
  await waitFor(() => cdp.evalJs(sessionId, `(document.body.innerText || "").includes("Memorando atualizado")`), 4000, "confirmação Memorando atualizado");
  const stuckDots = await cdp.evalJs(sessionId, `Array.from(document.querySelectorAll('[data-testid^="settings-dirty-"]')).map((e) => e.getAttribute("data-testid"))`);
  if (stuckDots.length !== 0) throw new Error(`Ponto U-221 ficou preso após salvar memorando (B3): ${JSON.stringify(stuckDots)}`);
  return true;
}

async function triggerPromptReload(cdp, sessionId) {
  await cdp.evalJs(sessionId, `document.querySelector('[data-settings-cat="prompts"]')?.click()`);
  await waitFor(() => cdp.evalJs(sessionId, `Array.from(document.querySelectorAll("button")).some((b) => (b.textContent || "").includes("Salvar prompt"))`), 3000, "botão Salvar prompt");
  await cdp.evalJs(sessionId, `Array.from(document.querySelectorAll("button")).find((b) => (b.textContent || "").includes("Salvar prompt"))?.click()`);
  await waitFor(() => cdp.evalJs(sessionId, `(document.body.innerText || "").includes("Instruções salvas")`), 4000, "confirmação de prompt salvo");
}

async function testSettingsDraftAndDiffPatch(cdp, ctx) {
  const tab = await cdp.openTab(`${ctx.url}/#/settings?token=${encodeURIComponent(ctx.token)}`, 1150, 760);
  await cdp.send("Fetch.enable", { patterns: [{ urlPattern: "*api/settings*" }] }, tab.sessionId);
  const spy = attachSettingsPatchSpy(cdp, tab.sessionId);
  try {
    await waitFor(() => cdp.evalJs(tab.sessionId, `Boolean(document.querySelector('[data-settings-cat="appearance"]'))`), 5000, "sidebar de Configurações");
    await cdp.evalJs(tab.sessionId, `document.querySelector('[data-settings-cat="appearance"]')?.click()`);
    const changeInfo = await waitFor(
      () => cdp.evalJs(tab.sessionId, `(() => {
        const sel = document.querySelector("section select");
        if (!sel || sel.options.length < 2) return null;
        const nextOpt = Array.from(sel.options).find((o) => o.value !== sel.value);
        if (!nextOpt) return null;
        Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value").set.call(sel, nextOpt.value);
        sel.dispatchEvent(new Event("change", { bubbles: true }));
        return { next: nextOpt.value };
      })()`),
      3000, "alteração de select em Aparência",
    );
    const dotBefore = await waitFor(() => cdp.evalJs(tab.sessionId, `Boolean(document.querySelector('[data-testid="settings-dirty-appearance"]'))`), 1000, "ponto U-221");
    await triggerPromptReload(cdp, tab.sessionId);
    await cdp.evalJs(tab.sessionId, `document.querySelector('[data-settings-cat="appearance"]')?.click()`);
    const survived = await waitFor(() => cdp.evalJs(tab.sessionId, `(() => {
      const sel = document.querySelector("section select");
      return sel ? { value: sel.value, dot: Boolean(document.querySelector('[data-testid="settings-dirty-appearance"]')) } : null;
    })()`), 3000, "campo alterado após recarga");
    if (survived.value !== changeInfo.next || !survived.dot) throw new Error(`Rascunho/ponto perdido: ${JSON.stringify(survived)}`);

    await cdp.evalJs(tab.sessionId, `Array.from(document.querySelectorAll("button")).find((b) => (b.textContent || "").trim() === "Salvar")?.click()`);
    await waitFor(() => spy.patches.length >= 1, 4000, "PATCH /api/settings");
    await waitFor(() => cdp.evalJs(tab.sessionId, `!document.querySelector('[data-testid="settings-dirty-appearance"]')`), 3000, "limpeza U-221");
    const sentKeys = Object.keys(spy.patches[0].settings || {});
    if (sentKeys.length !== 1 || "hf_token" in spy.patches[0]) throw new Error(`PATCH inesperado: ${JSON.stringify(spy.patches[0])}`);
    const memoClean = await verifyMemoSaveNoStuckDot(cdp, tab.sessionId);
    return { dot_before_reload: dotBefore, survived_reload: true, patch_keys: sentKeys, has_hf_token: false, memo_no_stuck_dot: memoClean };
  } finally {
    spy.off();
    await cdp.send("Fetch.disable", {}, tab.sessionId).catch(() => {});
    await cdp.closeTab(tab.targetId);
  }
}

async function testPreflightDraftAcrossSections(cdp, ctx) {
  const tab = await cdp.openTab(`${ctx.url}/#/preflight?token=${encodeURIComponent(ctx.token)}`, 1150, 760);
  try {
    await waitFor(() => cdp.evalJs(tab.sessionId, `Boolean(document.querySelector("main input"))`), 5000, "formulário do Pré-voo");
    const sampleTitle = "Planejamento Q4 F6.7";
    const sampleParticipants = "Ana, Bruno";
    const wrote = await cdp.evalJs(tab.sessionId, `(() => {
      const inputs = Array.from(document.querySelectorAll("main input")).filter((i) => i.type === "text" || !i.type);
      if (inputs.length < 2) return false;
      const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set;
      set.call(inputs[0], ${JSON.stringify(sampleTitle)}); inputs[0].dispatchEvent(new Event("input", { bubbles: true }));
      set.call(inputs[1], ${JSON.stringify(sampleParticipants)}); inputs[1].dispatchEvent(new Event("input", { bubbles: true }));
      return true;
    })()`);
    if (!wrote) throw new Error("Campos de texto do Pré-voo não encontrados");
    await cdp.evalJs(tab.sessionId, `Array.from(document.querySelectorAll("nav button")).find((b) => (b.textContent || "").includes("Reuniões"))?.click()`);
    await waitFor(() => cdp.evalJs(tab.sessionId, `window.location.hash.startsWith("#/meetings")`), 3000, "navegação para Reuniões");
    await cdp.evalJs(tab.sessionId, `document.querySelector('button[title="Nova gravação"]')?.click()`);
    await waitFor(() => cdp.evalJs(tab.sessionId, `window.location.hash.startsWith("#/preflight")`), 3000, "retorno ao Pré-voo");
    const restored = await waitFor(() => cdp.evalJs(tab.sessionId, `(() => {
      const inputs = Array.from(document.querySelectorAll("main input")).filter((i) => i.type === "text" || !i.type);
      return inputs.length >= 2 ? { title: inputs[0].value, participants: inputs[1].value } : null;
    })()`), 3000, "campos restaurados no Pré-voo");
    if (restored.title !== sampleTitle || restored.participants !== sampleParticipants) throw new Error(`Rascunho perdido: ${JSON.stringify(restored)}`);
    return { preflight_draft_preserved: true, ...restored };
  } finally {
    await cdp.closeTab(tab.targetId);
  }
}

export default async function run(cdp, ctx) {
  return { ok: true, settings: await testSettingsDraftAndDiffPatch(cdp, ctx), preflight: await testPreflightDraftAcrossSections(cdp, ctx) };
}
