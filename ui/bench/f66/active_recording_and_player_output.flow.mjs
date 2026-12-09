// Fluxo F6.6+: troca de fone/microfone em ActiveRecordingView (fora da ilha) e saída de áudio no PlayerDock.
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const DEVICES_BASE = {
  mics: [{ id: "mic-1", name: "Mic Notebook", channels: 1, sample_rate: 16000, is_default: true }],
  outputs: [{ id: "out-1", name: "Alto-falante", is_default: true }],
  apps: [{ pid: 101, exe: "ms-teams.exe", title: "Teams", is_meeting: true, level: 0.2 }],
  monitors: [],
};

const DEVICES_WITH_HEADSET = {
  mics: [...DEVICES_BASE.mics, { id: "mic-usb", name: "Fone USB Mic", channels: 1, sample_rate: 16000, is_default: false }],
  outputs: [...DEVICES_BASE.outputs, { id: "out-usb", name: "Fone USB Stereo", is_default: false }],
  apps: DEVICES_BASE.apps,
  monitors: [],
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

function applyMockDeviceSwitch(state, body) {
  state.switchPayloads.push(body);
  if (state.failNextSwitch) {
    state.failNextSwitch = false;
    return { ok: false, error: "saída ocupada", mic: null, source_switched: false, recording: state.rec };
  }
  if (body.mic_device_id) {
    state.rec = {
      ...state.rec,
      mic_device_id: body.mic_device_id,
      mic_open_id: body.mic_device_id === "follow" ? "mic-1" : body.mic_device_id,
      mic_label: body.mic_device_id === "mic-usb" ? "Fone USB Mic" : "Padrão (Mic Notebook)",
    };
  }
  if ("output_id" in body || "source_kind" in body) {
    state.rec = {
      ...state.rec,
      source_kind: body.source_kind || "system",
      output_id: body.output_id || "",
      output_open_id: body.output_id || "out-1",
      source_label: body.source_label || "Sistema inteiro",
    };
  }
  return { ok: true, mic: { ok: true, endpoint_id: state.rec.mic_open_id, message: "" }, source_switched: true, recording: state.rec };
}

function createRecordingMockState() {
  return {
    withHeadset: false,
    failNextSwitch: false,
    devicesCalls: 0,
    switchPayloads: [],
    rec: {
      state: "recording", active: true, meeting_id: 1, title: "Daily", elapsed_s: 12,
      mic_device_id: "follow", mic_open_id: "mic-1", mic_label: "Padrão (Mic Notebook)",
      source_kind: "system", source_pid: null, output_id: "", output_open_id: "out-1",
      source_label: "Sistema inteiro", lost_channels: [],
    },
  };
}

function attachRecordingMocks(cdp, sessionId) {
  const state = createRecordingMockState();
  const fulfill = (requestId, obj) =>
    cdp.send("Fetch.fulfillRequest", {
      requestId, responseCode: 200,
      responseHeaders: [{ name: "Content-Type", value: "application/json" }],
      body: Buffer.from(JSON.stringify(obj), "utf-8").toString("base64"),
    }, sessionId).catch(() => {});

  const off = cdp.onEvent((m) => {
    if (m.sessionId !== sessionId || m.method !== "Fetch.requestPaused") return;
    const { requestId, request } = m.params;
    const url = request?.url || "";
    if (url.includes("/api/devices")) {
      state.devicesCalls += 1;
      void fulfill(requestId, state.withHeadset ? DEVICES_WITH_HEADSET : DEVICES_BASE);
    } else if (url.includes("/api/recording/devices") && request.method === "POST") {
      void fulfill(requestId, applyMockDeviceSwitch(state, JSON.parse(request.postData || "{}")));
    } else {
      void cdp.send("Fetch.continueRequest", { requestId }, sessionId).catch(() => {});
    }
  });
  return { state, off };
}

async function selectValue(cdp, sessionId, testId, value) {
  await cdp.evalJs(
    sessionId,
    `(() => {
      const sel = document.querySelector('[data-testid="${testId}"]');
      if (!sel) throw new Error("select ausente: ${testId}");
      const setter = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value").set;
      setter.call(sel, ${JSON.stringify(value)});
      sel.dispatchEvent(new Event("change", { bubbles: true }));
    })()`,
  );
}

async function exerciseActiveRecordingControls(cdp, sessionId, state) {
  await waitFor(() => state.devicesCalls >= 1, 4000, "carga inicial de dispositivos");
  await publishBusEvent(cdp, sessionId, "recording.state", state.rec);
  await waitFor(() => cdp.evalJs(sessionId, `Boolean(document.querySelector('[data-testid="active-mic-select"]'))`), 4000, "ActiveRecordingView visível");

  state.withHeadset = true;
  await publishBusEvent(cdp, sessionId, "devices.changed", { mics: 2, outputs: 2 });
  await waitFor(
    () => cdp.evalJs(sessionId, `Array.from(document.querySelectorAll('[data-testid="active-mic-select"] option')).some((o) => o.value === "mic-usb") && Array.from(document.querySelectorAll('[data-testid="active-output-select"] option')).some((o) => o.value === "out:out-usb")`),
    4000, "fone USB aparecer nos selects da gravação ativa",
  );

  await selectValue(cdp, sessionId, "active-mic-select", "mic-usb");
  await waitFor(
    () => cdp.evalJs(sessionId, `document.querySelector('[data-testid="active-mic-select"]')?.value === "mic-usb" && (document.body.innerText || "").includes("Microfone (Fone USB Mic)")`),
    3000, "troca de microfone refletida no select e no medidor",
  );

  await selectValue(cdp, sessionId, "active-output-select", "out:out-usb");
  await waitFor(
    () => cdp.evalJs(sessionId, `document.querySelector('[data-testid="active-output-select"]')?.value === "out:out-usb" && (document.body.innerText || "").includes("Saída (Sistema: Fone USB Stereo)")`),
    3000, "troca de saída refletida no select e no medidor",
  );

  state.failNextSwitch = true;
  await selectValue(cdp, sessionId, "active-output-select", "system:");
  await waitFor(() => cdp.evalJs(sessionId, `(document.body.innerText || "").includes("saída ocupada")`), 3000, "erro visível quando troca falha");
}

async function verifyActiveRecordingSwitching(cdp, ctx) {
  const enc = encodeURIComponent(ctx.token);
  const tab = await cdp.openTab(`${ctx.url}/#/preflight?token=${enc}`, 1100, 680);
  await cdp.send("Fetch.enable", {
    patterns: [{ urlPattern: "*://127.0.0.1:*/api/devices*" }, { urlPattern: "*://127.0.0.1:*/api/recording/devices*" }],
  }, tab.sessionId);
  const { state, off } = attachRecordingMocks(cdp, tab.sessionId);
  try {
    await exerciseActiveRecordingControls(cdp, tab.sessionId, state);
    return { ok: true, devices_refreshed_on_sse: state.devicesCalls >= 2, switch_calls: state.switchPayloads.length };
  } finally {
    off();
    await cdp.send("Fetch.disable", {}, tab.sessionId).catch(() => {});
    await cdp.closeTab(tab.targetId).catch(() => {});
  }
}

async function instrumentPlayerAudio(cdp, sessionId) {
  await cdp.evalJs(sessionId, `(() => {
    const calls = { setSinkId: [], loads: 0 };
    window.__PLAYER_OUT_TEST__ = calls;
    const el = document.querySelector("audio");
    let curSink = "";
    Object.defineProperty(el, "sinkId", { get: () => curSink, configurable: true });
    el.setSinkId = async (id) => { curSink = String(id || ""); calls.setSinkId.push(curSink); };
    const origLoad = el.load.bind(el);
    el.load = () => { calls.loads += 1; origLoad(); };
    if (!navigator.mediaDevices) {
      Object.defineProperty(navigator, "mediaDevices", { value: new EventTarget(), configurable: true });
    }
    navigator.mediaDevices.enumerateDevices = async () => [
      { kind: "audiooutput", deviceId: "default", label: "Padrão" },
      { kind: "audiooutput", deviceId: "sink-bt", label: "Fone Bluetooth Pro" },
    ];
  })()`);
}

async function exercisePlayerSinkMenu(cdp, sessionId) {
  await cdp.evalJs(sessionId, `document.querySelector('[data-testid="player-output-btn"]')?.click()`);
  await waitFor(
    () => cdp.evalJs(sessionId, `Array.from(document.querySelectorAll('[role="menuitemradio"]')).some((b) => (b.textContent || "").includes("Fone Bluetooth Pro"))`),
    3000, "opção Fone Bluetooth Pro no menu do player",
  );
  await cdp.evalJs(sessionId, `Array.from(document.querySelectorAll('[role="menuitemradio"]')).find((b) => (b.textContent || "").includes("Fone Bluetooth Pro"))?.click()`);
  await waitFor(
    () => cdp.evalJs(sessionId, `window.__PLAYER_OUT_TEST__.setSinkId.includes("sink-bt") && window.localStorage.getItem("listener.player.sink_id") === "sink-bt"`),
    3000, "setSinkId aplicado e salvo no localStorage",
  );
  await cdp.evalJs(sessionId, `document.querySelector('[data-testid="player-output-btn"]')?.click()`);
  await waitFor(() => cdp.evalJs(sessionId, `Boolean(document.querySelector('[role="menu"]'))`), 2000, "reabertura do menu de saída");
  await cdp.evalJs(sessionId, `Array.from(document.querySelectorAll('[role="menuitemradio"]')).find((b) => (b.textContent || "").includes("Padrão do sistema"))?.click()`);
  await waitFor(
    () => cdp.evalJs(sessionId, `window.__PLAYER_OUT_TEST__.setSinkId.at(-1) === "" && !window.localStorage.getItem("listener.player.sink_id")`),
    3000, "volta para padrão do sistema no player",
  );
}

async function exercisePlayerRebindTriggers(cdp, sessionId) {
  await waitFor(
    () => cdp.evalJs(sessionId, `(document.querySelector("audio")?.readyState ?? 0) >= 1`),
    3000, "áudio pronto após retorno ao padrão",
  );
  const beforeSse = await cdp.evalJs(sessionId, `(() => { const el = document.querySelector("audio"); el.playbackRate = 1.5; return window.__PLAYER_OUT_TEST__.loads; })()`);
  await publishBusEvent(cdp, sessionId, "devices.changed", { mics: 2, outputs: 2 });
  await waitFor(
    () => cdp.evalJs(sessionId, `window.__PLAYER_OUT_TEST__.loads > ${beforeSse} && (document.querySelector("audio")?.readyState ?? 0) >= 1`),
    3000, "reload suave via SSE devices.changed",
  );
  const beforeDom = await cdp.evalJs(sessionId, `window.__PLAYER_OUT_TEST__.loads`);
  await cdp.evalJs(sessionId, `navigator.mediaDevices.dispatchEvent(new Event("devicechange"))`);
  await waitFor(
    () => cdp.evalJs(sessionId, `window.__PLAYER_OUT_TEST__.loads > ${beforeDom} && (document.querySelector("audio")?.readyState ?? 0) >= 1`),
    3000, "reload suave via evento devicechange",
  );
  const rateAfter = await cdp.evalJs(sessionId, `document.querySelector("audio")?.playbackRate`);
  if (Math.abs(Number(rateAfter) - 1.5) > 0.01) throw new Error(`playbackRate perdido após rebind: ${rateAfter}`);
  return rateAfter;
}

async function verifyPlayerOutputSwitching(cdp, ctx) {
  const enc = encodeURIComponent(ctx.token);
  const tab = await cdp.openTab(`${ctx.url}/#/meetings/1?token=${enc}`, 1100, 680);
  try {
    await waitFor(
      () => cdp.evalJs(tab.sessionId, `Boolean(document.querySelector('[data-testid="player-output-btn"]')) && Boolean(document.querySelector("audio")?.src) && (document.querySelector("audio")?.readyState ?? 0) >= 1`),
      5000, "PlayerDock e <audio> prontos",
    );
    await instrumentPlayerAudio(cdp, tab.sessionId);
    await exercisePlayerSinkMenu(cdp, tab.sessionId);
    const rateAfter = await exercisePlayerRebindTriggers(cdp, tab.sessionId);
    return {
      ok: true,
      sink_calls: await cdp.evalJs(tab.sessionId, `window.__PLAYER_OUT_TEST__.setSinkId`),
      rebind_loads: await cdp.evalJs(tab.sessionId, `window.__PLAYER_OUT_TEST__.loads`),
      rate_preserved: rateAfter,
    };
  } finally {
    await cdp.closeTab(tab.targetId).catch(() => {});
  }
}

export default async function flow(cdp, ctx) {
  const activeRec = await verifyActiveRecordingSwitching(cdp, ctx);
  const playerOut = await verifyPlayerOutputSwitching(cdp, ctx);
  return { ok: true, active_recording: activeRec, player_output: playerOut };
}
