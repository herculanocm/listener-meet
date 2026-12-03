// Fluxo F6.7 (Critério 3): título editado numa janela aparece na outra em <= 1 s com 1 GET; excluir outra não recarrega a aberta.
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function waitFor(fn, timeoutMs, label) {
  const deadline = Date.now() + timeoutMs;
  let last;
  while (Date.now() < deadline) {
    last = await fn();
    if (last) return last;
    await sleep(30);
  }
  throw new Error(`Timeout aguardando ${label} (último valor: ${JSON.stringify(last)})`);
}

async function waitMeetingLoaded(cdp, sessionId) {
  return await waitFor(
    () => cdp.evalJs(sessionId, `document.querySelector('input[aria-label="Título da reunião"]')?.value || null`),
    5000, "título da reunião carregado",
  );
}

export default async function run(cdp, ctx) {
  const enc = encodeURIComponent(ctx.token);
  const tab1 = await cdp.openTab(`${ctx.url}/#/meetings/1?token=${enc}`, 1100, 760);
  const tab2 = await cdp.openTab(`${ctx.url}/#/meeting/1?token=${enc}`, 1100, 760);

  let detailGetsOnTab2 = 0;
  let patchOnTab1 = 0;
  let counting = false;
  const offNet = cdp.onEvent((m) => {
    if (!counting || m.method !== "Network.requestWillBeSent") return;
    const req = m.params?.request;
    if (m.sessionId === tab1.sessionId && req?.method === "PATCH" && /\/api\/meetings\/1(\?|$)/.test(req.url || "")) {
      patchOnTab1 += 1;
    }
    if (m.sessionId === tab2.sessionId && req?.method === "GET" && /\/api\/meetings\/1(\?|$)/.test(req.url || "")) {
      detailGetsOnTab2 += 1;
    }
  });

  try {
    const initialTitle = await waitMeetingLoaded(cdp, tab1.sessionId);
    await waitMeetingLoaded(cdp, tab2.sessionId);
    // Aguarda SSE e carga inicial assentarem
    await sleep(600);

    const newTitle = `Reunião sincronizada F6.7 (${Date.now() % 10000})`;
    await cdp.send("Page.bringToFront", {}, tab1.sessionId);
    await cdp.evalJs(tab1.sessionId, `(() => {
      const inp = document.querySelector('input[aria-label="Título da reunião"]');
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set;
      inp.focus();
      setter.call(inp, ${JSON.stringify(newTitle)});
      inp.dispatchEvent(new Event("input", { bubbles: true }));
    })()`);
    await sleep(50);
    counting = true;
    const t0 = Date.now();
    await cdp.evalJs(tab1.sessionId, `document.querySelector('input[aria-label="Título da reunião"]')?.blur()`);

    await waitFor(
      () => cdp.evalJs(tab2.sessionId, `document.querySelector('input[aria-label="Título da reunião"]')?.value === ${JSON.stringify(newTitle)}`),
      1000, `título sincronizado na janela 2 em <= 1 s (patchOnTab1=${patchOnTab1}, getsTab2=${detailGetsOnTab2})`,
    );
    const syncMs = Date.now() - t0;
    await sleep(650);
    const getsAfterTitle = detailGetsOnTab2;
    if (getsAfterTitle !== 1) {
      throw new Error(`Esperava exatamente 1 GET /api/meetings/1 na janela 2, obtido ${getsAfterTitle}`);
    }

    // Excluir outra reunião não deve disparar recarga na reunião 1 aberta
    const beforeOtherDel = detailGetsOnTab2;
    const listRes = await fetch(`${ctx.url}/api/meetings`, { headers: { Authorization: `Bearer ${ctx.token}` } });
    const listJson = await listRes.json();
    const other = (listJson.meetings || []).find((m) => Number(m.id) !== 1);
    if (other) {
      const delRes = await fetch(`${ctx.url}/api/meetings/${other.id}`, {
        method: "DELETE",
        headers: { Authorization: `Bearer ${ctx.token}` },
      });
      if (!delRes.ok) throw new Error(`DELETE /api/meetings/${other.id} falhou (${delRes.status})`);
    } else {
      await cdp.evalJs(tab1.sessionId, `(() => {
        const bc = new BroadcastChannel("listener-events");
        bc.postMessage({ name: "meetings.changed", data: { deleted_id: 9999 } });
        bc.close();
      })()`);
    }
    await sleep(750);
    const getsAfterOtherDel = detailGetsOnTab2 - beforeOtherDel;
    const stillOpen = await cdp.evalJs(tab2.sessionId, `document.querySelector('input[aria-label="Título da reunião"]')?.value === ${JSON.stringify(newTitle)}`);
    if (getsAfterOtherDel !== 0 || !stillOpen) {
      throw new Error(`Excluir outra reunião afetou a aberta: gets=${getsAfterOtherDel}, stillOpen=${stillOpen}`);
    }

    // Restaura título original para não poluir outros fluxos
    await fetch(`${ctx.url}/api/meetings/1`, {
      method: "PATCH",
      headers: { Authorization: `Bearer ${ctx.token}`, "Content-Type": "application/json" },
      body: JSON.stringify({ title: initialTitle }),
    });

    return {
      ok: true,
      sync_ms: syncMs,
      detail_gets_on_tab2: getsAfterTitle,
      gets_on_other_meeting_delete: getsAfterOtherDel,
      deleted_real_other_id: other ? other.id : null,
    };
  } finally {
    offNet();
    await cdp.closeTab(tab2.targetId);
    await cdp.closeTab(tab1.targetId);
  }
}
