import fs from "node:fs";
import http from "node:http";
import path from "node:path";
import { serveStaticDir } from "../../scripts/probe_cdp.mjs";

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const MIME = { ".html": "text/html", ".js": "application/javascript", ".css": "text/css", ".svg": "image/svg+xml" };
const MOCK_REPLIES = {
  "/api/status": JSON.stringify({
    ok: true, first_run: false, recording: { state: "idle", active: false },
    queue: { paused_manual: true, active_count: 0, index_active_count: 0, jobs: [] },
    theme: "light", playback_rate: 1, meeting_split: 0.58, sidebar_collapsed: false, pending_call: null, hotkey_errors: {},
  }),
  "/api/people": '{"people":[]}',
  "/api/actions": '{"actions":[],"total":0,"overdue_count":0}',
  "/api/queue": '{"paused_manual":true,"active_count":0,"index_active_count":0,"jobs":[]}',
  "/api/settings": JSON.stringify({
    settings: [], languages: [], providers: [], hf_token: "", prompts: [], presets: [], me: {},
    storage: { total_bytes: 0, main_bytes: 0, audio_bytes: 0, screen_bytes: 0, projected_monthly_bytes: 0, disk_free_bytes: 0, disk_total_bytes: 0, files: [], schema_version: 12 },
  }),
};

function handleHangingRequest(distDir, heldResponses, req, res) {
  const reqPath = (req.url || "/").split("?")[0];
  if (reqPath === "/api/meetings") {
    heldResponses.push(res);
    return; // aceita e não responde (Critério 2)
  }
  if (reqPath === "/api/events") {
    res.writeHead(200, { "Content-Type": "text/event-stream; charset=utf-8", "Cache-Control": "no-cache" });
    res.write('event: ready\ndata: {"ok": true}\n\n');
    heldResponses.push(res);
    return;
  }
  if (reqPath in MOCK_REPLIES) {
    res.writeHead(200, { "Content-Type": "application/json; charset=utf-8" });
    res.end(MOCK_REPLIES[reqPath]);
    return;
  }
  const rel = reqPath === "/" ? "index.html" : reqPath.replace(/^\/+/, "");
  const target = path.resolve(distDir, rel);
  const file = target.startsWith(distDir) && fs.existsSync(target) && fs.statSync(target).isFile()
    ? target : path.join(distDir, "index.html");
  res.writeHead(200, { "Content-Type": `${MIME[path.extname(file)] || "application/octet-stream"}; charset=utf-8` });
  fs.createReadStream(file).pipe(res);
}

function startHangingReadServer(distDir) {
  const openSockets = new Set();
  const heldResponses = [];
  return new Promise((resolve) => {
    const server = http.createServer((req, res) => handleHangingRequest(distDir, heldResponses, req, res));
    server.on("connection", (sock) => {
      openSockets.add(sock);
      sock.once("close", () => openSockets.delete(sock));
    });
    server.listen(0, "127.0.0.1", () => {
      const { port } = server.address();
      resolve({
        url: `http://127.0.0.1:${port}`,
        close: () =>
          new Promise((done) => {
            for (const r of heldResponses) { try { r.destroy(); } catch {} }
            for (const s of openSockets) { try { s.destroy(); } catch {} }
            server.close(() => done());
          }),
      });
    });
  });
}

function getClosedLocalUrl() {
  return new Promise((resolve, reject) => {
    const srv = http.createServer();
    srv.listen(0, "127.0.0.1", () => {
      const { port } = srv.address();
      srv.close((err) => (err ? reject(err) : resolve(`http://127.0.0.1:${port}`)));
    });
  });
}

