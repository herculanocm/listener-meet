// Fluxo F6.8 (Critério 3): aba Tela, sincronia <video> com PlayerDock (play/pause/velocidade/seek/troca de pedaço/buraco), tela cheia e remoção ao apagar tela.
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// MP4 fragmentado H.264 mínimo (64x64, 20 s, 1 fps, keyint=5, frag_keyframe+empty_moov+default_base_moof)
const MOCK_MP4_B64 = [
  "AAAAHGZ0eXBpc281AAACAGlzbzVpc282bXA0MQAAAuxtb292AAAAbG12aGQAAAAAAAAAAAAAAAAAAAPoAAAAAAABAAABAAAAAAAAAAAAAAAAAQAAAAAAAAAA",
  "AAAAAAAAAAEAAAAAAAAAAAAAAAAAAEAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAACAAAB73RyYWsAAABcdGtoZAAAAAMAAAAAAAAAAAAAAAEAAAAA",
  "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAQAAAAAAAAAAAAAAAAAAAAEAAAAAAAAAAAAAAAAAAEAAAAAAQAAAAEAAAAAAAYttZGlhAAAAIG1kaGQAAAAAAAAAAAAA",
  "AAAAAD6AAAAAAFXEAAAAAAAtaGRscgAAAAAAAAAAdmlkZQAAAAAAAAAAAAAAAFZpZGVvSGFuZGxlcgAAAAE2bWluZgAAABR2bWhkAAAAAQAAAAAAAAAAAAAA",
  "JGRpbmYAAAAcZHJlZgAAAAAAAAABAAAADHVybCAAAAABAAAA9nN0YmwAAACqc3RzZAAAAAAAAAABAAAAmmF2YzEAAAAAAAAAAQAAAAAAAAAAAAAAAAAAAAAA",
  "QABAAEgAAABIAAAAAAAAAAEAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAY//8AAAAxYXZjQwFCwAr/4QAZZ0LACtoQmmoCAgKAAAADAIAAAAMB",
  "R4kTUAEABWjOAlyAAAAAE2NvbHJuY2x4AAEAAQABAAAAABBzdHRzAAAAAAAAAAAAAAAQc3RzYwAAAAAAAAAAAAAAFHN0c3oAAAAAAAAAAAAAAAAAAAAQc3Rj",
  "bwAAAAAAAAAAAAAAKG12ZXgAAAAgdHJleAAAAAAAAAABAAAAAQAAAAAAAAAAAAAAAAAAAGF1ZHRhAAAAWW1ldGEAAAAAAAAAIWhkbHIAAAAAAAAAAG1kaXJh",
  "cHBsAAAAAAAAAAAAAAAALGlsc3QAAAAkqXRvbwAAABxkYXRhAAAAAQAAAABMYXZmNjMuMS4xMDIAAAB8bW9vZgAAABBtZmhkAAAAAAAAAAEAAABkdHJhZgAA",
  "ABx0ZmhkAAIAOAAAAAEAAD6AAAACaQEBAAAAAAAUdGZkdAEAAAAAAAAAAAAAAAAAACx0cnVuAAACBQAAAAUAAACEAgAAAAAAAmkAAAAkAAAACgAAAAoAAAAK",
  "AAACs21kYXQAAAJFBgX//0HcRem95tlIt5Ys2CDZI+7veDI2NCAtIGNvcmUgMTY1IC0gSC4yNjQvTVBFRy00IEFWQyBjb2RlYyAtIENvcHlsZWZ0IDIwMDMt",
  "MjAyNSAtIGh0dHA6Ly93d3cudmlkZW9sYW4ub3JnL3gyNjQuaHRtbCAtIG9wdGlvbnM6IGNhYmFjPTAgcmVmPTEgZGVibG9jaz0wOi0zOi0zIGFuYWx5c2U9",
  "MDowIG1lPWRpYSBzdWJtZT0wIHBzeT0xIHBzeV9yZD0yLjAwOjAuNzAgbWl4ZWRfcmVmPTAgbWVfcmFuZ2U9MTYgY2hyb21hX21lPTEgdHJlbGxpcz0wIDh4",
  "OGRjdD0wIGNxbT0wIGRlYWR6b25lPTIxLDExIGZhc3RfcHNraXA9MSBjaHJvbWFfcXBfb2Zmc2V0PTAgdGhyZWFkcz0xIGxvb2thaGVhZF90aHJlYWRzPTEg",
  "c2xpY2VkX3RocmVhZHM9MCBucj0wIGRlY2ltYXRlPTEgaW50ZXJsYWNlZD0wIGJsdXJheV9jb21wYXQ9MCBjb25zdHJhaW5lZF9pbnRyYT0wIGJmcmFtZXM9",
  "MCB3ZWlnaHRwPTAga2V5aW50PTUga2V5aW50X21pbj0xIHNjZW5lY3V0PTAgaW50cmFfcmVmcmVzaD0wIHJjPWNyZiBtYnRyZWU9MCBjcmY9MzUuMCBxY29t",
  "cD0wLjYwIHFwbWluPTAgcXBtYXg9NjkgcXBzdGVwPTQgaXBfcmF0aW89MS40MCBhcT0wAIAAAAAcZYiEOhGKAAILscAAQEI7JycnXXXXXXXXXXXXgAAAACBB",
  "miAZr1Hxx+o+OP1Hxx+o+OOfz+fz+fz+fz+fz+fz+AAAAAZBmkAaoIwAAAAGQZpgGqCMAAAABkGagBqgjAAAAHxtb29mAAAAEG1maGQAAAAAAAAAAgAAAGR0",
  "cmFmAAAAHHRmaGQAAgA4AAAAAQAAPoAAAAAkAQEAAAAAABR0ZmR0AQAAAAAAAAAAATiAAAAALHRydW4AAAIFAAAABQAAAIQCAAAAAAAAJAAAAAoAAAAKAAAA",
  "CgAAAAoAAABUbWRhdAAAACBliIIBihGKAAKxMcAARzo4AAgDycnJ1111111111114AAAAAZBmiAZoIwAAAAGQZpAGqCMAAAABkGaYBqgjAAAAAZBmoAaoIwA",
  "AAB8bW9vZgAAABBtZmhkAAAAAAAAAAMAAABkdHJhZgAAABx0ZmhkAAIAOAAAAAEAAD6AAAAAJAEBAAAAAAAUdGZkdAEAAAAAAAAAAAJxAAAAACx0cnVuAAAC",
  "BQAAAAUAAACEAgAAAAAAACQAAAAKAAAACgAAAAoAAAAKAAAAVG1kYXQAAAAgZYiEBqhGKAALk8cAASWo4AAgJycnJ1111111111114AAAAAGQZogGaCMAAAA",
  "BkGaQBqgjAAAAAZBmmAaoIwAAAAGQZqAGqCMAAAAfG1vb2YAAAAQbWZoZAAAAAAAAAAEAAAAZHRyYWYAAAAcdGZoZAACADgAAAABAAA+gAAAACQBAQAAAAAA",
  "FHRmZHQBAAAAAAAAAAADqYAAAAAsdHJ1bgAAAgUAAAAFAAAAhAIAAAAAAAAkAAAACgAAAAoAAAAKAAAACgAAAFRtZGF0AAAAIGWIggG6EYoAAvbxwABKMjgA",
  "CAvJycnXXXXXXXXXXXXgAAAABkGaIBmgjAAAAAZBmkAaoIwAAAAGQZpgGqCMAAAABkGagBqgjAAAAHxtZnJhAAAAZHRmcmEBAAAAAAAAAQAAAAAAAAAEAAAA",
  "AAAAAAAAAAAAAAADCAEBAQAAAAAAATiAAAAAAAAABjcBAQEAAAAAAAJxAAAAAAAAAAcHAQEBAAAAAAADqYAAAAAAAAAH1wEBAQAAABBtZnJvAAAAAAAAAHw=",
].join("");

