// Fluxo F6.9 (Critério 4): faixa de capítulos visuais na aba Tela (U-226) e toggle "Incluir telas" na ata (U-227).
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const TINY_JPEG_B64 =
  "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAMCAgICAgMCAgIDAwMDBAYEBAQEBAgGBgUGCQgKCgkICQkKDA8MCgsOCwkJDRENDg8QEBEQCgwSExIQEw8QEBD/" +
  "2wBDAQMDAwQDBAgEBAgQCwkLEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBD/wAARCAABAAEDASIAAhEBAxEB/" +
  "8QAFQABAQAAAAAAAAAAAAAAAAAAAAb/xAAUEAEAAAAAAAAAAAAAAAAAAAAA/8QAFQEBAQAAAAAAAAAAAAAAAAAAAAX/xAAUEQEAAAAAAAAAAAAAAAAAAAAA/" +
  "9oADAMBAAIRAxEAPwCdAB//2Q==";

const MOCK_CHUNKS = [
  { idx: 0, t_start_ms: 0, t_end_ms: 45000, frames: 45, width: 1280, height: 720, codec: "libx264", bytes: 4096 },
];
const MOCK_CHAPTERS = [
  { id: 1, idx: 0, t_ms: 0, chunk_idx: 0, width: 320, height: 180, diff_score: 1.0 },
  { id: 2, idx: 1, t_ms: 10000, chunk_idx: 0, width: 320, height: 180, diff_score: 0.42 },
  { id: 3, idx: 2, t_ms: 28000, chunk_idx: 0, width: 320, height: 180, diff_score: 0.68 },
];

async function waitFor(fn, timeoutMs, label) {
  const deadline = Date.now() + timeoutMs;
  let last;
  while (Date.now() < deadline) {
    last = await fn();
    if (last) return last;
    await sleep(40);
  }
  throw new Error(`Timeout aguardando ${label} (último: ${JSON.stringify(last)})`);
}

function fulfillJson(cdp, sessionId, requestId, obj) {
  return cdp.send("Fetch.fulfillRequest", {
    requestId, responseCode: 200,
    responseHeaders: [{ name: "Content-Type", value: "application/json" }],
    body: Buffer.from(JSON.stringify(obj), "utf-8").toString("base64"),
  }, sessionId).catch(() => {});
}

function fulfillRaw(cdp, sessionId, requestId, contentType, bodyB64) {
  return cdp.send("Fetch.fulfillRequest", {
    requestId, responseCode: 200,
    responseHeaders: [{ name: "Content-Type", value: contentType }, { name: "Cache-Control", value: "no-store" }],
    body: bodyB64,
  }, sessionId).catch(() => {});
}

function handleScreenRoute(cdp, sessionId, mid, reqUrl, requestId) {
  if (reqUrl.includes(`/api/meetings/${mid}/screen/chunks`)) {
    if (/\/chunks\/\d+/.test(reqUrl)) return fulfillRaw(cdp, sessionId, requestId, "video/mp4", "");
    return fulfillJson(cdp, sessionId, requestId, { meeting_id: mid, chunks: MOCK_CHUNKS });
  }
  if (reqUrl.includes(`/api/meetings/${mid}/screen/chapters`)) {
    if (/\/chapters\/\d+\/thumb/.test(reqUrl)) return fulfillRaw(cdp, sessionId, requestId, "image/jpeg", TINY_JPEG_B64);
    return fulfillJson(cdp, sessionId, requestId, { meeting_id: mid, chapters: MOCK_CHAPTERS });
  }
  return null;
}

