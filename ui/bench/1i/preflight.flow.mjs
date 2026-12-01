const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const TINY_JPEG_B64 = "/9j/4AAQSkZJRgABAQEASABIAAD/2wBDAP//////////////////////////////////////////////////////////////////////////////////////wgALCAABAAEBAREA/8QAFBABAAAAAAAAAAAAAAAAAAAAAP/aAAgBAQABPxA=";

async function fetchStats(ctx) {
  const res = await fetch(`${ctx.url}/api/debug/stats`, { headers: { Authorization: `Bearer ${ctx.token}` } });
  if (!res.ok) throw new Error(`stats HTTP ${res.status}`);
  return await res.json();
}

async function openPreflightTab(cdp, ctx, width, height) {
  const enc = encodeURIComponent(ctx.token);
  const tab = await cdp.openTab(`${ctx.url}/#/preflight?token=${enc}`, width, height);
  await cdp.evalJs(tab.sessionId, `(() => {
    const hasHeading = () => Array.from(document.querySelectorAll("h1")).some(h => h.textContent?.includes("Antes de gravar"));
    if (!hasHeading()) document.querySelector('button[title="Nova gravação"]')?.click();
  })()`);
  for (let i = 0; i < 30; i++) {
    const ok = await cdp.evalJs(tab.sessionId, `Array.from(document.querySelectorAll("button")).some(b => b.textContent?.includes("Iniciar gravação"))`);
    if (ok) return tab;
    await sleep(100);
  }
  throw new Error("PreflightPage não carregou");
}

async function assertStickyAndNoOverflow(cdp, sessionId, width, height) {
  await cdp.send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: false }, sessionId);
  await sleep(150);
  const check = await cdp.evalJs(sessionId, `(() => {
    const cta = Array.from(document.querySelectorAll("button")).find(b => b.textContent?.includes("Iniciar gravação"));
    if (!cta) return { ok: false, reason: "CTA ausente" };
    const r = cta.getBoundingClientRect();
    const primaries = Array.from(document.querySelectorAll("main button"))
      .filter(b => b.getAttribute("role") !== "switch" && b.className.includes("bg-[var(--accent)]")).length;
    const liveSwitch = document.querySelector('button[role="switch"][aria-label="Legenda ao vivo"]');
    return {
      ok: r.top >= 0 && r.bottom <= window.innerHeight + 1 && Math.round(r.height) === 40 && primaries === 1,
      height: Math.round(r.height),
      visible: r.top >= 0 && r.bottom <= window.innerHeight + 1,
      primaries,
      liveChecked: liveSwitch?.getAttribute("aria-checked"),
      overflow: document.documentElement.scrollWidth > window.innerWidth,
    };
  })()`);
  if (!check.ok || check.overflow || check.liveChecked !== "false") {
    throw new Error(`Layout/CTA falhou em ${width}x${height}: ${JSON.stringify(check)}`);
  }
  return check;
}

async function measureHiddenRequests(cdp, sessionId, ctx) {
  await cdp.evalJs(sessionId, `(() => {
    Object.defineProperty(document, "hidden", { value: true, configurable: true });
    document.dispatchEvent(new Event("visibilitychange"));
  })()`);
  const before = await fetchStats(ctx);
  await sleep(5800);
  const after = await fetchStats(ctx);
  await cdp.evalJs(sessionId, `(() => {
    Object.defineProperty(document, "hidden", { value: false, configurable: true });
    document.dispatchEvent(new Event("visibilitychange"));
  })()`);
  return after.devices_requests - before.devices_requests;
}

function attachDeviceMocks(cdp, sessionId) {
  const counters = { devicesPolls: 0, previewCalls: 0, mockRecording: false };
  const monitorsPayload = JSON.stringify({
    mics: [{ id: "mic-1", name: "Mic Teste", channels: 1, sample_rate: 16000, is_default: true }],
    outputs: [],
    apps: [],
    monitors: [
      { key: "mon-1", label: "Monitor 1", width: 1920, height: 1080, primary: true },
      { key: "mon-2", label: "Monitor 2", width: 2560, height: 1440, primary: false },
    ],
  });
  const off = cdp.onEvent(async (m) => {
    if (m.sessionId !== sessionId || m.method !== "Fetch.requestPaused") return;
    const { requestId, request } = m.params;
    const url = request.url || "";
    if (url.includes("/api/devices/monitor-preview")) {
      counters.previewCalls += 1;
      await cdp.send("Fetch.fulfillRequest", {
        requestId, responseCode: 200,
        responseHeaders: [{ name: "Content-Type", value: "image/jpeg" }],
        body: TINY_JPEG_B64,
      }, sessionId);
    } else if (url.includes("/api/devices")) {
      counters.devicesPolls += 1;
      await cdp.send("Fetch.fulfillRequest", {
        requestId, responseCode: 200,
        responseHeaders: [{ name: "Content-Type", value: "application/json" }],
        body: Buffer.from(monitorsPayload, "utf-8").toString("base64"),
      }, sessionId);
    } else {
      await cdp.send("Fetch.continueRequest", { requestId }, sessionId);
    }
  });
  return { counters, off };
}

