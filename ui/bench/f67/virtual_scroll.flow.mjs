// Fluxo F6.7 (regressão B1): rolagem de transcrição com 300 falas de alturas variadas (1 a 6 linhas) até a última fala sem saltos para trás nem tela em branco.
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function buildMixedTranscript(count) {
  const speakers = ["Ana Lima", "Você", "Bruno Reis", "Carla Dias"];
  const chunk = "Texto representativo de fala de reunião corporativa para testar quebra em várias linhas. ";
  const rows = [];
  for (let i = 0; i < count; i++) {
    const repeats = (i % 6) + 1;
    rows.push({
      segment_id: i + 1,
      channel: i % 4 === 1 ? "L" : "R",
      t_start_ms: i * 4000,
      t_end_ms: i * 4000 + 3600,
      stamp: `${String(Math.floor((i * 4) / 60)).padStart(2, "0")}:${String((i * 4) % 60).padStart(2, "0")}`,
      name: speakers[i % speakers.length],
      role: i % 2 === 0 ? "Produto" : "Engenharia",
      person_id: (i % speakers.length) + 1,
      text: `Fala #${i + 1}: ${chunk.repeat(repeats).trim()}`,
      text_original: `Fala #${i + 1}`,
      text_llm: null,
      play_from_ms: i * 4000,
    });
  }
  return { has_revised: false, rows };
}

async function waitFor(fn, timeoutMs, label) {
  const deadline = Date.now() + timeoutMs;
  let last;
  while (Date.now() < deadline) {
    last = await fn();
    if (last) return last;
    await sleep(30);
  }
  throw new Error(`Timeout aguardando ${label} (último: ${JSON.stringify(last)})`);
}

async function readVisibleSlice(cdp, sessionId) {
  return await cdp.evalJs(sessionId, `(() => {
    const sc = document.querySelector("aside .overflow-y-auto");
    if (!sc) return null;
    const scRect = sc.getBoundingClientRect();
    const nodes = Array.from(sc.querySelectorAll("[data-virtual-index]"));
    const vis = nodes.filter((n) => {
      const r = n.getBoundingClientRect();
      return r.bottom > scRect.top && r.top < scRect.bottom;
    }).map((n) => Number(n.getAttribute("data-segment-id")));
    const domIds = nodes.map((n) => Number(n.getAttribute("data-segment-id")));
    return { scrollTop: Math.round(sc.scrollTop), scrollHeight: Math.round(sc.scrollHeight), clientHeight: Math.round(sc.clientHeight), vis, domFirst: domIds[0] ?? null, domLast: domIds[domIds.length - 1] ?? null };
  })()`);
}

async function scrollAndAssertMonotonic(cdp, sessionId, total) {
  const steps = [0, 0.15, 0.3, 0.45, 0.6, 0.75, 0.9, 1.0];
  let prevFirst = 0;
  const trace = [];
  for (const frac of steps) {
    await cdp.evalJs(sessionId, `(() => {
      const sc = document.querySelector("aside .overflow-y-auto");
      sc.scrollTop = Math.round((sc.scrollHeight - sc.clientHeight) * ${frac});
    })()`);
    await sleep(120);
    const snap = await readVisibleSlice(cdp, sessionId);
    if (!snap || snap.vis.length === 0) throw new Error(`Lista em branco em frac=${frac}: ${JSON.stringify(snap)}`);
    const firstVis = snap.vis[0];
    if (firstVis + 2 < prevFirst) throw new Error(`Salto para trás em frac=${frac}: prev=${prevFirst}, agora=${firstVis}`);
    prevFirst = firstVis;
    trace.push({ frac, first: firstVis, last: snap.vis[snap.vis.length - 1], domLast: snap.domLast });
  }
  // Rola mais uma vez ao fundo absoluto após medir as alturas reais
  await cdp.evalJs(sessionId, `(() => { const sc = document.querySelector("aside .overflow-y-auto"); sc.scrollTop = sc.scrollHeight; })()`);
  await sleep(120);
  const bottom = await readVisibleSlice(cdp, sessionId);
  if (!bottom || !bottom.vis.includes(total)) {
    throw new Error(`Última fala #${total} não ficou visível no fundo: ${JSON.stringify(bottom)}`);
  }
  return { trace, bottom_last_visible: bottom.vis[bottom.vis.length - 1] };
}

export default async function run(cdp, ctx) {
  const payload = buildMixedTranscript(300);
  const enc = encodeURIComponent(ctx.token);
  const tab = await cdp.openTab(`${ctx.url}/#/meetings/1?token=${enc}`, 1100, 760);
  await cdp.send("Fetch.enable", { patterns: [{ urlPattern: "*api/meetings/1/transcript*" }] }, tab.sessionId);
  const off = cdp.onEvent((m) => {
    if (m.sessionId !== tab.sessionId || m.method !== "Fetch.requestPaused") return;
    const { requestId, request } = m.params;
    if (request?.method === "GET" && (request?.url || "").includes("/transcript")) {
      void cdp.send("Fetch.fulfillRequest", {
        requestId, responseCode: 200,
        responseHeaders: [{ name: "Content-Type", value: "application/json" }],
        body: Buffer.from(JSON.stringify(payload), "utf-8").toString("base64"),
      }, tab.sessionId).catch(() => {});
      return;
    }
    void cdp.send("Fetch.continueRequest", { requestId }, tab.sessionId).catch(() => {});
  });
  try {
    await cdp.send("Page.reload", {}, tab.sessionId);
    await waitFor(
      () => cdp.evalJs(tab.sessionId, `document.querySelectorAll("[data-virtual-index]").length >= 10`),
      5000, "transcrição virtualizada de 300 falas",
    );
    const res = await scrollAndAssertMonotonic(cdp, tab.sessionId, 300);
    return { ok: true, total: 300, ...res };
  } finally {
    off();
    await cdp.send("Fetch.disable", {}, tab.sessionId).catch(() => {});
    await cdp.closeTab(tab.targetId);
  }
}
