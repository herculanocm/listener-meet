// F6.24. O serviço temporário tem uma proposta de prazo entre as reuniões 1 e 3.
const panel = 'document.querySelector("[data-testid=series-changes]")';
const memory = 'document.querySelector("[data-testid=project-memory]")';

function page(cdp, tab) {
  const js = (code) => cdp.evalJs(tab.sessionId, code);
  async function wait(code) {
    for (let attempt = 0; attempt < 160; attempt++) {
      if (await js(code)) return;
      await new Promise((resolve) => setTimeout(resolve, 50));
    }
    throw new Error("Estado não encontrado em " + code);
  }
  async function answer(label, state) {
    await js(`Array.from(${panel}.querySelectorAll("button")).find(b => b.innerText.trim() === "${label}").click()`);
    await wait(`!!${panel}?.querySelector('[data-state="${state}"]')`);
  }
  return { js, wait, answer };
}

async function preflight(cdp, tab) {
  const { js, wait } = page(cdp, tab);
  await wait('document.querySelector("#preflight-series-select")?.options.length > 1');
  await js(`(() => {
    const el = document.querySelector("#preflight-series-select");
    Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value").set.call(el, "1");
    el.dispatchEvent(new Event("change", { bubbles: true }));
  })()`);
  await wait(`!!${memory} && document.body.innerText.includes("Briefing pré-reunião")`);
  await js(`${memory}.querySelector("button").click()`);
  await js('Array.from(document.querySelectorAll("button")).find(b => b.innerText.includes("Briefing pré-reunião")).click()');
  await wait(`${memory}?.innerText.includes("Entregar revisão")`);
  await wait('document.querySelectorAll("[data-testid=confirmed-changes]").length === 0');
}

export default async function run(cdp, ctx) {
  const tabs = [];
  const open = async (route) => {
    const tab = await cdp.openTab(`${ctx.url}/#/${route}?token=${encodeURIComponent(ctx.token)}`, 1100, 760);
    tabs.push(tab);
    return tab;
  };
  try {
    const { js, wait, answer } = page(cdp, await open("meetings/3"));
    await wait(`${panel}?.querySelector('[data-state="pending"]')?.querySelectorAll("blockquote").length === 2`);
    await wait(`${panel}.innerText.includes("10/01/2025") && ${panel}.innerText.includes("30/04/2027")`);
    await js(`window.__clips = []; HTMLMediaElement.prototype.play = function() {
      const u = new URL(this.src);
      window.__clips.push([u.pathname, u.searchParams.get("t0_ms"), u.searchParams.get("t1_ms")]);
      return Promise.resolve();
    }`);
    for (const mid of [1, 3]) {
      await js(`${panel}.querySelector('[data-meeting-id="${mid}"]').click()`);
      await wait(`window.__clips.some(c => c[0] === "/api/meetings/${mid}/audio" && c[1] === "15000" && c[2] === "27000")`);
    }
    await answer("Revisar depois", "later");
    await answer("Decisões distintas", "distinct");
    const other = await open("preflight");
    await preflight(cdp, other);
    await answer("Confirmar mudança", "confirmed");
    const preview = page(cdp, other);
    await preview.wait('document.querySelectorAll("[data-testid=confirmed-changes]").length === 2');
    await preview.wait(`${memory}.innerText.includes("10/01/2025 → 30/04/2027")`);
    await answer("Decisões distintas", "distinct");
    await preview.wait('document.querySelectorAll("[data-testid=confirmed-changes]").length === 0');
    return { ok: true, sources: 2, states: 3, windows: 2 };
  } finally {
    for (const tab of tabs) await cdp.closeTab(tab.targetId);
  }
}
