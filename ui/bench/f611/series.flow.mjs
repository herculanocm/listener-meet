// Fluxo CDP da F6.11 (U-225): criar/selecionar série no Pré-voo (pré-preenche só campos vazios + briefing),
// vincular na reunião aberta com persistência e filtrar em Reuniões, Ações e Perguntar à base.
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

export default async function run(cdp, ctx) {
  const headers = { Authorization: `Bearer ${ctx.token}`, "Content-Type": "application/json" };
  const createRes = await fetch(`${ctx.url}/api/series`, {
    method: "POST",
    headers,
    body: JSON.stringify({
      name: "Projeto Apollo",
      glossary: "WAL, PyAV",
      default_participants: "Ana",
      minutes_template: "tecnica",
    }),
  });
  const created = await createRes.json();
  if (!createRes.ok) throw new Error(`POST /api/series falhou: ${JSON.stringify(created)}`);
  const apolloId = String(created.series.id);

  // 1) Pré-voo: criar série inline + preencher participantes manualmente e selecionar Apollo
  //    (não deve sobrescrever participantes preenchido, mas preenche glossário e modelo de ata vazios!)
  const tab = await cdp.openTab(`${ctx.url}/#/preflight?token=${encodeURIComponent(ctx.token)}`, 1280, 820);
  try {
    await waitFor(() => cdp.evalJs(tab.sessionId, `Boolean(document.querySelector('[data-testid="preflight-series-select"]'))`), 6000, "seletor série pré-voo");
    await cdp.evalJs(tab.sessionId, `document.querySelector('[data-testid="preflight-new-series-btn"]').click()`);
    await waitFor(() => cdp.evalJs(tab.sessionId, `Boolean(document.querySelector('[data-testid="preflight-new-series-input"]'))`), 4000, "input nova série");
    await cdp.evalJs(tab.sessionId, `(() => {
      const el = document.querySelector('[data-testid="preflight-new-series-input"]');
      const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set;
      set.call(el, "Weekly Engenharia");
      el.dispatchEvent(new Event("input", { bubbles: true }));
    })()`);
    await cdp.evalJs(tab.sessionId, `document.querySelector('[data-testid="preflight-new-series-save"]').click()`);
    await waitFor(
      () => cdp.evalJs(tab.sessionId, `Array.from(document.querySelectorAll('[data-testid="preflight-series-select"] option')).some((o) => o.textContent.includes("Weekly Engenharia"))`),
      6000, "nova série listada no Pré-voo",
    );

    // Preenche participantes manualmente ("Carlos") antes de selecionar Apollo -> deve preservar "Carlos"
    await cdp.evalJs(tab.sessionId, `(() => {
      const el = Array.from(document.querySelectorAll('input')).find((i) => (i.placeholder || "").includes("Ana, Rodrigo"));
      const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set;
      set.call(el, "Carlos");
      el.dispatchEvent(new Event("input", { bubbles: true }));
    })()`);
    await cdp.evalJs(tab.sessionId, `(() => {
      const sel = document.querySelector('[data-testid="preflight-series-select"]');
      const set = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value").set;
      set.call(sel, ${JSON.stringify(apolloId)});
      sel.dispatchEvent(new Event("change", { bubbles: true }));
    })()`);
    const prefilled = await waitFor(
      () => cdp.evalJs(tab.sessionId, `(() => {
        const tpl = document.querySelector('[data-testid="preflight-minutes-template"]')?.value;
        const inputs = Array.from(document.querySelectorAll('input')).map((i) => i.value);
        return tpl === "tecnica" && inputs.includes("Carlos") && !inputs.includes("Ana") && inputs.includes("WAL, PyAV");
      })()`),
      4000, "pré-preenchimento só de campos vazios pela série Apollo",
    );

    // 2) Reunião aberta (#/meetings/1): vincular a Projeto Apollo e confirmar persistência no backend
    await cdp.evalJs(tab.sessionId, `window.location.hash = "#/meetings/1"`);
    await waitFor(() => cdp.evalJs(tab.sessionId, `Boolean(document.querySelector('[data-testid="meeting-series-select"]'))`), 6000, "seletor série reunião");
    await cdp.evalJs(tab.sessionId, `(() => {
      const sel = document.querySelector('[data-testid="meeting-series-select"]');
      const set = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value").set;
      set.call(sel, ${JSON.stringify(apolloId)});
      sel.dispatchEvent(new Event("change", { bubbles: true }));
    })()`);
    await waitFor(async () => {
      const d = await (await fetch(`${ctx.url}/api/meetings/1`, { headers })).json();
      return String(d.series_id) === apolloId;
    }, 5000, "persistência de series_id na reunião 1");

    // 3) Lista de Reuniões: selo Projeto Apollo e filtro por série
    await cdp.evalJs(tab.sessionId, `window.location.hash = "#/meetings"`);
    await waitFor(() => cdp.evalJs(tab.sessionId, `Boolean(document.querySelector('[data-testid="meetings-series-filter"]'))`), 6000, "filtro série em Reuniões");
    await cdp.evalJs(tab.sessionId, `(() => {
      const sel = document.querySelector('[data-testid="meetings-series-filter"]');
      const set = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value").set;
      set.call(sel, ${JSON.stringify(apolloId)});
      sel.dispatchEvent(new Event("change", { bubbles: true }));
    })()`);
    await waitFor(() => cdp.evalJs(tab.sessionId, `document.body.innerText.includes("Projeto Apollo")`), 5000, "selo Projeto Apollo em Reuniões");

    // 4) Ações abertas: selecionar série vazia (Weekly Engenharia) -> filtra lista para 0 ações
    await cdp.evalJs(tab.sessionId, `window.location.hash = "#/actions"`);
    await waitFor(() => cdp.evalJs(tab.sessionId, `Boolean(document.querySelector('[data-testid="actions-series-filter"]'))`), 5000, "filtro série em Ações");
    const emptyFiltered = await cdp.evalJs(tab.sessionId, `(() => {
      const sel = document.querySelector('[data-testid="actions-series-filter"]');
      const opt = Array.from(sel.options).find((o) => o.textContent.includes("Weekly Engenharia"));
      if (!opt) return false;
      const set = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value").set;
      set.call(sel, opt.value);
      sel.dispatchEvent(new Event("change", { bubbles: true }));
      return true;
    })()`);
    await waitFor(() => cdp.evalJs(tab.sessionId, `document.body.innerText.includes("Nenhuma ação aberta")`), 5000, "ações filtradas pela série vazia");

    // 5) Perguntar à base: seletores de Série e Pessoa presentes
    await cdp.evalJs(tab.sessionId, `window.location.hash = "#/ask"`);
    const askFilterOk = await waitFor(
      () => cdp.evalJs(tab.sessionId, `Boolean(document.querySelector('[data-testid="ask-series-filter"]')) && Boolean(document.querySelector('[data-testid="ask-person-filter"]'))`),
      5000, "filtros série e pessoa em Perguntar à base",
    );

    return { ok: true, prefilled_only_empty: prefilled, meeting_linked: true, actions_empty_filtered: emptyFiltered, ask_filters_visible: askFilterOk };
  } finally {
    await cdp.closeTab(tab.targetId);
  }
}
