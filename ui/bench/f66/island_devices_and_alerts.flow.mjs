// Fluxo F6.6 (U-219 e listas vivas): alerta de canal perdido na ilha, toast só com ilha recolhida, resync e /api/devices gravando.
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const MSG_L = "Microfone desconectado: gravando silêncio até ele voltar.";
const MSG_R = "Saída de áudio desconectada: gravando silêncio até ela voltar.";

const DEVICES_V1 = {
  mics: [{ id: "mic-1", name: "Mic Notebook", channels: 1, sample_rate: 16000, is_default: true }],
  outputs: [{ id: "out-1", name: "Alto-falante", is_default: true }],
  apps: [{ pid: 101, exe: "ms-teams.exe", title: "Teams", is_meeting: true, level: 0.2 }],
  monitors: [],
};

const DEVICES_V2 = {
  mics: [
    ...DEVICES_V1.mics,
    { id: "mic-2", name: "Fone USB", channels: 1, sample_rate: 16000, is_default: false },
  ],
  outputs: [
    ...DEVICES_V1.outputs,
    { id: "out-2", name: "Fone USB Stereo", is_default: false },
  ],
  apps: DEVICES_V1.apps,
  monitors: [],
};

const RESYNC_STATE = {
  state: "recording", active: true, meeting_id: 1, elapsed_s: 15,
  source_label: "Sistema inteiro", lost_channels: ["L"],
};

async function waitFor(fn, timeoutMs, label) {
  const deadline = Date.now() + timeoutMs;
  let lastVal;
  while (Date.now() < deadline) {
    lastVal = await fn();
    if (lastVal) return lastVal;
    await sleep(50);
  }
  throw new Error(`Timeout aguardando ${label} (último valor: ${JSON.stringify(lastVal)})`);
}

async function waitSseReady(ctx, timeoutMs = 6000) {
  await waitFor(async () => {
    try {
      const res = await fetch(`${ctx.url}/api/debug/stats`, { headers: { Authorization: `Bearer ${ctx.token}` } });
      return res.ok && (await res.json()).sse_subscribers >= 1;
    } catch {
      return false;
    }
  }, timeoutMs, "assinante SSE");
}

async function publishBusEvent(cdp, sessionId, name, data) {
  await cdp.evalJs(
    sessionId,
    `new Promise((resolve) => {
      const bc = new BroadcastChannel("listener-events");
      bc.postMessage({ name: ${JSON.stringify(name)}, data: ${JSON.stringify(data)} });
      setTimeout(() => { bc.close(); resolve(true); }, 30);
    })`,
  );
}

function toastCountExpr(needle) {
  return `Array.from(document.querySelectorAll("div")).filter((el) => el.childElementCount === 0 && (el.textContent || "").trim() === ${JSON.stringify(needle)}).length`;
}

function attachIslandMocks(cdp, sessionId) {
  const state = { devicesCalls: 0, resyncCalls: 0 };
  const payloads = [DEVICES_V1, DEVICES_V2];
  const off = cdp.onEvent((m) => {
    if (m.sessionId !== sessionId || m.method !== "Fetch.requestPaused") return;
    const { requestId, request } = m.params;
    const url = request?.url || "";
    const fulfill = (obj) =>
      cdp.send("Fetch.fulfillRequest", {
        requestId, responseCode: 200,
        responseHeaders: [{ name: "Content-Type", value: "application/json" }],
        body: Buffer.from(JSON.stringify(obj), "utf-8").toString("base64"),
      }, sessionId).catch(() => {});

    if (url.includes("/api/devices")) {
      state.devicesCalls += 1;
      void fulfill(payloads[Math.min(state.devicesCalls - 1, payloads.length - 1)]);
    } else if (url.includes("/api/recording/state")) {
      state.resyncCalls += 1;
      void fulfill(RESYNC_STATE);
    } else {
      void cdp.send("Fetch.continueRequest", { requestId }, sessionId).catch(() => {});
    }
  });
  return { state, off };
}

async function readSelectLabels(cdp, sessionId, testId) {
  return await cdp.evalJs(
    sessionId,
    `Array.from(document.querySelectorAll('[data-testid="${testId}"] option')).map((o) => (o.textContent || "").trim())`,
  );
}

