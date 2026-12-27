// F6.25. Serviço, SQLite e duas janelas da sonda. A edição usa o mesmo PUT da F6.21.
const select = (name) => `document.querySelector('[data-testid="radar-${name}"]')`;
const rows = 'document.querySelectorAll("[data-origin]")';
const count = (name, n) => `${select(name)}?.querySelector("span")?.innerText === "${n}"`;

async function changeDeadline(ctx) {
  const url = ctx.url + "/api/meetings/5";
  const headers = { Authorization: "Bearer " + ctx.token, "Content-Type": "application/json" };
  const { summaries: { minutes } } = await (await fetch(url, { headers })).json();
  const items = minutes.items.map((i) => ({ ...i, confirmed: true, ...(i.text === "Revisar" ? { due: "2099-08-14" } : {}) }));
  const result = await fetch(url + "/summaries/minutes", {
    headers, method: "PUT", body: JSON.stringify({ text: minutes.text, version: minutes.version, items }),
  });
  if (!result.ok) throw new Error("Erro na revisão de prazo " + result.status);
}

function page(cdp, tab) {
  const js = (code) => cdp.evalJs(tab.sessionId, code);
  async function wait(code) {
    for (let attempt = 0; attempt < 150; attempt++) {
      if (await js(code)) return;
      await new Promise((resolve) => setTimeout(resolve, 60));
    }
    throw new Error("Estado não alcançado no radar " + code);
  }
  async function choose(selector, option) {
    await wait(`!!document.querySelector('${selector}')?.options[${option}]`);
    await js(`(() => {
      const el = document.querySelector('${selector}');
      Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value").set.call(el, el.options[${option}].value);
      el.dispatchEvent(new Event("change", { bubbles: true }));
    })()`);
  }
  return { js, wait, choose };
}

async function filters({ js, wait, choose }) {
  await wait(`new Set(Array.from(${rows}, e => e.dataset.origin)).size === 12 && ${rows}.length === 12`);
  for (const tag of ["mine", "others", "unassigned", "decisions", "overdue"]) await wait(count(tag, 3));
  await choose('[data-testid="actions-series-filter"]', 1);
  await wait(count("all", 8));
  await choose('[data-testid="actions-series-filter"]', 0);
  await choose('[aria-label="Período das reuniões"]', 1);
  await wait(count("all", 4));
  await choose('[aria-label="Período das reuniões"]', 0);
  await js(`(() => {
    const el = document.querySelector('[aria-label="Filtrar ações por responsável"]');
    el.value = Array.from(el.options).find(o => o.innerText.includes("(você)")).value;
    el.dispatchEvent(new Event("change", { bubbles: true }));
  })()`);
  await wait(count("all", 3));
  await choose('[aria-label="Filtrar ações por responsável"]', 0);
  await wait(count("all", 12));
}

export default async function run(cdp, ctx) {
  const tabs = [];
  const open = async () => {
    const tab = await cdp.openTab(`${ctx.url}/#/actions?token=${encodeURIComponent(ctx.token)}`, 1100, 760);
    tabs.push(tab);
    return page(cdp, tab);
  };
  try {
    const first = await open();
    await filters(first);
    const second = await open();
    const both = (code) => Promise.all([first.wait(code), second.wait(code)]);
    await both(count("proposals", 1));
    await first.js(`document.querySelector('[data-origin="actions:3"] [data-testid="radar-wait"]').click()`);
    await both(count("waiting", 1));
    await changeDeadline(ctx);
    await both(`${count("renegotiated", 1)} && ${count("overdue", 2)} && document.body.innerText.includes("14/08/2099")`);
    await first.js(`${select("proposals")}.click()`);
    await first.wait(`${rows}.length === 1 && !!document.querySelector('[data-meeting-id="3"]')`);
    await first.js(`${select("accept")}.click()`);
    await both(`${count("proposals", 0)} && ${count("all", 11)} && ${count("overdue", 1)}`);
    await second.js("location.reload()");
    await second.wait(count("waiting", 1));
    await second.wait(`${count("all", 11)} && ${count("proposals", 0)} && document.body.innerText.includes("14/08/2099")`);
    await second.js("HTMLMediaElement.prototype.play = function() { window.__seek = this.currentTime; return Promise.resolve(); }");
    await second.js('document.querySelector(\'[data-meeting-id="1"]\').click()');
    await second.wait('location.hash.includes("/meetings/1") && window.__seek === 15');
    return { ok: true, windows: 2, unique_origins: 12, after_acceptance: 11, reopened: true };
  } finally {
    for (const tab of tabs) await cdp.closeTab(tab.targetId);
  }
}