const MOCK_MP4 = Buffer.from(MOCK_MP4_B64, "base64");
const MOCK_CHUNKS = [
  { idx: 0, t_start_ms: 0, t_end_ms: 15000, frames: 15, width: 1280, height: 720, codec: "libx264", bytes: MOCK_MP4.length },
  { idx: 1, t_start_ms: 25000, t_end_ms: 45000, frames: 20, width: 1280, height: 720, codec: "libx264", bytes: MOCK_MP4.length },
];

async function waitFor(fn, timeoutMs, label) {
  const deadline = Date.now() + timeoutMs;
  let last;
  while (Date.now() < deadline) {
    last = await fn();
    if (last) return last;
    await sleep(40);
  }
  throw new Error(`Timeout aguardando ${label} (último valor: ${JSON.stringify(last)})`);
}

function buildRangeResponse(reqHeaders) {
  const total = MOCK_MP4.length;
  const raw = reqHeaders?.Range || reqHeaders?.range || "";
  const m = /^bytes=(\d+)-(\d*)$/.exec(String(raw).trim());
  if (!m) {
    return {
      responseCode: 200, body: MOCK_MP4.toString("base64"),
      responseHeaders: [
        { name: "Content-Type", value: "video/mp4" }, { name: "Accept-Ranges", value: "bytes" },
        { name: "Content-Length", value: String(total) }, { name: "Cache-Control", value: "no-store" },
      ],
    };
  }
  const start = Math.min(Number(m[1]), total - 1);
  const end = m[2] ? Math.min(Number(m[2]), total - 1) : total - 1;
  const slice = MOCK_MP4.subarray(start, end + 1);
  return {
    responseCode: 206, body: slice.toString("base64"),
    responseHeaders: [
      { name: "Content-Type", value: "video/mp4" }, { name: "Accept-Ranges", value: "bytes" },
      { name: "Content-Range", value: `bytes ${start}-${end}/${total}` },
      { name: "Content-Length", value: String(slice.length) }, { name: "Cache-Control", value: "no-store" },
    ],
  };
}