function handlePaused(cdp, sessionId, mid, state, baseDetail, params) {
  const { requestId, request } = params;
  const reqUrl = request?.url || "";
  const method = request?.method || "GET";
  if (method === "GET" && new RegExp(`/api/meetings/${mid}(\\?|$)`).test(reqUrl)) {
    return void fulfillJson(cdp, sessionId, requestId, {
      ...baseDetail, has_screen: true, strong_image_capable: state.imageCapable,
      minutes_visual_default: true, minutes_max_images: 6, summaries: {},
    });
  }
  if (method === "GET" && reqUrl.includes("/generate-preview?")) {
    return void fulfillJson(cdp, sessionId, requestId, {
      provider: "fake", models: { minutes: "visual" }, capable: true, version: "a".repeat(64), costs: [0, 1, 2, 3],
      frames: MOCK_CHAPTERS.map((ch) => ({ ...ch, jpeg: TINY_JPEG_B64 })),
    });
  }
  if (method === "GET" && handleScreenRoute(cdp, sessionId, mid, reqUrl, requestId)) return;
  if (method === "POST" && reqUrl.includes(`/api/meetings/${mid}/generate`)) {
    state.genBodies.push(JSON.parse(request?.postData || "{}"));
    if (state.failNext) {
      state.failNext = false;
      return void cdp.send("Fetch.failRequest", { requestId, errorReason: "Failed" }, sessionId);
    }
    return void fulfillJson(cdp, sessionId, requestId, { request_id: 1, job_id: 1, waiting: false, outcome: "na fila", refused: "" });
  }
  void cdp.send("Fetch.continueRequest", { requestId }, sessionId).catch(() => {});
}

async function confirmFrames(cdp, sessionId) {
  const send = 'document.querySelector("[data-testid=preview-send]")';
  await waitFor(() => cdp.evalJs(sessionId, `${send}?.disabled === false`), 5000, "prévia pronta");
  await cdp.evalJs(sessionId, `${send}.click()`);
}

async function verifyVisualToggle(cdp, sessionId, state) {
  await waitFor(() => cdp.evalJs(sessionId, `Boolean(document.querySelector('[data-testid="minutes-include-screen"]'))`), 10000, "toggle visual");
  const initial = await cdp.evalJs(sessionId, `(() => { const el = document.querySelector('[data-testid="minutes-include-screen"]'); return { checked: el.checked, disabled: el.disabled }; })()`);
  if (!initial.checked || initial.disabled) throw new Error(`Toggle visual inicial inválido: ${JSON.stringify(initial)}`);

  await cdp.evalJs(sessionId, `document.querySelector('[data-testid="minutes-include-screen"]').click()`);
  await cdp.evalJs(sessionId, `document.querySelector('[data-testid="minutes-generate-btn"]').click()`);
  await waitFor(() => state.genBodies.length >= 1, 5000, "POST /generate false");
  if (state.genBodies[0].include_screen !== false) throw new Error(`Esperava include_screen=false: ${JSON.stringify(state.genBodies[0])}`);
  await cdp.evalJs(sessionId, `document.querySelector('[data-testid="summary-generate-btn"]').click()`);
  await waitFor(() => state.genBodies.length >= 2, 5000, "POST resumo sem telas");
  if (state.genBodies[1].species !== "summary" || state.genBodies[1].include_screen !== false) throw new Error("Resumo perdeu veto de tela");

  await cdp.evalJs(sessionId, `document.querySelector('[data-testid="minutes-include-screen"]').click()`);
  await cdp.evalJs(sessionId, `document.querySelector('[data-testid="minutes-generate-btn"]').click()`);
  await confirmFrames(cdp, sessionId);
  await waitFor(() => state.genBodies.length >= 3, 5000, "POST /generate true");
  if (state.genBodies[2].include_screen !== true) throw new Error(`Esperava include_screen=true: ${JSON.stringify(state.genBodies[2])}`);

  state.failNext = true;
  await cdp.evalJs(sessionId, `document.querySelector('[data-testid="summary-generate-btn"]').click()`);
  await confirmFrames(cdp, sessionId);
  const retry = '[data-testid="meeting-action-error"] button';
  await waitFor(() => cdp.evalJs(sessionId, `Boolean(document.querySelector('${retry}'))`), 5000, "retentativa disponível");
  await cdp.evalJs(sessionId, `document.querySelector('[data-testid="minutes-include-screen"]').click()`);
  await cdp.evalJs(sessionId, `document.querySelector('${retry}').click()`);
  await waitFor(() => state.genBodies.length >= 5, 5000, "retentativa do resumo");
  if (!state.genBodies[3].include_screen || state.genBodies[4].include_screen !== false || state.genBodies[4].screen_selection) throw new Error("Retentativa perdeu veto");
}

