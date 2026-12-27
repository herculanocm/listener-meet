// F6.28. Dados do serviço temporário. Atrasa apenas as respostas selecionadas para conferir o AbortSignal.
const results = 'document.querySelector("[data-testid=productivity-results]")';
const contains = (text) => `${results}?.innerText.includes(${JSON.stringify(text)})`;
const empty = 'document.body.innerText.includes("Nenhuma reunião ou chamada com esses filtros.")';

function page(cdp, tab) {
  const js = (code) => cdp.evalJs(tab.sessionId, code);
  async function wait(code) {
    for (let i = 0; i < 160; i++) {
      if (await js(code)) return;
      await new Promise((resolve) => setTimeout(resolve, 50));
    }
    throw new Error("Estado não atingido no painel " + code);
  }
  const click = (title) => js(`Array.from(document.querySelectorAll("button")).find(b => b.textContent.trim() === "${title}").click()`);
  const change = (name, value) => js(`(() => {
    const el = document.querySelector('section[aria-label="Produtividade"] [name="${name}"]');
    const next = el.options ? el.options[${JSON.stringify(value)}].value : ${JSON.stringify(value)};
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), "value").set.call(el, next);
    el.dispatchEvent(new Event(el.options ? "change" : "input", { bubbles: true }));
  })()`);
  return { wait, js, change, click };
}

async function monitor({ js }) {
  await js(`window.__held = 0; window.__aborts = 0; window.__requests = 0;
    const original = window.fetch;
    window.fetch = async (url, init) => {
      if (!String(url).includes("/api/costs/productivity")) return original(url, init);
      window.__requests++;
      const response = await original(url, init);
      if (!window.__hold) return response;
      window.__hold = false;
      window.__held++;
      await new Promise(resolve => init.signal.addEventListener("abort", () => { window.__aborts++; resolve(); }, { once: true }));
      return response;
    };`);
}

async function filters({ wait, js, change, click }) {
  await click("Produtividade");
  await wait(contains("5 de 5 com duração"));
  for (const text of ["US$ 0,25", "1 sem preço", "US$ 0,00", "Publicar", "Sem amostra", "1 de 3"]) await wait(contains(text));
  await change("series_id", 1);
  await wait(contains("2 de 2 com duração"));
  await change("model", 2);
  await wait(empty);
  await js("window.__hold = true");
  await change("series_id", 2);
  await wait("window.__held === 1");
  await change("from", "2099-01-01");
  await wait(`window.__aborts === 1 && ${empty}`);
  await change("to", "2020-01-01");
  await wait('document.body.innerText.includes("A data inicial deve ser anterior")');
  await click("Limpar filtros");
  await wait(contains("5 de 5 com duração"));
  await js("window.__hold = true");
  await change("from", "2099-01-01");
  await wait("window.__held === 2");
  await change("model", 2);
  await wait(`window.__aborts === 2 && ${empty}`);
  await change("from", "");
  await wait(contains("1 de 1 com duração"));
  if (await js(contains("US$ 0,25"))) throw new Error("Custo de outro modelo");
}

export default async function run(cdp, ctx) {
  const tab = await cdp.openTab(`${ctx.url}/#/activity?token=${encodeURIComponent(ctx.token)}`, 700, 640);
  const p = page(cdp, tab);
  try {
    await p.wait('document.body.innerText.includes("Produtividade")');
    await monitor(p);
    await filters(p);
    if (await p.js(`${results}.scrollWidth > ${results}.clientWidth + 1`)) throw new Error("Painel com rolagem horizontal");
    await p.js("window.__hold = true");
    await p.click("Atualizar");
    await p.wait("window.__held === 3");
    await p.click("Fila e custos");
    await p.wait("window.__aborts === 3");
    await p.click("Produtividade");
    await p.wait(contains("5 de 5 com duração"));
    await p.js(`${results}.querySelector("summary").click()`);
    await p.wait(`!!${results}.querySelector("[data-origin]")`);
    const id = await p.js(`${results}.querySelector("[data-origin]").dataset.origin`);
    await p.js(`${results}.querySelector("[data-origin]").click()`);
    await p.wait(`location.hash.includes("/meetings/${id}")`);
    return { ok: true, meetings: 5, models: 2, unpriced: 1, aborts: 3, origin: id };
  } finally {
    await cdp.closeTab(tab.targetId);
  }
}