function fulfillJson(cdp, sessionId, requestId, obj) {
  return cdp.send("Fetch.fulfillRequest", {
    requestId, responseCode: 200, responseHeaders: [{ name: "Content-Type", value: "application/json" }],
    body: Buffer.from(JSON.stringify(obj), "utf-8").toString("base64"),
  }, sessionId).catch(() => {});
}

function handlePausedRequest(cdp, sessionId, state, baseDetail, params) {
  const { requestId, request } = params;
  const url = request?.url || "";
  if (request?.method !== "GET") {
    void cdp.send("Fetch.continueRequest", { requestId }, sessionId).catch(() => {});
    return;
  }
  if (/\/api\/meetings\/1(\?|$)/.test(url)) {
    void fulfillJson(cdp, sessionId, requestId, { ...baseDetail, has_screen: state.hasScreen });
    return;
  }
  if (/\/api\/meetings\/1\/screen\/chunks(\?|$)/.test(url)) {
    state.chunksListReqs += 1;
    void fulfillJson(cdp, sessionId, requestId, { meeting_id: 1, chunks: state.hasScreen ? MOCK_CHUNKS : [] });
    return;
  }
  const chunkMatch = /\/api\/meetings\/1\/screen\/chunks\/(\d+)(\?|$)/.exec(url);
  if (chunkMatch) {
    state.chunkReqs.push(Number(chunkMatch[1]));
    void cdp.send("Fetch.fulfillRequest", { requestId, ...buildRangeResponse(request.headers) }, sessionId).catch(() => {});
    return;
  }
  void cdp.send("Fetch.continueRequest", { requestId }, sessionId).catch(() => {});
}

function attachScreenMocks(cdp, sessionId, baseDetail) {
  const state = { hasScreen: true, chunkReqs: [], chunksListReqs: 0 };
  const off = cdp.onEvent((m) => {
    if (m.sessionId === sessionId && m.method === "Fetch.requestPaused") {
      handlePausedRequest(cdp, sessionId, state, baseDetail, m.params);
    }
  });
  return { state, off };
}

async function seekAudioTo(cdp, sessionId, sec) {
  await cdp.evalJs(sessionId, `(() => {
    const a = document.querySelector("audio");
    if (!a) throw new Error("<audio> ausente");
    a.currentTime = ${Number(sec)};
    a.dispatchEvent(new Event("timeupdate"));
  })()`);
}

async function clickWithGesture(cdp, sessionId, expr) {
  await cdp.send("Runtime.evaluate", { expression: expr, userGesture: true, returnByValue: true }, sessionId);
}