async function verifyAlertsWithIslandVisible(cdp, islandTab, toastTab) {
  await publishBusEvent(cdp, toastTab.sessionId, "recording.state", {
    state: "recording", active: true, meeting_id: 1, elapsed_s: 12,
    source_label: "Sistema inteiro", lost_channels: [],
  });
  await waitFor(
    () => cdp.evalJs(islandTab.sessionId, `(document.body.innerText || "").includes("gravando")`),
    3000, "ilha em estado gravando",
  );

  await publishBusEvent(cdp, toastTab.sessionId, "recording.device", { channel: "L", kind: "device_lost", endpoint_id: "mic-1" });
  await waitFor(
    () => cdp.evalJs(islandTab.sessionId, `(document.querySelector('[data-testid="island-device-alert"]')?.textContent || "").includes(${JSON.stringify(MSG_L)})`),
    3000, "alerta L na ilha",
  );

  await publishBusEvent(cdp, toastTab.sessionId, "recording.device", { channel: "R", kind: "device_lost", endpoint_id: "out-1" });
  await waitFor(
    () => cdp.evalJs(islandTab.sessionId, `(() => {
      const txt = document.querySelector('[data-testid="island-device-alert"]')?.textContent || "";
      return txt.includes(${JSON.stringify(MSG_L)}) && txt.includes(${JSON.stringify(MSG_R)});
    })()`),
    3000, "alertas L e R na ilha",
  );

  await sleep(250);
  const toastSuppressed = await cdp.evalJs(toastTab.sessionId, `!(document.body.innerText || "").includes("desconectad")`);
  if (!toastSuppressed) throw new Error("Toast mostrou aviso U-219 com a ilha visível");

  await publishBusEvent(cdp, toastTab.sessionId, "recording.device", { channel: "L", kind: "device_back", endpoint_id: "mic-1" });
  await waitFor(
    () => cdp.evalJs(islandTab.sessionId, `(() => {
      const txt = document.querySelector('[data-testid="island-device-alert"]')?.textContent || "";
      return !txt.includes(${JSON.stringify(MSG_L)}) && txt.includes(${JSON.stringify(MSG_R)});
    })()`),
    3000, "saída do alerta L após device_back",
  );

  await publishBusEvent(cdp, toastTab.sessionId, "recording.device", { channel: "R", kind: "device_back", endpoint_id: "out-1" });
  await waitFor(
    () => cdp.evalJs(islandTab.sessionId, `!document.querySelector('[data-testid="island-device-alert"]')`),
    3000, "remoção do alerta após device_back em R",
  );
  const warning = "A saída agora inclui o sistema inteiro.";
  await publishBusEvent(cdp, toastTab.sessionId, "recording.tick", { capture_warning: warning, capture_failed: false });
  await waitFor(() => cdp.evalJs(islandTab.sessionId, `document.body.innerText.includes(${JSON.stringify(warning)})`), 3000, "fallback");
  await publishBusEvent(cdp, toastTab.sessionId, "recording.tick", { capture_warning: "", capture_failed: false });
  await waitFor(() => cdp.evalJs(islandTab.sessionId, `!document.body.innerText.includes(${JSON.stringify(warning)})`), 3000, "volta ao app");
  await publishBusEvent(cdp, toastTab.sessionId, "recording.tick", { capture_warning: "A captura de áudio parou.", capture_failed: true });
  await waitFor(() => cdp.evalJs(islandTab.sessionId, `document.body.innerText.includes("interrompida")
    && document.body.innerText.includes("A captura de áudio parou.")`), 3000, "interrupção da captura");
  return { capture_failure_ok: true, island_alerts_ok: true, toast_suppressed_when_visible: true };
}

async function verifyResyncAlert(cdp, islandTab, toastTab, state) {
  await publishBusEvent(cdp, toastTab.sessionId, "resync", {});
  await waitFor(
    () => cdp.evalJs(islandTab.sessionId, `(document.querySelector('[data-testid="island-device-alert"]')?.textContent || "").includes(${JSON.stringify(MSG_L)})`),
    3000, "alerta L após resync",
  );
  await publishBusEvent(cdp, toastTab.sessionId, "recording.device", { channel: "L", kind: "device_back", endpoint_id: "mic-1" });
  await waitFor(
    () => cdp.evalJs(islandTab.sessionId, `!document.querySelector('[data-testid="island-device-alert"]')`),
    3000, "limpeza do alerta após resync",
  );
  return state.resyncCalls >= 1;
}

async function verifyLiveDeviceLists(cdp, islandTab, state) {
  await cdp.evalJs(islandTab.sessionId, `document.querySelector('button[title="Dispositivos de áudio"]')?.click()`);
  await waitFor(() => state.devicesCalls >= 1, 3000, "1ª chamada GET /api/devices");
  await waitFor(async () => {
    const mics = await readSelectLabels(cdp, islandTab.sessionId, "island-mic-select");
    const outs = await readSelectLabels(cdp, islandTab.sessionId, "island-output-select");
    return mics.includes("Mic Notebook") && outs.includes("Sistema inteiro: Alto-falante") && outs.includes("ms-teams.exe");
  }, 3000, "opções iniciais dos selects da ilha");

  await cdp.evalJs(islandTab.sessionId, `document.querySelector('button[title="Dispositivos de áudio"]')?.click()`);
  await waitFor(
    () => cdp.evalJs(islandTab.sessionId, `!document.querySelector('[data-testid="island-mic-select"]')`),
    2000, "fechamento do painel de dispositivos",
  );
  await sleep(150);
  if (state.devicesCalls !== 1) throw new Error(`Esperava 1 chamada /api/devices antes de reabrir, obtido ${state.devicesCalls}`);

  await cdp.evalJs(islandTab.sessionId, `document.querySelector('button[title="Dispositivos de áudio"]')?.click()`);
  await waitFor(() => state.devicesCalls >= 2, 3000, "2ª chamada GET /api/devices ao reabrir gravando");
  await waitFor(async () => {
    const mics = await readSelectLabels(cdp, islandTab.sessionId, "island-mic-select");
    const outs = await readSelectLabels(cdp, islandTab.sessionId, "island-output-select");
    return mics.includes("Fone USB") && outs.includes("Sistema inteiro: Fone USB Stereo");
  }, 3000, "opções atualizadas com novo fone USB");
  return state.devicesCalls;
}