async function measureMonitorStabilityAndPreview(cdp, sessionId) {
  await cdp.send("Fetch.enable", { patterns: [{ urlPattern: "*://127.0.0.1:*/api/devices*" }] }, sessionId);
  const { counters, off } = attachDeviceMocks(cdp, sessionId);
  try {
    await sleep(2800);
    await cdp.evalJs(sessionId, `document.querySelector('button[role="switch"][aria-label="Gravar a tela"]')?.click()`);
    await sleep(300);
    await cdp.evalJs(sessionId, `document.querySelector('[data-monitor-key="mon-2"]')?.click()`);
    let switches = 0;
    for (let i = 0; i < 21; i++) {
      await sleep(500);
      const selected = await cdp.evalJs(sessionId, `document.querySelector('[data-monitor-key="mon-2"]')?.getAttribute("aria-pressed")`);
      if (selected !== "true") switches += 1;
    }
    const pollsIn10s = counters.devicesPolls;
    await cdp.evalJs(sessionId, `(() => {
      Object.defineProperty(document, "hidden", { value: true, configurable: true });
      document.dispatchEvent(new Event("visibilitychange"));
    })()`);
    const prevBeforeHide = counters.previewCalls;
    await sleep(4500);
    const hiddenPreviewRequests = counters.previewCalls - prevBeforeHide;
    return { monitor_switches_10s: switches, polls_observed_10s: pollsIn10s, hidden_preview_requests: hiddenPreviewRequests };
  } finally {
    off();
    await cdp.send("Fetch.disable", {}, sessionId).catch(() => {});
  }
}

async function measureRecordingDevicesRequests(cdp, ctx) {
  const enc = encodeURIComponent(ctx.token);
  const tabB = await openPreflightTab(cdp, ctx, 1100, 680);
  const tabSender = await cdp.openTab(`${ctx.url}/#token=${enc}`, 800, 600);
  try {
    await cdp.evalJs(tabSender.sessionId, `new BroadcastChannel("listener-events").postMessage({
      name: "recording.state",
      data: { state: "recording", active: true, meeting_id: 1, title: "Teste", elapsed_s: 1, levels: { L: 0.1, R: 0.1 }, health: { L: "ok", R: "ok" } }
    })`);
    await sleep(400);
    await cdp.closeTab(tabSender.targetId);
    const activeViewVisible = await cdp.evalJs(tabB.sessionId, `document.body.innerText.includes("Gravação em andamento")`);
    if (!activeViewVisible) throw new Error("ActiveRecordingView não abriu durante o fluxo de gravação");
    const before = await fetchStats(ctx);
    await sleep(5800);
    const after = await fetchStats(ctx);
    return after.devices_requests - before.devices_requests;
  } finally {
    await cdp.closeTab(tabB.targetId);
  }
}

// Fluxo F6.3 1I: valida critérios 15, 16, D-129, 1I.2 e U-210 em 1100x680 e 640x480
export default async function flow(cdp, ctx) {
  const tab = await openPreflightTab(cdp, ctx, 1100, 680);
  try {
    const desktop = await assertStickyAndNoOverflow(cdp, tab.sessionId, 1100, 680);
    const compact = await assertStickyAndNoOverflow(cdp, tab.sessionId, 640, 480);
    await cdp.send("Emulation.setDeviceMetricsOverride", { width: 1100, height: 680, deviceScaleFactor: 1, mobile: false }, tab.sessionId);
    const hiddenDevicesReqs = await measureHiddenRequests(cdp, tab.sessionId, ctx);
    const monitorMetrics = await measureMonitorStabilityAndPreview(cdp, tab.sessionId);
    const recordingDevicesReqs = await measureRecordingDevicesRequests(cdp, ctx);

    if (hiddenDevicesReqs !== 0) throw new Error(`devices_requests oculto esperado 0, obtido ${hiddenDevicesReqs}`);
    if (recordingDevicesReqs !== 0) throw new Error(`devices_requests gravando esperado 0, obtido ${recordingDevicesReqs}`);
    if (monitorMetrics.monitor_switches_10s !== 0) throw new Error(`trocas de monitor em 10 s: ${monitorMetrics.monitor_switches_10s}`);
    if (monitorMetrics.hidden_preview_requests !== 0) throw new Error(`previews oculto: ${monitorMetrics.hidden_preview_requests}`);

    return {
      cta_height_px: desktop.height,
      cta_visible_1100x680: desktop.visible,
      cta_visible_640x480: compact.visible,
      live_default_off: desktop.liveChecked === "false",
      hidden_devices_requests: hiddenDevicesReqs,
      recording_devices_requests: recordingDevicesReqs,
      ...monitorMetrics,
    };
  } finally {
    await cdp.closeTab(tab.targetId);
  }
}
