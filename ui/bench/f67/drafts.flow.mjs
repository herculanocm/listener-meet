// Fluxo F6.7 (Critério 4 e U-221): rascunho nas Configurações sobrevive à recarga, PATCH envia só o alterado, e Pré-voo guarda rascunho.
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

async function testSettingsDraftAndDiffPatch(cdp, ctx) {
  const enc = encodeURIComponent(ctx.token);
  const tab = await cdp.openTab(`${ctx.url}/#/settings?token=${enc}`, 1150, 760);
  const patches = [];

  await cdp.send("Fetch.enable", { patterns: [{ urlPattern: "*api/settings*" }] }, tab.sessionId);
  const off = cdp.onEvent((m) => {
    if (m.sessionId !== tab.sessionId || m.method !== "Fetch.requestPaused") return;
    const { requestId, request } = m.params;
    if (request?.method === "PATCH" && (request?.url || "").includes("/api/settings")) {
      try { patches.push(JSON.parse(request.postData || "{}")); } catch { patches.push({ raw: request.postData }); }
    }
    void cdp.send("Fetch.continueRequest", { requestId }, tab.sessionId).catch(() => {});
  });

  try {
    await waitFor(
      () => cdp.evalJs(tab.sessionId, `Boolean(document.querySelector('[data-settings-cat="appearance"]'))`),
      5000, "sidebar de Configurações",
    );

    // 1) Altera um campo na seção Aparência & Idioma
    await cdp.evalJs(tab.sessionId, `document.querySelector('[data-settings-cat="appearance"]')?.click()`);
    const changeInfo = await waitFor(
      () => cdp.evalJs(tab.sessionId, `(() => {
        const sel = document.querySelector("section select");
        if (!sel || sel.options.length < 2) return null;
        const prev = sel.value;
        const nextOpt = Array.from(sel.options).find((o) => o.value !== prev);
        if (!nextOpt) return null;
        const setter = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value").set;
        setter.call(sel, nextOpt.value);
        sel.dispatchEvent(new Event("change", { bubbles: true }));
        return { prev, next: nextOpt.value };
      })()`),
      3000, "alteração de select em Aparência",
    );

    // 2) Ponto discreto U-221 aparece na categoria alterada
    const dotBefore = await waitFor(
      () => cdp.evalJs(tab.sessionId, `Boolean(document.querySelector('[data-testid="settings-dirty-appearance"]'))`),
      1000, "ponto U-221 antes da recarga",
    );

    // 3) Dispara recarga completa via Prompts ("Salvar prompt")
    await cdp.evalJs(tab.sessionId, `document.querySelector('[data-settings-cat="prompts"]')?.click()`);
    await waitFor(
      () => cdp.evalJs(tab.sessionId, `Array.from(document.querySelectorAll("button")).some((b) => (b.textContent || "").includes("Salvar prompt"))`),
      3000, "botão Salvar prompt",
    );
    await cdp.evalJs(tab.sessionId, `Array.from(document.querySelectorAll("button")).find((b) => (b.textContent || "").includes("Salvar prompt"))?.click()`);
    await waitFor(
      () => cdp.evalJs(tab.sessionId, `(document.body.innerText || "").includes("Instruções salvas")`),
      4000, "confirmação de prompt salvo (recarga concluída)",
    );

    // 4) Volta para Aparência e confirma que rascunho e ponto U-221 sobreviveram
    await cdp.evalJs(tab.sessionId, `document.querySelector('[data-settings-cat="appearance"]')?.click()`);
    const survived = await waitFor(
      () => cdp.evalJs(tab.sessionId, `(() => {
        const sel = document.querySelector("section select");
        const dot = Boolean(document.querySelector('[data-testid="settings-dirty-appearance"]'));
        return sel ? { value: sel.value, dot } : null;
      })()`),
      3000, "campo alterado após recarga",
    );
    if (survived.value !== changeInfo.next || !survived.dot) {
      throw new Error(`Rascunho ou ponto U-221 perdido após recarga: esperado=${changeInfo.next}, obtido=${JSON.stringify(survived)}`);
    }

    // 5) Clica em Salvar e inspeciona o corpo do PATCH /api/settings
    await cdp.evalJs(tab.sessionId, `Array.from(document.querySelectorAll("button")).find((b) => (b.textContent || "").trim() === "Salvar")?.click()`);
    await waitFor(() => patches.length >= 1, 4000, "requisição PATCH /api/settings");
    await waitFor(
      () => cdp.evalJs(tab.sessionId, `!document.querySelector('[data-testid="settings-dirty-appearance"]')`),
      3000, "limpeza do ponto U-221 após salvar",
    );

    const body = patches[0];
    const sentKeys = Object.keys(body.settings || {});
    if (sentKeys.length !== 1 || "hf_token" in body) {
      throw new Error(`PATCH deve enviar só a chave alterada (sem hf_token): ${JSON.stringify(body)}`);
    }

    return {
      dot_before_reload: dotBefore,
      survived_reload: true,
      patch_keys: sentKeys,
      has_hf_token: "hf_token" in body,
    };
  } finally {
    off();
    await cdp.send("Fetch.disable", {}, tab.sessionId).catch(() => {});
    await cdp.closeTab(tab.targetId);
  }
}

