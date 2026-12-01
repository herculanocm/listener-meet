// Fluxo 1G.3/1G.1: valida agrupamento por data e filtros Pessoa/Período em GET /api/meetings sem busca e /api/search com busca (F6.3, 1G)
async function waitUntil(fn, timeoutMs = 12000) {
  const start = Date.now();
  while (Date.now() - start <= timeoutMs) {
    const val = await fn();
    if (val) return val;
    await new Promise((r) => setTimeout(r, 60));
  }
  throw new Error("Timeout aguardando condição no fluxo 1G");
}

async function testFiltersWithoutSearch(cdp, sessionId, requests) {
  const before = requests.length;
  await cdp.evalJs(sessionId, `(() => {
    const btn = Array.from(document.querySelectorAll("button")).find(b => b.textContent.trim() === "7 dias");
    if (!btn) throw new Error("Botão 7 dias não encontrado");
    btn.click();
  })()`);
  const periodReq = await waitUntil(() => requests.slice(before).find((u) => u.includes("/api/meetings?") && u.includes("period=7d")));
  if (periodReq.includes("/api/search")) throw new Error(`Esperava /api/meetings, obteve ${periodReq}`);

  const beforePerson = requests.length;
  await waitUntil(() =>
    cdp.evalJs(sessionId, `(document.querySelector("select[aria-label='Filtrar por pessoa']")?.options.length ?? 0) >= 2`),
  );
  await cdp.evalJs(sessionId, `(() => {
    const sel = document.querySelector("select[aria-label='Filtrar por pessoa']");
    if (!sel || sel.options.length < 2) throw new Error("Select de pessoas vazio");
    const setter = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value").set;
    setter.call(sel, sel.options[1].value);
    sel.dispatchEvent(new Event("change", { bubbles: true }));
  })()`);
  const personReq = await waitUntil(() => requests.slice(beforePerson).find((u) => u.includes("/api/meetings?") && u.includes("person_id=") && u.includes("period=7d")));
  return { period_url: periodReq, person_url: personReq };
}

async function testSearchWithFilters(cdp, sessionId, requests) {
  const before = requests.length;
  await cdp.evalJs(sessionId, `(() => {
    const inp = document.querySelector("input[aria-label='Buscar em todas as reuniões']");
    if (!inp) throw new Error("Input de busca não encontrado");
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set;
    setter.call(inp, "Alinhamento");
    inp.dispatchEvent(new Event("input", { bubbles: true }));
  })()`);
  const searchUrl = await waitUntil(() => requests.slice(before).find((u) => u.includes("/api/search?") && u.includes("period=7d") && u.includes("person_id=")));
  await waitUntil(async () => cdp.evalJs(sessionId, `document.body.innerText.includes("encontrado") || document.body.innerText.includes("Nenhum trecho")`));
  return searchUrl;
}

export default async function flow(cdp, ctx) {
  const requests = [];
  const off = cdp.onEvent((m) => {
    if (m.method === "Network.requestWillBeSent" && m.params?.request?.url) requests.push(m.params.request.url);
  });
  const enc = encodeURIComponent(ctx.token);
  const tab = await cdp.openTab(`${ctx.url}/#/meetings?token=${enc}`, 1280, 800);
  try {
    await waitUntil(async () => cdp.evalJs(tab.sessionId, `document.querySelectorAll("section[aria-label] button").length > 0`));
    const initial = await cdp.evalJs(tab.sessionId, `(() => {
      const groups = Array.from(document.querySelectorAll("section[aria-label] h2")).map(h => h.textContent.trim());
      const rows = document.querySelectorAll("section[aria-label] button").length;
      const newBtn = Array.from(document.querySelectorAll("main button")).find(b => b.textContent.includes("Nova gravação"));
      const isSecondary = Boolean(newBtn && !newBtn.className.includes("bg-[var(--accent)]"));
      const primaryCount = Array.from(document.querySelectorAll("main button")).filter(b => b.className.includes("bg-[var(--accent)]")).length;
      return { groups, rows, isSecondary, primaryCount };
    })()`);
    if (!initial.groups.length || !initial.rows) throw new Error(`Lista inicial vazia: ${JSON.stringify(initial)}`);
    if (!initial.isSecondary || initial.primaryCount > 1) throw new Error(`Regra de botão primário violada: ${JSON.stringify(initial)}`);

    const noSearch = await testFiltersWithoutSearch(cdp, tab.sessionId, requests);
    const searchUrl = await testSearchWithFilters(cdp, tab.sessionId, requests);
    return {
      ok: true,
      initial_groups: initial.groups.length,
      initial_rows: initial.rows,
      has_period_filter_url: Boolean(noSearch.period_url),
      has_person_filter_url: Boolean(noSearch.person_url),
      has_search_filter_url: Boolean(searchUrl),
    };
  } finally {
    off();
    await cdp.closeTab(tab.targetId);
  }
}