async function verifyResyncAndLiveDeviceLists(cdp, islandTab, toastTab) {
  await cdp.send("Fetch.enable", {
    patterns: [
      { urlPattern: "*://127.0.0.1:*/api/devices*" },
      { urlPattern: "*://127.0.0.1:*/api/recording/state*" },
    ],
  }, islandTab.sessionId);
  const { state, off } = attachIslandMocks(cdp, islandTab.sessionId);
  try {
    const resyncOk = await verifyResyncAlert(cdp, islandTab, toastTab, state);
    const devicesCalls = await verifyLiveDeviceLists(cdp, islandTab, state);
    return { resync_alert_ok: resyncOk, devices_calls_while_recording: devicesCalls };
  } finally {
    off();
    await cdp.send("Fetch.disable", {}, islandTab.sessionId).catch(() => {});
  }
}

async function verifyToastWithIslandClosed(cdp, toastTab) {
  await waitFor(
    () => cdp.evalJs(toastTab.sessionId, `window.localStorage.getItem("listener.island.visible") !== "1"`),
    3000, "listener.island.visible deixar de ser '1' ao fechar a ilha",
  );

  await publishBusEvent(cdp, toastTab.sessionId, "recording.device", { channel: "L", kind: "device_lost", endpoint_id: "mic-1" });
  await waitFor(() => cdp.evalJs(toastTab.sessionId, `${toastCountExpr(MSG_L)} === 1`), 3000, "toast U-219 para L com ilha fechada");

  await publishBusEvent(cdp, toastTab.sessionId, "recording.device", { channel: "L", kind: "device_lost", endpoint_id: "mic-1" });
  await sleep(200);
  const countL = await cdp.evalJs(toastTab.sessionId, toastCountExpr(MSG_L));
  if (countL !== 1) throw new Error(`Toast U-219 para L duplicou (${countL})`);

  await publishBusEvent(cdp, toastTab.sessionId, "recording.device", { channel: "R", kind: "device_lost", endpoint_id: "out-1" });
  await waitFor(() => cdp.evalJs(toastTab.sessionId, `${toastCountExpr(MSG_R)} === 1`), 3000, "toast U-219 para R com ilha fechada");

  await publishBusEvent(cdp, toastTab.sessionId, "recording.device", { channel: "L", kind: "device_back", endpoint_id: "mic-1" });
  await publishBusEvent(cdp, toastTab.sessionId, "recording.device", { channel: "R", kind: "device_back", endpoint_id: "out-1" });
  await waitFor(
    () => cdp.evalJs(toastTab.sessionId, `${toastCountExpr(MSG_L)} === 0 && ${toastCountExpr(MSG_R)} === 0`),
    3000, "limpeza dos toasts após device_back",
  );
  return { toast_shown_when_hidden: true, toast_no_duplicate: countL === 1 };
}

export default async function flow(cdp, ctx) {
  const enc = encodeURIComponent(ctx.token);
  let toastTab = null;
  let islandTab = null;
  try {
    toastTab = await cdp.openTab(`${ctx.url}/overlay.html#/overlay/toast?token=${enc}`, 384, 220);
    await waitSseReady(ctx);
    await waitFor(
      () => cdp.evalJs(toastTab.sessionId, `performance.getEntriesByType("resource").some((e) => e.name.includes("/api/toasts/recent"))`),
      4000, "toast inicializado",
    );
    islandTab = await cdp.openTab(`${ctx.url}/overlay.html#/overlay/island?token=${enc}`, 384, 260);
    await cdp.send("Page.bringToFront", {}, islandTab.sessionId);
    await waitFor(
      () => cdp.evalJs(
        islandTab.sessionId,
        `Boolean(document.querySelector('[data-testid="island-clock"]')) && window.localStorage.getItem("listener.island.visible") === "1" && performance.getEntriesByType("resource").some((e) => e.name.includes("/api/status"))`,
      ),
      4000, "ilha montada, visível e /api/status concluído",
    );
    await sleep(150);

    const partA = await verifyAlertsWithIslandVisible(cdp, islandTab, toastTab);
    const partC = await verifyResyncAndLiveDeviceLists(cdp, islandTab, toastTab);

    await cdp.closeTab(islandTab.targetId);
    islandTab = null;
    await cdp.send("Page.bringToFront", {}, toastTab.sessionId);
    const partB = await verifyToastWithIslandClosed(cdp, toastTab);
    return { ok: true, ...partA, ...partB, ...partC };
  } finally {
    if (islandTab) await cdp.closeTab(islandTab.targetId).catch(() => {});
    if (toastTab) await cdp.closeTab(toastTab.targetId).catch(() => {});
  }
}
