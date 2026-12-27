// F6.22. O serviço real é coberto pelo pytest. A sonda controla as fases para testar o SSE e a remontagem.
import path from "node:path";

export default async function run(cdp, ctx) {
  const tab = await cdp.openTab(`${ctx.url}/#/settings?token=${encodeURIComponent(ctx.token)}`, 1200, 800);
  const js = (code) => cdp.evalJs(tab.sessionId, code);
  const target = path.join(ctx.tmpBase, "destino");
  let state = { status: "idle", seq: 0, percent: 0, files: [] };
  let posted = "", cancelled = "";
  const off = cdp.onEvent((m) => {
    if (m.sessionId !== tab.sessionId || m.method !== "Fetch.requestPaused") return;
    const { requestId, request } = m.params;
    if (request.method === "POST") {
      if (request.url.endsWith("/cancel")) {
        cancelled = JSON.parse(request.postData).id;
        state = { ...state, seq: state.seq + 1, status: "cancelled" };
      }
      else {
        posted = JSON.parse(request.postData).target_dir;
        state = { id: "op1", status: "running", seq: state.seq + 1, percent: 25, files: [{ name: "listener.db", stage: "copying" }] };
      }
    }
    void cdp.send("Fetch.fulfillRequest", {
      requestId, responseCode: 200, responseHeaders: [{ name: "Content-Type", value: "application/json" }],
      body: Buffer.from(JSON.stringify(state)).toString("base64"),
    }, tab.sessionId);
  });
  async function wait(code) {
    for (let i = 0; i < 120; i++) {
      if (await js(code)) return;
      await new Promise((resolve) => setTimeout(resolve, 50));
    }
    throw new Error("Estado do backup não atingido em " + code);
  }
  const select = (category) => js(`document.querySelector('[data-settings-cat="${category}"]').click()`);
  const click = (label) => js(`Array.from(document.querySelectorAll("button")).find(b => b.textContent.trim() === "${label}").click()`);
  try {
    await cdp.send("Fetch.enable", { patterns: [{ urlPattern: "*api/storage/backup*" }] }, tab.sessionId);
    await wait('!!document.querySelector("[data-settings-cat=search]")');
    await select("search");
    await wait('!!document.querySelector("#backup-target")');
    await js(`(() => {
      const el = document.querySelector("#backup-target");
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(el, ${JSON.stringify(target)});
      el.dispatchEvent(new Event("input", { bubbles: true }));
    })()`);
    await wait('Array.from(document.querySelectorAll("button")).some(b => !b.disabled && b.textContent.includes("Fazer backup"))');
    await click("Fazer backup");
    await wait('document.querySelector("progress")?.value === 25');
    if (posted !== target) throw new Error("Destino divergente");
    await select("keys");
    await wait('!document.querySelector("#backup-target")');
    await select("search");
    await wait('document.querySelector("progress")?.value === 25');
    await click("Cancelar backup");
    await wait('document.body.innerText.includes("Backup cancelado")');
    if (cancelled !== "op1") throw new Error("Cancelamento sem id da operação");
    state = { id: "op2", status: "done", seq: state.seq + 1, percent: 100, files: [{ name: "listener.db", stage: "verified" }],
      total_bytes: 123456, meetings_count: 2 };
    await js(`(() => {
      const bus = new BroadcastChannel("listener-events");
      bus.postMessage({ name: "resync", data: {} });
      bus.postMessage({ name: "storage.backup", data: { seq: 1, status: "running", files: [], percent: 10 } });
      bus.close();
    })()`);
    await wait('document.body.innerText.includes("Backup verificado") && document.body.innerText.includes("2 reuniões")');
    return { ok: true, progress: true, reconnect: true, cancel: true, verified: true };
  } finally {
    off();
    await cdp.closeTab(tab.targetId);
  }
}
