// F6.29. Serviço local com vídeo sintético. O pedido desatualizado chega ao serviço e os válidos são inspecionados antes da fila.
const dialog = 'document.querySelector("[data-testid=generation-preview]")';
const submit = 'document.querySelector("[data-testid=preview-send]")';
const cost = 'document.querySelector("[data-testid=preview-cost]")?.textContent';
const buttons = (name) => `document.querySelector("[data-testid=${name}]")`;
const ready = `${submit}?.disabled === false && ${dialog}.querySelectorAll("img").length === 8`;

function page(cdp, tab) {
  const js = (code) => cdp.evalJs(tab.sessionId, code);
  async function wait(code) {
    for (let i = 0; i < 160; i++) {
      if (await js(code)) return;
      await new Promise((resolve) => setTimeout(resolve, 60));
    }
    throw new Error("Estado não atingido em " + code);
  }
  const click = (name) => js(`${buttons(name)}.click()`);
  const action = (name, root = dialog) => js(
    `Array.from(${root}.querySelectorAll("button")).find(b => b.textContent.trim() === "${name}").click()`,
  );
  return { js, wait, click, action };
}

async function inspect({ js, wait, click, action }) {
  await wait(`!!${buttons("minutes-generate-btn")} && ${buttons("minutes-include-screen")}?.checked`);
  await js(`window.__requests = []; const original = window.fetch;
    window.fetch = async (url, init) => {
      if (!String(url).endsWith("/generate")) return original(url, init);
      window.__requests.push(JSON.parse(init.body));
      if (window.__checkStale) {
        window.__checkStale = false;
        const response = await original(url, init);
        window.__refusal = response.status;
        return response;
      }
      return Response.json({ outcome: "na fila" });
    }`);
  await click("minutes-generate-btn");
  await wait(ready);
  const before = await js(cost);
  await js(`[1,3,6].forEach(i => ${dialog}.querySelectorAll("input")[i].click())`);
  await wait(`${submit}?.textContent.includes("5 quadros")`);
  const after = await js(cost);
  if (before === after || !after.includes("US$")) throw new Error("Custo não acompanhou a seleção");
  await action("Atualizar prévia");
  await wait(`${submit}?.disabled === false && ${submit}.textContent.includes("5 quadros") && ${cost} === ${JSON.stringify(after)}`);
  await action("Cancelar");
  await wait(`!${dialog}`);
  if (await js("window.__requests.length")) throw new Error("Cancelamento criou pedido");
  await action("Prévia do envio", "document");
  await wait(ready);
  await action("Ver resumo");
  await wait(`${dialog}?.textContent.includes("Resumo executivo") && ${ready}`);
  await action("Cancelar");
  await wait(`!${dialog}`);
  if (await js("window.__requests.length")) throw new Error("Alternar o documento criou pedido");
  await click("summary-generate-btn");
  await wait(ready);
  await js(`[1,3,6].forEach(i => ${dialog}.querySelectorAll("input")[i].click())`);
  await wait(`${submit}?.textContent.includes("5 quadros")`);
  await click("preview-send");
  await wait("window.__requests.length === 1");
  const body = await js("window.__requests[0]");
  if (body.species !== "summary" || !body.include_screen || String(body.screen_selection.chapters) !== "0,2,4,5,7" ||
      !body.screen_selection.version || JSON.stringify(body).includes("/9j/")) throw new Error("Seleção divergente");
}

async function staleModel({ js, wait, click, action }, ctx) {
  await click("minutes-generate-btn");
  await wait(ready);
  const res = await fetch(ctx.url + "/api/providers/gemini", {
    method: "PUT", headers: { Authorization: "Bearer " + ctx.token, "Content-Type": "application/json" },
    body: JSON.stringify({ strong_model: "gemini-2.5-flash" }),
  });
  if (!res.ok) throw new Error("Troca de modelo falhou");
  await js("window.__checkStale = true");
  await click("preview-send");
  await wait('window.__refusal === 400 && !!document.querySelector("[data-testid=meeting-action-error] button")');
  await js('document.querySelector("[data-testid=meeting-action-error] button").click()');
  await wait(`${dialog}?.textContent.includes("gemini-2.5-flash") && ${submit}?.disabled`);
  await action("Enviar só texto");
  await wait("window.__requests.length === 3");
  if (await js("window.__requests[2].include_screen !== false || !!window.__requests[2].screen_selection")) {
    throw new Error("Veto não preservado");
  }
}

async function shortcut(cdp, ctx) {
  const tab = await cdp.openTab(`${ctx.url}/#/activity?token=${encodeURIComponent(ctx.token)}`, 1050, 740);
  try {
    const { js, wait, action } = page(cdp, tab);
    await wait('document.body.innerText.includes("Fila e custos")');
    await js(`const original = window.fetch;
      window.fetch = async (url, init) => {
        if (!String(url).endsWith("/generate")) return original(url, init);
        window.__shortcut = JSON.parse(init.body);
        return Response.json({ outcome: "adiado" });
      };
      const bc = new BroadcastChannel("listener-events");
      bc.postMessage({name: "recording.stopped", data: {meeting_id: 2, title: "Teste", duration_ms: 43000,
        markers: 0, has_llm_key: true, warnings: []}});`);
    await wait('document.body.innerText.includes("Agendar ata sem telas")');
    await action("Agendar ata sem telas", "document");
    await wait('window.__shortcut?.include_screen === false && window.__shortcut?.mode === "names" && !window.__shortcut.screen_selection');
  } finally {
    await cdp.closeTab(tab.targetId);
  }
}

export default async function run(cdp, ctx) {
  const tab = await cdp.openTab(`${ctx.url}/#/meeting/2?token=${encodeURIComponent(ctx.token)}`, 800, 640);
  try {
    const p = page(cdp, tab);
    await inspect(p);
    await staleModel(p, ctx);
    await shortcut(cdp, ctx);
    return { ok: true, shortcut_text_only: true, frames: 8, selected: 5, cancelled_requests: 0, stale_refused: true, text_only: true };
  } finally {
    await cdp.closeTab(tab.targetId);
  }
}