async function verifyChaptersStrip(cdp, sessionId) {
  await cdp.evalJs(sessionId, `document.querySelector('[data-testid="meeting-tab-screen"]').click()`);
  await waitFor(() => cdp.evalJs(sessionId, `Boolean(document.querySelector('nav[data-testid="screen-chapters-strip"][aria-label="Capítulos da tela"]')) && document.querySelectorAll('[data-testid^="screen-chapter-"]').length === 3`), 8000, "3 capítulos em nav");
  const imgsLoaded = await waitFor(
    () => cdp.evalJs(sessionId, `Array.from(document.querySelectorAll('[data-testid="screen-chapters-strip"] img')).every(i => i.complete && i.naturalWidth > 0)`),
    5000, "miniaturas carregadas",
  );
  await cdp.evalJs(sessionId, `document.querySelector('[data-testid="screen-chapter-2"]').click()`);
  const afterSeek = await waitFor(
    () => cdp.evalJs(sessionId, `(() => { const b = document.querySelector('[data-testid="screen-chapter-2"]'); return b?.getAttribute('aria-current') === 'true' ? { active: true } : null; })()`),
    5000, "capítulo 2 ativo",
  );
  return { imgsLoaded: Boolean(imgsLoaded), active: Boolean(afterSeek?.active) };
}

export default async function run(cdp, ctx) {
  const hdrs = { Authorization: `Bearer ${ctx.token}` };
  const listData = await (await fetch(`${ctx.url}/api/meetings`, { headers: hdrs })).json();
  const mid = Number((listData.meetings || [])[0]?.id || 1);
  const baseDetail = await (await fetch(`${ctx.url}/api/meetings/${mid}`, { headers: hdrs })).json();

  const { targetId } = await cdp.send("Target.createTarget", { url: "about:blank" });
  const { sessionId } = await cdp.send("Target.attachToTarget", { targetId, flatten: true });
  await cdp.send("Page.enable", {}, sessionId);
  await cdp.send("Runtime.enable", {}, sessionId);
  await cdp.send("Emulation.setDeviceMetricsOverride", { width: 1180, height: 760, deviceScaleFactor: 1, mobile: false }, sessionId);

  const state = { imageCapable: true, genBodies: [] };
  await cdp.send("Fetch.enable", { patterns: [{ urlPattern: `${ctx.url}/api/meetings/${mid}*`, requestStage: "Request" }] }, sessionId);
  const off = cdp.onEvent((m) => {
    if (m.sessionId === sessionId && m.method === "Fetch.requestPaused") {
      handlePaused(cdp, sessionId, mid, state, baseDetail, m.params);
    }
  });

  try {
    await cdp.send("Page.navigate", { url: `${ctx.url}/#/meeting/${mid}?token=${encodeURIComponent(ctx.token)}` }, sessionId);
    await verifyVisualToggle(cdp, sessionId, state);
    const strip = await verifyChaptersStrip(cdp, sessionId);

    state.imageCapable = false;
    await cdp.send("Page.reload", {}, sessionId);
    const disabledState = await waitFor(
      () => cdp.evalJs(sessionId, `(() => { const el = document.querySelector('[data-testid="minutes-include-screen"]'); if (!el || !el.disabled) return null; const desc = el.getAttribute('aria-describedby'); return { disabled: el.disabled, checked: el.checked, title: el.closest('label')?.title || '', descText: desc ? document.getElementById(desc)?.textContent || '' : '' }; })()`),
      8000, "toggle desabilitado sem IMAGE_IN",
    );
    if (disabledState.checked || !disabledState.title.includes("imagem") || !disabledState.descText.includes("imagem")) {
      throw new Error(`Estado desabilitado inválido: ${JSON.stringify(disabledState)}`);
    }
    return {
      ok: true,
      generate_calls: state.genBodies.map((b) => b.include_screen),
      chapters_rendered: 3,
      imgs_loaded: strip.imgsLoaded,
      chapter_seek_active: strip.active,
      disabled_without_image_in: true,
    };
  } finally {
    off();
    await cdp.send("Target.closeTarget", { targetId }).catch(() => {});
  }
}
