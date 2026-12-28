// F6.32. Serviço temporário para configurações e listagem simulada na fronteira HTTP do cartão.
const fast = 'document.querySelector("#provider-openai-fast_model")';
const strong = 'document.querySelector("#provider-openai-strong_model")';
const refresh = `Array.from(${fast}.closest("section").querySelectorAll("button")).find(b => b.textContent.includes("Buscar modelos"))`;
const available = `${strong}?.options?.[0].value === "gpt-6.10-new"`;

function page(cdp, tab) {
  const js = (source) => cdp.evalJs(tab.sessionId, source);
  async function wait(source) {
    for (let i = 0; i < 200; i++) {
      if (await js(source)) return;
      await new Promise((resolve) => setTimeout(resolve, 50));
    }
    throw new Error("Estado não atingido em " + source);
  }
  return { js, wait, focus: () => cdp.send("Page.bringToFront", {}, tab.sessionId) };
}

async function open(cdp, ctx, tabs) {
  const tab = await cdp.openTab(`${ctx.url}/#/meetings?token=${encodeURIComponent(ctx.token)}`, 1100, 760);
  tabs.push(tab);
  const { js, wait, focus } = page(cdp, tab);
  await wait('!!document.querySelector("nav")');
  await js(`(() => {
    const original = window.fetch;
    window.probe = { auto: 0, manual: 0, reloads: 0, writes: 0, leaked: false };
    window.fetch = async (url, init) => {
      const path = new URL(url, location.href).pathname;
      if (path === "/api/providers/openai/models") {
        const body = JSON.parse(init.body);
        if ("api_key" in body) probe.leaked = true;
        if (body.auto) probe.auto++; else probe.manual++;
        const firstId = probe.newId ?? "gpt-6.10-new";
        probe.signal = init.signal;
        await new Promise(resolve => { probe.release = resolve; });
        const models = [firstId, "gpt-6.3-astra", "gpt-5"].map(id => ({ id, display_name: id }));
        return Response.json({ ok: !probe.fail, message: probe.fail ? "Lista anterior mantida" : "Atualizada",
          models, models_fetched_at: Date.now() / 1000, models_scope: body.models_scope });
      }
      if (path === "/api/providers/openai" && init?.method === "PUT") probe.writes++;
      if (probe.auto && ["/api/settings", "/api/about"].includes(path)) probe.reloads++;
      return original(url, init);
    };
    location.hash = "#/settings";
  })()`);
  await wait(`probe.auto === 1 && !!${fast} && !${fast}.disabled`);
  return { js, wait, focus };
}

async function editDuringRefresh({ js, wait }) {
  await js(`${fast}.focus()`);
  await wait(`${fast}.tagName === "INPUT" && document.activeElement === ${fast}`);
  await js(`(() => {
    const el = ${fast};
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(el, "meu-rascunho");
    el.dispatchEvent(new Event("input", { bubbles: true }));
    probe.release();
  })()`);
  await wait(available);
  if (!(await js(`${fast}.value === "meu-rascunho" && ${strong}.value === "gpt-5" && !probe.writes && !probe.reloads`))) {
    throw new Error("Atualização interferiu no rascunho ou na seleção");
  }
}

async function checkRefresh({ js, wait }) {
  await js("probe.release()");
  await wait(available);
  await wait(`!!${refresh}`);
  await js(`probe.fail = true; ${refresh}.click()`);
  await wait("probe.manual === 1");
  await js("probe.release()");
  await wait('document.body.innerText.includes("Lista anterior mantida")');
  if (!(await js(`${available} && ${fast}.value === "gpt-4.1-mini" && ${strong}.value === "gpt-5"`))) {
    const state = await js(`[${available}, ${fast}.value, ${strong}.value]`);
    throw new Error("Perda da lista ou seleção após falha " + JSON.stringify(state));
  }
  await js(`probe.fail = false; const now = Date.now; Date.now = () => now() + 3601000; window.dispatchEvent(new Event("focus"))`);
  await wait("probe.auto === 2");
  await js('document.querySelector("[data-settings-cat=appearance]").click()');
  await wait(`!${fast}`);
  await js('probe.release(); document.querySelector("[data-settings-cat=keys]").click()');
  await wait("probe.auto === 3");
  await js("probe.release()");
  await wait(available);
  if (!(await js("!probe.leaked && !probe.writes && !probe.reloads"))) throw new Error("Efeito colateral da listagem");
}

async function checkKeyChange(first, second, ctx) {
  await first.js(`${refresh}.click()`);
  await first.wait("probe.manual === 2");
  await first.js('probe.old = probe.release; probe.oldSignal = probe.signal; probe.newId = "gpt-7-new"');
  await saveModel(ctx, "gpt-4.1-mini", "teste-nova-conta");
  await first.wait("probe.oldSignal.aborted");
  await first.js("probe.old()");
  await second.wait("probe.auto >= 2");
  await first.focus();
  await first.wait("probe.auto >= 4");
  await first.js("probe.release()");
  await first.wait(`${strong}?.options?.[0].value === "gpt-7-new"`);
  if (await first.js(`!!${strong}.querySelector('option[value="gpt-6.10-new"]')`)) throw new Error("Lista antiga em outra janela");
  await second.js("probe.release()");
}

async function saveModel(ctx, model, key = "teste-local") {
  const res = await fetch(ctx.url + "/api/providers/openai", {
    method: "PUT", headers: { Authorization: "Bearer " + ctx.token, "Content-Type": "application/json" },
    body: JSON.stringify({ api_key: key, strong_model: "gpt-5", fast_model: model }),
  });
  if (!res.ok) throw new Error("Preparo do provedor simulado falhou");
}

export default async function run(cdp, ctx) {
  await saveModel(ctx, "gpt-4.1-mini");
  const tabs = [];
  try {
    const first = await open(cdp, ctx, tabs);
    await checkRefresh(first);
    const counts = await first.js("({ ...probe, release: undefined, signal: undefined })");
    // O ID personalizado da segunda janela passará a ser conhecido enquanto o usuário digita.
    await saveModel(ctx, "gpt-6.10-new");
    const second = await open(cdp, ctx, tabs);
    await editDuringRefresh(second);
    await checkKeyChange(first, second, ctx);
    return { windows: tabs.length, draft: true, key_change: true, before_key_change: counts };
  } finally {
    for (const tab of tabs) await cdp.closeTab(tab.targetId);
  }
}
