// F6.23. Dez reuniões do serviço temporário, cinco pares e uma lacuna.
// Mede navegação automatizada até aparecerem prazo e origem, sem tempo de leitura humana.
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const date = (id) => String(id).padStart(2, "0");

async function setup(ctx) {
  const request = async (path, method, body) => {
    const response = await fetch(ctx.url + "/api/" + path, {
      method, headers: { Authorization: "Bearer " + ctx.token, "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!response.ok) throw new Error("Preparação da memória falhou " + response.status + " em " + path);
    return response.json();
  };
  const assign = (mid, series_id) => request("meetings/" + mid, "PATCH", { series_id });
  const pairs = [];
  for (let start = 1; start < 20; start += 4) {
    const { series } = await request("series", "POST", { name: "Série " + start });
    const ids = [start, start + 2];
    for (const id of ids) {
      const { summaries: { minutes } } = await assign(id, series.id);
      const text = "Entregar pacote " + start;
      const items = minutes.items.map((i) => ({ ...i, text, confirmed: true, due: "2027-03-" + date(id), owner: "Equipe" }));
      await request("meetings/" + id + "/summaries/minutes", "PUT", { text: "- " + text, version: minutes.version, items });
    }
    pairs.push({ series: series.id, ids });
  }
  await assign(2, pairs[0].series);
  return { pairs, assign };
}

const card = 'document.querySelector("[data-testid=project-memory]")';
const select = 'document.querySelector("#preflight-series-select")';

function controls(js) {
  async function wait(code, label) {
    for (let i = 0; i < 250; i++) {
      if (await js(code)) return;
      await sleep(20);
    }
    throw new Error("Prazo esgotado ao conferir " + label);
  }
  async function choose(sid) {
    await wait(`${select}?.options.length >= 6`, "séries do pré-voo");
    await js(`(() => {
      const el = ${select};
      Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value").set.call(el, "${sid}");
      el.dispatchEvent(new Event("change", { bubbles: true }));
    })()`);
    await wait(`${card}?.querySelector("button")?.getAttribute("aria-expanded") === "false"`, "cartão recolhido");
  }
  return { js, wait, choose };
}

async function checkUpdates({ js, wait, choose }, assign, series, other) {
  await wait(`${card}.innerText.includes("Sem ata") && ${card}.innerText.includes("Prazo confirmado")`, "lacuna e revisão");
  // Captura a chamada ao player sem emitir som na máquina.
  await js(`window.__clips = []; HTMLMediaElement.prototype.play = function () {
    const url = new URL(this.src);
    window.__clips.push([url.pathname, url.searchParams.get("t0_ms"), url.searchParams.get("t1_ms")]);
    return Promise.resolve();
  }`);
  for (const id of [1, 3]) {
    await js(`${card}.querySelector('[data-meeting-id="${id}"]').click()`);
    await wait(`window.__clips.some(c => c[0] === "/api/meetings/${id}/audio" && c[1] === "15000" && c[2] === "27000")`, "áudio do par");
  }
  const requests = 'performance.getEntriesByType("resource").filter(r => r.name.endsWith("/project-memory")).length';
  const count = await js(requests);
  await assign(6, other);
  await wait(`${requests} > ${count}`, "atualização de outro projeto");
  await sleep(100);
  if (!await js(`${card}.querySelector('[data-meeting-id="3"]')?.innerText.includes("Parar")`)) {
    throw new Error("Evento de outra série interrompeu a reprodução");
  }
  await assign(3, null);
  await wait(`${card}?.innerText.includes("duas atas") && !${card}.querySelector("[data-meeting-id]")`, "desvinculação via SSE");
  await assign(3, series);
  await wait(`!!${card}?.querySelector("[data-relation=possible_reschedule]")`, "retorno do vínculo");
  await choose(other);
  await js(`${card}.querySelector("button").click()`);
  await wait(`!!${card}?.querySelector('[data-meeting-id="5"]') && !${card}.querySelector('[data-meeting-id="1"]')`, "troca de projeto");
}

async function measureCard({ js, wait, choose }, { series, ids }) {
  await choose(series);
  const start = performance.now();
  await js(`${card}.querySelector("button").click()`);
  await wait(`!!${card}?.querySelector("[data-relation=possible_reschedule]")`, "comparação de prazo");
  const rows = await js(`Array.from(${card}.querySelectorAll("[data-relation=possible_reschedule] button[data-meeting-id]"),
    b => ({ id: Number(b.dataset.meetingId), due: b.parentElement.querySelector("time")?.innerText, stamp: b.innerText.trim() }))`);
  const missed = ids.filter((id, i) => rows[i]?.id !== id || rows[i]?.due !== date(id) + "/03/2027" || rows[i]?.stamp !== "00:15");
  return { with_card_ms: Math.round(performance.now() - start), omissions: missed.length };
}

async function measureDirect({ js, wait }, ids) {
  const start = performance.now();
  for (const id of ids) {
    await js(`location.hash = "#/meetings/${id}"`);
    await wait(`document.querySelector('input[aria-label="Título da reunião"]')?.value.endsWith(" #${id}") &&
      document.body.innerText.includes("${date(id)}/03/2027") && document.body.innerText.includes("[00:15]")`, "prazo na reunião " + id);
  }
  return Math.round(performance.now() - start);
}

export default async function run(cdp, ctx) {
  const { pairs, assign } = await setup(ctx);
  const samples = [];
  for (const pair of pairs) {
    // A mesma tela inicial, sem aproveitar o cache do par anterior.
    const tab = await cdp.openTab(`${ctx.url}/#/preflight?token=${encodeURIComponent(ctx.token)}`, 1150, 760);
    try {
      const page = controls((code) => cdp.evalJs(tab.sessionId, code));
      const result = await measureCard(page, pair);
      const without_card_ms = await measureDirect(page, pair.ids);
      samples.push({ ...result, without_card_ms });
      if (pair === pairs[0]) {
        await page.js('location.hash = "#/preflight"');
        await measureCard(page, pair);
        await checkUpdates(page, assign, pair.series, pairs[1].series);
      }
    } finally { await cdp.closeTab(tab.targetId); }
  }
  const omissions = samples.reduce((n, s) => n + s.omissions, 0);
  if (omissions) throw new Error("Prazos sem a origem esperada " + omissions);
  return { ok: true, meetings: pairs.length * 2, omissions, samples };
}
