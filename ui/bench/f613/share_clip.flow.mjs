// Fluxo F6.13 (Critério 3): "Copiar print" na aba Tela e modal "Compartilhar trecho" na transcrição (U-228).
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const TINY_PNG_B64 =
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+X2dIAAAAASUVORK5CYII=";
const TINY_JPEG_B64 =
  "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAMCAgICAgMCAgIDAwMDBAYEBAQEBAgGBgUGCQgKCgkICQkKDA8MCgsOCwkJDRENDg8QEBEQCgwSExIQEw8QEBD/" +
  "2wBDAQMDAwQDBAgEBAgQCwkLEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBD/wAARCAABAAEDASIAAhEBAxEB/" +
  "8QAFQABAQAAAAAAAAAAAAAAAAAAAAb/xAAUEAEAAAAAAAAAAAAAAAAAAAAA/8QAFQEBAQAAAAAAAAAAAAAAAAAAAAX/xAAUEQEAAAAAAAAAAAAAAAAAAAAA/" +
  "9oADAMBAAIRAxEAPwCdAB//2Q==";

const MOCK_CHUNKS = [
  { idx: 0, t_start_ms: 0, t_end_ms: 45000, frames: 45, width: 1280, height: 720, codec: "libx264", bytes: 4096 },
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

function fulfill(cdp, sessionId, requestId, contentType, bodyB64, extraHeaders = []) {
  return cdp.send("Fetch.fulfillRequest", {
    requestId, responseCode: 200,
    responseHeaders: [
      { name: "Content-Type", value: contentType },
      { name: "Cache-Control", value: "no-store" },
      ...extraHeaders,
    ],
    body: bodyB64,
  }, sessionId).catch(() => {});
}

function fulfillJson(cdp, sessionId, requestId, obj) {
  return fulfill(cdp, sessionId, requestId, "application/json", Buffer.from(JSON.stringify(obj), "utf-8").toString("base64"));
}

function handleClipRoute(cdp, sessionId, mid, state, reqUrl, method, postData, requestId) {
  const u = new URL(reqUrl);
  if (method === "GET" && u.pathname === `/api/meetings/${mid}/screen/frame`) {
    const fmt = u.searchParams.get("format") || "png";
    const tMs = Number(u.searchParams.get("t_ms") || 0);
    state.frameCalls.push({ t_ms: tMs, format: fmt });
    return fulfill(cdp, sessionId, requestId, fmt === "jpeg" ? "image/jpeg" : "image/png", fmt === "jpeg" ? TINY_JPEG_B64 : TINY_PNG_B64);
  }
  if (method === "GET" && u.pathname === `/api/meetings/${mid}/clip/quote`) {
    const t0 = Number(u.searchParams.get("t0_ms") || 0);
    const t1 = Number(u.searchParams.get("t1_ms") || 5000);
    state.quoteCalls.push({ t0_ms: t0, t1_ms: t1 });
    return fulfillJson(cdp, sessionId, requestId, {
      text: `Reunião F6.13 [${Math.floor(t0 / 1000)}s-${Math.floor(t1 / 1000)}s]\n[00:00] Ana: Trecho citado de teste.`,
      html: "<p><i>Reunião F6.13</i><br>[00:00] <b>Ana</b>: Trecho citado de teste.</p>",
      segments_count: 1, has_screen_frame: state.hasScreen, frame_t_ms: state.hasScreen ? t0 : null,
    });
  }
  if (method === "POST" && u.pathname === `/api/meetings/${mid}/clip/export`) {
    const body = JSON.parse(postData || "{}");
    state.exportBodies.push(body);
    const fmt = body.format || "mp3";
    const mime = fmt === "mp4" ? "video/mp4" : "audio/mpeg";
    const send = () => fulfill(cdp, sessionId, requestId, mime, Buffer.from("CLIPDATA").toString("base64"), [
      { name: "Content-Disposition", value: `attachment; filename="recorte.${fmt}"` },
    ]);
    if (state.holdExport) { state.pendingExports.push(send); return Promise.resolve(); }
    return send();
  }
  return null;
}

function handlePaused(cdp, sessionId, mid, state, baseDetail, params) {
  const { requestId, request } = params;
  const reqUrl = request?.url || "";
  const method = request?.method || "GET";
  if (method === "GET" && new RegExp(`/api/meetings/${mid}(\\?|$)`).test(reqUrl)) {
    return void fulfillJson(cdp, sessionId, requestId, { ...baseDetail, has_screen: state.hasScreen });
  }
  if (method === "GET" && reqUrl.includes(`/api/meetings/${mid}/screen/chunks`)) {
    if (/\/chunks\/\d+/.test(reqUrl)) return void fulfill(cdp, sessionId, requestId, "video/mp4", "");
    return void fulfillJson(cdp, sessionId, requestId, { meeting_id: mid, chunks: state.hasScreen ? MOCK_CHUNKS : [] });
  }
  if (method === "GET" && reqUrl.includes(`/api/meetings/${mid}/screen/chapters`)) {
    return void fulfillJson(cdp, sessionId, requestId, { meeting_id: mid, chapters: [] });
  }
  if (handleClipRoute(cdp, sessionId, mid, state, reqUrl, method, request?.postData, requestId)) return;
  void cdp.send("Fetch.continueRequest", { requestId }, sessionId).catch(() => {});
}

async function setInputValue(cdp, sessionId, selector, value) {
  await cdp.evalJs(sessionId, `(() => {
    const inp = document.querySelector(${JSON.stringify(selector)});
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
    setter.call(inp, ${JSON.stringify(value)});
    inp.dispatchEvent(new Event('input', { bubbles: true }));
    inp.dispatchEvent(new Event('change', { bubbles: true }));
  })()`);
}

async function openShareModalFromTranscript(cdp, sessionId) {
  await waitFor(() => cdp.evalJs(sessionId, `Boolean(document.querySelector('[data-segment-id]'))`), 10000, "fala da transcrição");
  await cdp.evalJs(sessionId, `(() => {
    const row = document.querySelector('[data-segment-id]');
    const r = row.getBoundingClientRect();
    row.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true, clientX: r.left + 12, clientY: r.top + 12 }));
  })()`);
  await waitFor(() => cdp.evalJs(sessionId, `Boolean(document.querySelector('[data-testid="transcript-share-clip"]'))`), 4000, "menu compartilhar");
  await cdp.evalJs(sessionId, `document.querySelector('[data-testid="transcript-share-clip"]').click()`);
  await waitFor(() => cdp.evalJs(sessionId, `Boolean(document.querySelector('[data-testid="share-clip-modal"][role="dialog"]'))`), 5000, "modal ShareClipModal");
}

async function verifyHoverShareAndA11y(cdp, sessionId) {
  await waitFor(() => cdp.evalJs(sessionId, `Boolean(document.querySelector('[data-segment-id]'))`), 10000, "fala hover");
  await cdp.evalJs(sessionId, `(() => {
    const row = document.querySelector('[data-segment-id]');
    row.dispatchEvent(new MouseEvent('mouseover', { bubbles: true }));
  })()`);
  await waitFor(() => cdp.evalJs(sessionId, `(() => { const b = document.querySelector('[data-testid="transcript-hover-share"]'); return Boolean(b && getComputedStyle(b.parentElement).display !== 'none'); })()`), 4000, "botão hover Compartilhar");
  await cdp.evalJs(sessionId, `document.querySelector('[data-testid="transcript-hover-share"]').click()`);
  await waitFor(() => cdp.evalJs(sessionId, `Boolean(document.querySelector('[data-testid="share-clip-modal"][role="dialog"]'))`), 5000, "modal aberto via hover");

  await cdp.send("Input.dispatchKeyEvent", { type: "keyDown", key: "Tab", code: "Tab", windowsVirtualKeyCode: 9 }, sessionId);
  await cdp.send("Input.dispatchKeyEvent", { type: "keyDown", key: "Tab", code: "Tab", modifiers: 8, windowsVirtualKeyCode: 9 }, sessionId);
  const trapped = await cdp.evalJs(sessionId, `Boolean(document.querySelector('[data-testid="share-clip-modal"]')?.contains(document.activeElement))`);
  if (!trapped) throw new Error("Foco escapou do ShareClipModal ao pressionar Tab/Shift+Tab");

  await cdp.send("Input.dispatchKeyEvent", { type: "keyDown", key: "Escape", code: "Escape", windowsVirtualKeyCode: 27 }, sessionId);
  await waitFor(() => cdp.evalJs(sessionId, `!document.querySelector('[data-testid="share-clip-modal"]')`), 4000, "modal hover fechado");
}

async function verifyScreenQuickCopy(cdp, sessionId, state) {
  await waitFor(() => cdp.evalJs(sessionId, `Boolean(document.querySelector('[data-testid="meeting-tab-screen"]'))`), 10000, "aba Tela");
  await cdp.evalJs(sessionId, `document.querySelector('[data-testid="meeting-tab-screen"]').click()`);
  await waitFor(() => cdp.evalJs(sessionId, `(() => { const b = document.querySelector('[data-testid="screen-copy-frame"]'); return Boolean(b && !b.disabled); })()`), 8000, "botão Copiar print");
  await cdp.evalJs(sessionId, `document.querySelector('[data-testid="screen-copy-frame"]').click()`);
  await waitFor(() => state.frameCalls.some((c) => c.format === "png"), 5000, "GET /screen/frame PNG na aba Tela");
  await waitFor(() => cdp.evalJs(sessionId, `/Print (copiado|salvo)/.test(document.body.innerText)`), 5000, "toast de print");
}

async function verifyModalActionsAndAbort(cdp, sessionId, state) {
  await openShareModalFromTranscript(cdp, sessionId);
  await waitFor(() => cdp.evalJs(sessionId, `/Trecho citado de teste/.test(document.querySelector('[data-testid="share-clip-quote"]')?.textContent || "")`), 5000, "prévia citada");
  await waitFor(() => cdp.evalJs(sessionId, `(() => { const img = document.querySelector('[data-testid="share-clip-preview-img"]'); return Boolean(img && img.complete && img.naturalWidth > 0); })()`), 5000, "miniatura print");

  // Campo vazio permitido (B3): exibe validação inline e recupera ao digitar 18
  await setInputValue(cdp, sessionId, '[data-testid="share-clip-end"]', "");
  await waitFor(() => cdp.evalJs(sessionId, `document.querySelector('[data-testid="share-clip-end"]').value === "" && /tempos válidos/.test(document.querySelector('[data-testid="share-clip-modal"]').innerText)`), 3000, "validação campo vazio");

  const prevQuotes = state.quoteCalls.length;
  await setInputValue(cdp, sessionId, '[data-testid="share-clip-end"]', "18");
  await waitFor(() => state.quoteCalls.length > prevQuotes && state.quoteCalls.at(-1).t1_ms === 18000, 5000, "atualização quote 18s");
  await waitFor(() => cdp.evalJs(sessionId, `(() => { const b = document.querySelector('[data-testid="share-clip-copy-text"]'); return Boolean(b && !b.disabled) && /-18s\\]/.test(document.querySelector('[data-testid="share-clip-quote"]')?.textContent || ""); })()`), 5000, "quote 18s carregada");

  await cdp.evalJs(sessionId, `document.querySelector('[data-testid="share-clip-copy-text"]').click()`);
  await waitFor(() => cdp.evalJs(sessionId, `(() => { const b = document.querySelector('[data-testid="share-clip-copy-frame"]'); return Boolean(b && !b.disabled); })()`), 5000, "botão Copiar print habilitado");
  await cdp.evalJs(sessionId, `document.querySelector('[data-testid="share-clip-copy-frame"]').click()`);
  await waitFor(() => state.frameCalls.filter((c) => c.format === "png").length >= 2, 5000, "Copiar print do modal");
  await waitFor(() => cdp.evalJs(sessionId, `(() => { const b = document.querySelector('[data-testid="share-clip-export-mp4"]'); return Boolean(b && !b.disabled); })()`), 5000, "botão Exportar MP4 habilitado");

  await cdp.evalJs(sessionId, `document.querySelector('[data-testid="share-clip-export-mp4"]').click()`);
  await waitFor(() => state.exportBodies.some((b) => b.format === "mp4" && b.t1_ms === 18000), 5000, "POST /clip/export MP4");
  await waitFor(() => cdp.evalJs(sessionId, `(() => { const b = document.querySelector('[data-testid="share-clip-export-mp3"]'); return Boolean(b && !b.disabled); })()`), 5000, "botão Exportar MP3 habilitado");

  // Cancelamento em voo (B1): fechar com Esc durante POST MP3 lento não dispara toast tardio
  state.holdExport = true;
  await cdp.evalJs(sessionId, `document.querySelector('[data-testid="share-clip-export-mp3"]').click()`);
  await waitFor(() => state.pendingExports.length === 1, 5000, "POST MP3 retido");
  await cdp.send("Input.dispatchKeyEvent", { type: "keyDown", key: "Escape", code: "Escape", windowsVirtualKeyCode: 27 }, sessionId);
  await waitFor(() => cdp.evalJs(sessionId, `!document.querySelector('[data-testid="share-clip-modal"]')`), 4000, "modal fechado via Esc");
  state.holdExport = false;
  await state.pendingExports.pop()();
  await sleep(200);
  const lateToast = await cdp.evalJs(sessionId, `/Recorte MP3 exportado/.test(document.body.innerText)`);
  if (lateToast) throw new Error("Exportação abortada ao fechar o modal disparou toast tardio");
}

async function verifyNoScreenMode(cdp, sessionId, state) {
  state.hasScreen = false;
  await cdp.send("Page.reload", { ignoreCache: true }, sessionId);
  await openShareModalFromTranscript(cdp, sessionId);
  await waitFor(() => cdp.evalJs(sessionId, `/Trecho citado de teste/.test(document.querySelector('[data-testid="share-clip-quote"]')?.textContent || "")`), 6000, "quote sem tela");
  const checks = await cdp.evalJs(sessionId, `({
    hasScreenBox: Boolean(document.querySelector('[data-testid="share-clip-screen-box"]')),
    hasCopyFrame: Boolean(document.querySelector('[data-testid="share-clip-copy-frame"]')),
    hasCopyText: Boolean(document.querySelector('[data-testid="share-clip-copy-text"]')),
    hasExportMp3: Boolean(document.querySelector('[data-testid="share-clip-export-mp3"]')),
  })`);
  if (checks.hasScreenBox || checks.hasCopyFrame || !checks.hasCopyText || !checks.hasExportMp3) {
    throw new Error(`Estado sem tela inválido: ${JSON.stringify(checks)}`);
  }
}

export default async function runShareClipFlow(cdp, ctx) {
  const hdrs = { Authorization: `Bearer ${ctx.token}` };
  const list = await fetch(`${ctx.url}/api/meetings`, { headers: hdrs }).then((r) => r.json());
  const mid = Number((list.meetings || [])[0]?.id || 1);
  const baseDetail = await fetch(`${ctx.url}/api/meetings/${mid}`, { headers: hdrs }).then((r) => r.json());

  const { targetId } = await cdp.send("Target.createTarget", { url: "about:blank" });
  const { sessionId } = await cdp.send("Target.attachToTarget", { targetId, flatten: true });
  await cdp.send("Page.enable", {}, sessionId);
  await cdp.send("Runtime.enable", {}, sessionId);
  await cdp.send("Emulation.setDeviceMetricsOverride", { width: 1180, height: 760, deviceScaleFactor: 1, mobile: false }, sessionId);

  const state = { hasScreen: true, holdExport: false, pendingExports: [], frameCalls: [], quoteCalls: [], exportBodies: [] };
  await cdp.send("Fetch.enable", { patterns: [{ urlPattern: `${ctx.url}/api/meetings/${mid}*`, requestStage: "Request" }] }, sessionId);
  const offFetch = cdp.onEvent((m) => {
    if (m.sessionId === sessionId && m.method === "Fetch.requestPaused") {
      handlePaused(cdp, sessionId, mid, state, baseDetail, m.params);
    }
  });

  try {
    await cdp.send("Page.navigate", { url: `${ctx.url}/#/meeting/${mid}?token=${encodeURIComponent(ctx.token)}` }, sessionId);
    await verifyScreenQuickCopy(cdp, sessionId, state);
    await verifyHoverShareAndA11y(cdp, sessionId);
    await verifyModalActionsAndAbort(cdp, sessionId, state);
    await verifyNoScreenMode(cdp, sessionId, state);
    return {
      ok: true,
      screen_frame_png_calls: state.frameCalls.filter((c) => c.format === "png").length,
      quote_calls: state.quoteCalls.length,
      export_formats: state.exportBodies.map((b) => b.format),
      hover_a11y_and_abort_verified: true,
      no_screen_hides_print: true,
    };
  } finally {
    offFetch();
    await cdp.send("Fetch.disable", {}, sessionId).catch(() => {});
    await cdp.send("Target.closeTarget", { targetId }).catch(() => {});
  }
}
