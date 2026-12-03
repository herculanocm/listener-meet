// Fluxo F6.7 (Critério 3 e regressão C5): título editado numa janela aparece na outra em <= 1 s com 1 GET; janela de origem faz 1 GET; excluir outra não recarrega a aberta.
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

function attachDetailGetCounter(cdp, tab1Id, tab2Id) {
  const counts = { tab1: 0, tab2: 0, counting: false };
  const off = cdp.onEvent((m) => {
    if (!counts.counting || m.method !== "Network.requestWillBeSent") return;
    const req = m.params?.request;
    if (req?.method !== "GET" || !/\/api\/meetings\/1(\?|$)/.test(req.url || "")) return;
    if (m.sessionId === tab1Id) counts.tab1 += 1;
    if (m.sessionId === tab2Id) counts.tab2 += 1;
  });
  return { counts, off };
}

async function editTitleOnTab(cdp, sessionId, newTitle) {
  await cdp.send("Page.bringToFront", {}, sessionId);
  await cdp.evalJs(sessionId, `(() => {
    const inp = document.querySelector('input[aria-label="Título da reunião"]');
    inp.focus();
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(inp, ${JSON.stringify(newTitle)});
    inp.dispatchEvent(new Event("input", { bubbles: true }));
  })()`);
  await sleep(50);
  const t0 = Date.now();
  await cdp.evalJs(sessionId, `document.querySelector('input[aria-label="Título da reunião"]')?.blur()`);
  return t0;
}

async function deleteOtherMeetingOrBroadcast(cdp, tab1Id, ctx) {
  const listRes = await fetch(`${ctx.url}/api/meetings`, { headers: { Authorization: `Bearer ${ctx.token}` } });
  const other = ((await listRes.json()).meetings || []).find((m) => Number(m.id) !== 1);
  if (other) {
    const delRes = await fetch(`${ctx.url}/api/meetings/${other.id}`, { method: "DELETE", headers: { Authorization: `Bearer ${ctx.token}` } });
    if (!delRes.ok) throw new Error(`DELETE /api/meetings/${other.id} falhou (${delRes.status})`);
    return other.id;
  }
  await cdp.evalJs(tab1Id, `(() => { const bc = new BroadcastChannel("listener-events"); bc.postMessage({ name: "meetings.changed", data: { deleted_id: 9999 } }); bc.close(); })()`);
  return null;
}

export default async function run(cdp, ctx) {
  const enc = encodeURIComponent(ctx.token);
  const tab1 = await cdp.openTab(`${ctx.url}/#/meetings/1?token=${enc}`, 1100, 760);
  const tab2 = await cdp.openTab(`${ctx.url}/#/meeting/1?token=${enc}`, 1100, 760);
  const spy = attachDetailGetCounter(cdp, tab1.sessionId, tab2.sessionId);
  try {
    const readTitle = (sid) => waitFor(() => cdp.evalJs(sid, `document.querySelector('input[aria-label="Título da reunião"]')?.value || null`), 5000, "título carregado");
    const initialTitle = await readTitle(tab1.sessionId);
    await readTitle(tab2.sessionId);
    await sleep(600);

    const newTitle = `Reunião sincronizada F6.7 (${Date.now() % 10000})`;
    spy.counts.counting = true;
    const t0 = await editTitleOnTab(cdp, tab1.sessionId, newTitle);
    await waitFor(() => cdp.evalJs(tab2.sessionId, `document.querySelector('input[aria-label="Título da reunião"]')?.value === ${JSON.stringify(newTitle)}`), 1000, "título sincronizado na janela 2");
    const syncMs = Date.now() - t0;
    await sleep(650);
    const tab1Gets = spy.counts.tab1;
    const tab2Gets = spy.counts.tab2;
    if (tab2Gets !== 1) throw new Error(`Esperava 1 GET /api/meetings/1 na janela 2, obtido ${tab2Gets}`);
    if (tab1Gets !== 1) throw new Error(`Esperava 1 GET /api/meetings/1 na janela 1 (sem eco duplicado), obtido ${tab1Gets}`);

    const beforeOther = spy.counts.tab2;
    const deletedOtherId = await deleteOtherMeetingOrBroadcast(cdp, tab1.sessionId, ctx);
    await sleep(750);
    const getsAfterOther = spy.counts.tab2 - beforeOther;
    const stillOpen = await cdp.evalJs(tab2.sessionId, `document.querySelector('input[aria-label="Título da reunião"]')?.value === ${JSON.stringify(newTitle)}`);
    if (getsAfterOther !== 0 || !stillOpen) throw new Error(`Excluir outra reunião afetou a aberta: gets=${getsAfterOther}, stillOpen=${stillOpen}`);

    await fetch(`${ctx.url}/api/meetings/1`, { method: "PATCH", headers: { Authorization: `Bearer ${ctx.token}`, "Content-Type": "application/json" }, body: JSON.stringify({ title: initialTitle }) });
    return { ok: true, sync_ms: syncMs, detail_gets_on_tab1: tab1Gets, detail_gets_on_tab2: tab2Gets, gets_on_other_meeting_delete: getsAfterOther, deleted_real_other_id: deletedOtherId };
  } finally {
    spy.off();
    await cdp.closeTab(tab2.targetId);
    await cdp.closeTab(tab1.targetId);
  }
}