async function verifyInitialPlayRatePause(cdp, sessionId) {
  await waitFor(() => cdp.evalJs(sessionId, `Boolean(document.querySelector('[data-testid="meeting-tab-screen"]'))`), 6000, "aba Tela");
  await clickWithGesture(cdp, sessionId, `document.querySelector('[data-testid="meeting-tab-screen"]')?.click()`);
  const initState = await waitFor(
    () => cdp.evalJs(sessionId, `(() => {
      const v = document.querySelector('[data-testid="screen-video"]');
      if (!v || !v.src.includes("/screen/chunks/0") || v.readyState < 1) return null;
      return { muted: v.muted, src: v.src, readyState: v.readyState, text: document.body.innerText };
    })()`),
    6000, "vídeo do pedaço 0 carregado",
  );
  if (!initState.muted || !initState.text.includes("1280 × 720") || !initState.text.includes("Trecho 1 de 2")) {
    throw new Error(`Estado inicial inválido na aba Tela: ${JSON.stringify({ muted: initState.muted })}`);
  }
  await waitFor(() => cdp.evalJs(sessionId, `(document.querySelector("audio")?.readyState ?? 0) >= 1`), 5000, "<audio> pronto");
  await clickWithGesture(cdp, sessionId, `document.querySelector('button[title="Tocar (Espaço)"]')?.click()`);
  await waitFor(
    () => cdp.evalJs(sessionId, `Boolean(document.querySelector('[data-testid="screen-video"]') && !document.querySelector('[data-testid="screen-video"]').paused && !document.querySelector("audio")?.paused)`),
    4000, "vídeo tocando em sincronia",
  );
  await clickWithGesture(cdp, sessionId, `Array.from(document.querySelectorAll("button")).find((b) => (b.textContent || "").trim() === "1,5×")?.click()`);
  await waitFor(() => cdp.evalJs(sessionId, `Math.abs((document.querySelector('[data-testid="screen-video"]')?.playbackRate || 0) - 1.5) < 0.01`), 3000, "playbackRate 1.5 no vídeo");
  await clickWithGesture(cdp, sessionId, `document.querySelector('button[title="Pausar (Espaço)"]')?.click()`);
  await waitFor(() => cdp.evalJs(sessionId, `Boolean(document.querySelector('[data-testid="screen-video"]')?.paused)`), 3000, "vídeo pausado com PlayerDock");
  return { muted: initState.muted, playback_rate: 1.5 };
}

async function verifyChunkSwitchAndGap(cdp, sessionId) {
  await seekAudioTo(cdp, sessionId, 30);
  const chunk1 = await waitFor(
    () => cdp.evalJs(sessionId, `(() => {
      const v = document.querySelector('[data-testid="screen-video"]');
      if (!v || !v.src.includes("/screen/chunks/1") || v.readyState < 1) return null;
      if (Math.abs(v.currentTime - 5) > 0.6) return null;
      return { currentTime: Number(v.currentTime.toFixed(2)), playbackRate: v.playbackRate, hasLabel: document.body.innerText.includes("Trecho 2 de 2") };
    })()`),
    6000, "troca para pedaço 1 em 30 s (currentTime ~ 5 s)",
  );
  if (!chunk1.hasLabel || Math.abs(chunk1.playbackRate - 1.5) > 0.01) {
    throw new Error(`Metadados/velocidade inválidos no pedaço 1: ${JSON.stringify(chunk1)}`);
  }
  await seekAudioTo(cdp, sessionId, 20);
  await waitFor(
    () => cdp.evalJs(sessionId, `(() => {
      const gap = document.querySelector('[data-testid="screen-gap-state"]');
      const v = document.querySelector('[data-testid="screen-video"]');
      return Boolean(gap && (gap.textContent || "").includes("Tela desligada neste trecho") && v?.paused);
    })()`),
    4000, "estado de buraco em 20 s",
  );
  await cdp.evalJs(sessionId, `Array.from(document.querySelectorAll('[data-testid="screen-gap-state"] button')).find((b) => (b.textContent || "").includes("Próximo trecho"))?.click()`);
  const afterJump = await waitFor(
    () => cdp.evalJs(sessionId, `(() => {
      if (document.querySelector('[data-testid="screen-gap-state"]')) return null;
      const a = document.querySelector("audio"), v = document.querySelector('[data-testid="screen-video"]');
      if (!a || !v || !v.src.includes("/screen/chunks/1") || a.currentTime < 24.5) return null;
      return { audioSec: Number(a.currentTime.toFixed(2)), videoSec: Number(v.currentTime.toFixed(2)) };
    })()`),
    5000, "pulo para Próximo trecho (25 s)",
  );
  await cdp.evalJs(sessionId, `document.querySelector("audio")?.pause()`);
  return { chunk1, after_gap_jump: afterJump };
}

async function verifyResyncRenewal(cdp, sessionId, state) {
  const chunksBefore = state.chunksListReqs;
  await cdp.evalJs(sessionId, `(() => {
    const v = document.querySelector('[data-testid="screen-video"]');
    window.__F68_RESYNC__ = { loads: 0 };
    const orig = v.load.bind(v);
    v.load = () => { window.__F68_RESYNC__.loads += 1; orig(); };
  })()`);
  await cdp.evalJs(sessionId, `new Promise((r) => { const bc = new BroadcastChannel("listener-events"); bc.postMessage({ name: "resync", data: {} }); setTimeout(() => { bc.close(); r(true); }, 30); })`);
  await waitFor(
    async () => {
      const ok = await cdp.evalJs(sessionId, `(() => {
        const v = document.querySelector('[data-testid="screen-video"]');
        return Boolean((window.__F68_RESYNC__?.loads || 0) >= 1 && v?.src.includes("/screen/chunks/1") && v.readyState >= 1 && Math.abs(v.playbackRate - 1.5) < 0.01);
      })()`);
      return ok && state.chunksListReqs > chunksBefore;
    },
    4000, "renovação do pedaço 1 e da lista após resync",
  );
  return true;
}

