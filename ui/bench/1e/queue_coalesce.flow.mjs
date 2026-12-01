const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function verifyNavigationAndUi(cdp, tab) {
  await cdp.evalJs(tab.sessionId, `window.location.hash = "#/actions"`);
  await sleep(250);
  const actionsOk = await cdp.evalJs(tab.sessionId, `window.location.hash === "#/actions" && document.body.innerText.includes("Ações")`);
  if (!actionsOk) throw new Error("Rota #/actions não renderizou corretamente");

  await cdp.send("Emulation.setDeviceMetricsOverride", { width: 820, height: 700, deviceScaleFactor: 1, mobile: false }, tab.sessionId);
  await sleep(200);
  const collapsedNarrow = await cdp.evalJs(tab.sessionId, `document.querySelector("aside")?.getAttribute("data-collapsed") === "true"`);
  if (!collapsedNarrow) throw new Error("Sidebar não recolheu automaticamente abaixo de 900 px");

  await cdp.send("Emulation.setDeviceMetricsOverride", { width: 1280, height: 800, deviceScaleFactor: 1, mobile: false }, tab.sessionId);
  await sleep(200);
  const expandedWide = await cdp.evalJs(tab.sessionId, `document.querySelector("aside")?.getAttribute("data-collapsed") === "false"`);
  if (!expandedWide) throw new Error("Sidebar não restaurou estado expandido acima de 900 px");

  await cdp.evalJs(tab.sessionId, `window.dispatchEvent(new KeyboardEvent("keydown", { key: "k", ctrlKey: true, bubbles: true }))`);
  await sleep(150);
  const paletteOk = await cdp.evalJs(
    tab.sessionId,
    `Boolean(document.querySelector("[role='dialog'][aria-label='Paleta de comandos']")) && document.body.innerText.includes("Navegação")`,
  );
  if (!paletteOk) throw new Error("Paleta de comandos (Ctrl+K) não abriu com cabeçalhos de grupo");
  return { collapsedNarrow, paletteOk };
}

// Flow 1E: critério 6 (<= 2 GETs em rajada de 10 queue.changed em 2 s), rotas hash, sidebar responsiva e Ctrl+K
export default async function flow(cdp, ctx) {
  const enc = encodeURIComponent(ctx.token);
  const tab = await cdp.openTab(`${ctx.url}/#/meetings?token=${enc}`, 1280, 800);
  try {
    await sleep(1000);
    const loaded = await cdp.evalJs(tab.sessionId, `document.body.innerText.includes("Reuniões")`);
    if (!loaded) throw new Error("Workspace principal não carregou em #/meetings");

    const gets = [];
    const offNet = cdp.onEvent((m) => {
      if (m.sessionId !== tab.sessionId || m.method !== "Network.requestWillBeSent") return;
      const req = m.params?.request;
      if (req?.method === "GET" && req.url?.includes("/api/") && !req.url.includes("/api/events")) {
        gets.push(new URL(req.url).pathname);
      }
    });
    try {
      for (let i = 0; i < 10; i++) {
        const res = await fetch(`${ctx.url}/api/queue/pause`, {
          method: "POST",
          headers: { Authorization: `Bearer ${ctx.token}`, "Content-Type": "application/json" },
          body: "{}",
        });
        if (!res.ok) throw new Error(`Falha ao emitir queue.changed (${res.status})`);
        if (i < 9) await sleep(180);
      }
      await sleep(800);
    } finally {
      offNet();
    }

    if (gets.length < 1 || gets.length > 2) {
      throw new Error(`Critério 6 falhou: esperados 1..2 GETs, observados ${gets.length} (${gets.join(", ")})`);
    }
    const ui = await verifyNavigationAndUi(cdp, tab);
    return {
      gets_on_10_queue_events_in_2s: gets.length,
      sidebar_auto_collapsed_below_900: ui.collapsedNarrow ? 1 : 0,
      command_palette_ok: ui.paletteOk ? 1 : 0,
    };
  } finally {
    await cdp.closeTab(tab.targetId);
  }
}