async function measureReadTimeout(cdp, distDir) {
  const srv = await startHangingReadServer(distDir);
  let tReq = 0;
  const off = cdp.onEvent((m) => {
    if (m.method === "Network.requestWillBeSent" && m.params?.request?.url?.includes("/api/meetings")) {
      if (!tReq) tReq = Date.now();
    }
  });
  let tab = null;
  try {
    tab = await cdp.openTab(`${srv.url}/#/meetings?token=probe-f64`, 1280, 800);
    const deadline = Date.now() + 18_500;
    let found = null;
    while (Date.now() < deadline) {
      found = await cdp.evalJs(
        tab.sessionId,
        `(() => {
          const alert = Array.from(document.querySelectorAll('[role="alert"]')).find((el) => /Tempo limite/i.test(el.textContent || ""));
          if (!alert) return null;
          const retry = Array.from(alert.querySelectorAll("button")).some((b) => /Tentar de novo/i.test(b.textContent || ""));
          return { text: alert.textContent?.trim() || "", hasRetry: retry };
        })()`,
      );
      if (found) break;
      await sleep(80);
    }
    if (!found || !tReq) throw new Error(`Timeout de leitura não apareceu (tReq=${tReq}, found=${JSON.stringify(found)})`);
    const elapsedMs = Date.now() - tReq;
    if (elapsedMs < 14_500 || elapsedMs > 16_000 || !found.hasRetry) {
      throw new Error(`Critério 2 fora da faixa (<=16 s com retry): elapsed_ms=${elapsedMs}, found=${JSON.stringify(found)}`);
    }
    return { ok: true, error_shown_ms: elapsedMs, has_retry_button: found.hasRetry, message: found.text };
  } finally {
    off();
    if (tab) await cdp.closeTab(tab.targetId);
    await srv.close();
  }
}

async function fillConnectInputs(cdp, sessionId, typedUrl, typedToken) {
  const deadline = Date.now() + 8_000;
  while (Date.now() < deadline) {
    const ok = await cdp.evalJs(
      sessionId,
      `Boolean(document.querySelector('input[placeholder="http://127.0.0.1:..."]')) && Boolean(document.querySelector('input[placeholder="Token Bearer da sessão"]'))`,
    );
    if (ok) break;
    await sleep(100);
  }
  await cdp.evalJs(
    sessionId,
    `(() => {
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set;
      const u = document.querySelector('input[placeholder="http://127.0.0.1:..."]');
      const t = document.querySelector('input[placeholder="Token Bearer da sessão"]');
      setter.call(u, ${JSON.stringify(typedUrl)}); u.dispatchEvent(new Event("input", { bubbles: true }));
      setter.call(t, ${JSON.stringify(typedToken)}); t.dispatchEvent(new Event("input", { bubbles: true }));
    })()`,
  );
}

async function measureConnectScreenPreservation(cdp, distDir) {
  const staticSrv = await serveStaticDir(distDir);
  const deadUrl = await getClosedLocalUrl();
  const typedUrl = "http://127.0.0.1:19999";
  const typedToken = "token-sobrevivente-f64";
  let tTyped = 0;
  let autoRetries = 0;
  const off = cdp.onEvent((m) => {
    if (
      tTyped > 0 &&
      m.method === "Network.requestWillBeSent" &&
      m.params?.request?.method === "GET" &&
      m.params?.request?.url?.includes("/api/status")
    ) {
      autoRetries += 1;
    }
  });
  let tab = null;
  try {
    tab = await cdp.openTab(`${staticSrv.url}/#url=${encodeURIComponent(deadUrl)}&token=inicial`, 1280, 800);
    await fillConnectInputs(cdp, tab.sessionId, typedUrl, typedToken);
    tTyped = Date.now();
    const waitDeadline = tTyped + 10_000;
    while (Date.now() < waitDeadline && (Date.now() - tTyped < 6_200 || autoRetries < 3)) {
      await sleep(150);
    }
    const elapsedMs = Date.now() - tTyped;
    const after = await cdp.evalJs(
      tab.sessionId,
      `({
        url: document.querySelector('input[placeholder="http://127.0.0.1:..."]')?.value ?? null,
        token: document.querySelector('input[placeholder="Token Bearer da sessão"]')?.value ?? null,
      })`,
    );
    if (after.url !== typedUrl || after.token !== typedToken || autoRetries < 3 || elapsedMs < 6_000) {
      throw new Error(`Critério 4 falhou: after=${JSON.stringify(after)}, autoRetries=${autoRetries}, elapsedMs=${elapsedMs}`);
    }
    return { ok: true, elapsed_ms: elapsedMs, auto_retries_observed: autoRetries, url_preserved: true, token_preserved: true };
  } finally {
    off();
    if (tab) await cdp.closeTab(tab.targetId);
    await staticSrv.close();
  }
}

// Critérios 2 e 4 da F6.4: leitura segurada >15 s aborta em <=16 s; campos da tela de conexão sobrevivem a >=3 tentativas (6 s).
export default async function flow(cdp, ctx) {
  const readTimeout = await measureReadTimeout(cdp, ctx.distDir);
  const connectScreen = await measureConnectScreenPreservation(cdp, ctx.distDir);
  return { ok: true, read_timeout: readTimeout, connect_screen: connectScreen };
}