async function testPreflightDraftAcrossSections(cdp, ctx) {
  const enc = encodeURIComponent(ctx.token);
  const tab = await cdp.openTab(`${ctx.url}/#/preflight?token=${enc}`, 1150, 760);
  try {
    await waitFor(
      () => cdp.evalJs(tab.sessionId, `Boolean(document.querySelector('input[placeholder*="Revisão"], input[placeholder*="Título"], input'))`),
      5000, "formulário do Pré-voo",
    );
    const sampleTitle = "Planejamento Q4 F6.7";
    const sampleParticipants = "Ana, Bruno";
    const wrote = await cdp.evalJs(tab.sessionId, `(() => {
      const inputs = Array.from(document.querySelectorAll("main input")).filter((i) => i.type === "text" || !i.type);
      if (inputs.length < 2) return false;
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set;
      setter.call(inputs[0], ${JSON.stringify(sampleTitle)});
      inputs[0].dispatchEvent(new Event("input", { bubbles: true }));
      setter.call(inputs[1], ${JSON.stringify(sampleParticipants)});
      inputs[1].dispatchEvent(new Event("input", { bubbles: true }));
      return true;
    })()`);
    if (!wrote) throw new Error("Campos de texto do Pré-voo não encontrados");

    // Troca para Reuniões e volta para Pré-voo
    await cdp.evalJs(tab.sessionId, `Array.from(document.querySelectorAll("nav button")).find((b) => (b.textContent || "").includes("Reuniões"))?.click()`);
    await waitFor(
      () => cdp.evalJs(tab.sessionId, `window.location.hash.startsWith("#/meetings")`),
      3000, "navegação para Reuniões",
    );
    await cdp.evalJs(tab.sessionId, `document.querySelector('button[title="Nova gravação"]')?.click()`);
    await waitFor(
      () => cdp.evalJs(tab.sessionId, `window.location.hash.startsWith("#/preflight")`),
      3000, "retorno ao Pré-voo",
    );

    const restored = await waitFor(
      () => cdp.evalJs(tab.sessionId, `(() => {
        const inputs = Array.from(document.querySelectorAll("main input")).filter((i) => i.type === "text" || !i.type);
        if (inputs.length < 2) return null;
        return { title: inputs[0].value, participants: inputs[1].value };
      })()`),
      3000, "campos restaurados no Pré-voo",
    );
    if (restored.title !== sampleTitle || restored.participants !== sampleParticipants) {
      throw new Error(`Rascunho do Pré-voo perdido ao trocar de seção: ${JSON.stringify(restored)}`);
    }
    return { preflight_draft_preserved: true, ...restored };
  } finally {
    await cdp.closeTab(tab.targetId);
  }
}

export default async function run(cdp, ctx) {
  const settingsRes = await testSettingsDraftAndDiffPatch(cdp, ctx);
  const preflightRes = await testPreflightDraftAcrossSections(cdp, ctx);
  return { ok: true, settings: settingsRes, preflight: preflightRes };
}