async function verifyFullscreenAndDelete(cdp, sessionId, state) {
  await cdp.evalJs(sessionId, `(() => {
    const spy = { entered: 0, exited: 0, targetHasVideo: false };
    window.__F68_FS__ = spy;
    let fsEl = null;
    Object.defineProperty(document, "fullscreenElement", { get: () => fsEl, configurable: true });
    document.exitFullscreen = async () => { spy.exited += 1; fsEl = null; document.dispatchEvent(new Event("fullscreenchange")); };
    Element.prototype.requestFullscreen = async function () {
      spy.entered += 1; spy.targetHasVideo = Boolean(this.querySelector('[data-testid="screen-video"]'));
      fsEl = this; document.dispatchEvent(new Event("fullscreenchange"));
    };
  })()`);
  await cdp.evalJs(sessionId, `document.querySelector('[data-testid="screen-fullscreen-btn"]')?.click()`);
  await waitFor(() => cdp.evalJs(sessionId, `(document.querySelector('[data-testid="screen-fullscreen-btn"]')?.textContent || "").includes("Sair da tela cheia")`), 3000, "rótulo Sair da tela cheia");
  await cdp.evalJs(sessionId, `document.querySelector('[data-testid="screen-fullscreen-btn"]')?.click()`);
  await waitFor(() => cdp.evalJs(sessionId, `(document.querySelector('[data-testid="screen-fullscreen-btn"]')?.textContent || "").trim() === "Tela cheia"`), 3000, "volta para rótulo Tela cheia");
  const fs = await cdp.evalJs(sessionId, `window.__F68_FS__`);
  if (fs.entered !== 1 || fs.exited !== 1 || !fs.targetHasVideo) throw new Error(`Tela cheia falhou: ${JSON.stringify(fs)}`);

  const resyncOk = await verifyResyncRenewal(cdp, sessionId, state);

  state.hasScreen = false;
  await cdp.evalJs(sessionId, `new Promise((r) => { const bc = new BroadcastChannel("listener-events"); bc.postMessage({ name: "meetings.changed", data: { meeting_id: 1 } }); setTimeout(() => { bc.close(); r(true); }, 30); })`);
  await waitFor(
    () => cdp.evalJs(sessionId, `(() => {
      if (document.querySelector('[data-testid="meeting-tab-screen"]')) return false;
      if (document.querySelector('[data-testid="screen-video"]')) return false;
      const docBtn = Array.from(document.querySelectorAll("button")).find((b) => (b.textContent || "").trim() === "Resumo & Ata");
      return Boolean(docBtn && docBtn.className.includes("bg-[var(--bg-selected)]"));
    })()`),
    5000, "sumiço da aba Tela e retorno para Resumo & Ata",
  );
  return { fullscreen: fs, resync_reloaded_chunk: resyncOk, tab_hidden_after_delete: true };
}

export default async function run(cdp, ctx) {
  const baseRes = await fetch(`${ctx.url}/api/meetings/1`, { headers: { Authorization: `Bearer ${ctx.token}` } });
  if (!baseRes.ok) throw new Error(`GET /api/meetings/1 falhou (${baseRes.status})`);
  const baseDetail = await baseRes.json();
  const tab = await cdp.openTab(`${ctx.url}/#/meetings/1?token=${encodeURIComponent(ctx.token)}`, 1100, 760);
  await cdp.send("Fetch.enable", { patterns: [{ urlPattern: "*://127.0.0.1:*/api/meetings/1*" }] }, tab.sessionId);
  const { state, off } = attachScreenMocks(cdp, tab.sessionId, baseDetail);
  try {
    await cdp.send("Page.reload", {}, tab.sessionId);
    const initial = await verifyInitialPlayRatePause(cdp, tab.sessionId);
    const switching = await verifyChunkSwitchAndGap(cdp, tab.sessionId);
    const tail = await verifyFullscreenAndDelete(cdp, tab.sessionId, state);
    return { ok: true, initial, switching, ...tail, chunk_requests: state.chunkReqs };
  } finally {
    off();
    await cdp.send("Fetch.disable", {}, tab.sessionId).catch(() => {});
    await cdp.closeTab(tab.targetId).catch(() => {});
  }
}
