// Fluxo F6.5 (critérios 5 e 8): faixa U-218 no Workspace e na ilha, 0 pedidos de token vazio e U-217 único após 5 s.
import { spawnSync } from "node:child_process";
import http from "node:http";
import path from "node:path";
import {
  REPO_ROOT,
  findPython,
  startSeededService,
  terminateProcessTree,
  waitPidDead,
} from "../../scripts/probe_cdp.mjs";

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const BANNER_EXPR = `Boolean(document.querySelector('[data-reconnecting-banner="1"]'))`;
const U217_COUNT_EXPR = `Array.from(document.querySelectorAll('div')).filter((el) => el.childElementCount === 0 && /gravação interrompida foi recuperada/i.test(el.textContent || "")).length`;

function getFreePort() {
  return new Promise((resolve, reject) => {
    const srv = http.createServer();
    srv.listen(0, "127.0.0.1", () => {
      const { port } = srv.address();
      srv.close((err) => (err ? reject(err) : resolve(port)));
    });
  });
}

async function waitForExpr(cdp, sessionId, expr, want, timeoutMs) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const val = await cdp.evalJs(sessionId, expr);
    if (val === want) return true;
    await sleep(50);
  }
  return false;
}

async function waitSseSubscribers(url, token, target, timeoutMs) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const res = await fetch(`${url}/api/debug/stats`, { headers: { Authorization: `Bearer ${token}` } });
      if (res.ok && (await res.json()).sse_subscribers === target) return true;
    } catch {
      // serviço pode estar reiniciando
    }
    await sleep(50);
  }
  return false;
}

function hasEmptyToken(req) {
  const url = String(req?.url || "");
  if (!url.includes("/api/")) return false;
  const headers = req?.headers || {};
  const authKey = Object.keys(headers).find((k) => k.toLowerCase() === "authorization");
  const authVal = authKey ? String(headers[authKey] || "") : "";
  if (authVal) return !authVal.startsWith("Bearer ") || authVal.slice(7).trim() === "";
  const parsed = new URL(url);
  if (parsed.searchParams.has("token")) return parsed.searchParams.get("token").trim() === "";
  return true;
}

async function killServicePid(svc) {
  terminateProcessTree(svc.pid);
  const dead = await waitPidDead(svc.pid, 5000);
  if (!dead) throw new Error(`service_pid ${svc.pid} não encerrou em 5 s`);
  if (svc.procPid && svc.procPid !== svc.pid && !(await waitPidDead(svc.procPid, 2000))) {
    terminateProcessTree(svc.procPid);
    await waitPidDead(svc.procPid, 2000);
  }
}

async function waitBannerTabs(cdp, wsTab, islandTab, want, tRef) {
  const [ws, island] = await Promise.all([
    waitForExpr(cdp, wsTab.sessionId, BANNER_EXPR, want, 4000).then((ok) => ({ ok, ms: Date.now() - tRef })),
    waitForExpr(cdp, islandTab.sessionId, BANNER_EXPR, want, 4000).then((ok) => ({ ok, ms: Date.now() - tRef })),
  ]);
  if (!ws.ok || !island.ok) {
    throw new Error(`Faixa U-218 (want=${want}) falhou: ws=${JSON.stringify(ws)}, island=${JSON.stringify(island)}`);
  }
  return { ws, island };
}

function attachTokenCounter(cdp, port) {
  const stats = { apiRequests: 0, emptyTokenRequests: 0 };
  const prefix = `http://127.0.0.1:${port}/api/`;
  const off = cdp.onEvent((m) => {
    if (m.method !== "Network.requestWillBeSent") return;
    const req = m.params?.request;
    if (!req?.url?.startsWith(prefix)) return;
    stats.apiRequests += 1;
    if (hasEmptyToken(req)) stats.emptyTokenRequests += 1;
  });
  return { stats, off };
}

async function measureCriterion5(cdp, ctx) {
  const port = await getFreePort();
  const token = "f65-c5-fixed-token";
  const enc = encodeURIComponent(token);
  let svc = await startSeededService(ctx.distDir, ctx.tmpBase, {}, { port, token });
  let svcAlive = true;
  const net = attachTokenCounter(cdp, port);
  let wsTab = null;
  let islandTab = null;
  try {
    wsTab = await cdp.openTab(`${svc.url}/#/meetings?token=${enc}`, 1280, 800);
    islandTab = await cdp.openTab(`${svc.url}/overlay.html#/overlay/island?token=${enc}`, 384, 200);
    if (!(await waitSseSubscribers(svc.url, token, 1, 6000))) throw new Error("SSE não conectou antes da queda no critério 5");
    const tKill = Date.now();
    await killServicePid(svc);
    svcAlive = false;
    const shown = await waitBannerTabs(cdp, wsTab, islandTab, true, tKill);
    await sleep(400);
    svc = await startSeededService(ctx.distDir, ctx.tmpBase, {}, { dbDir: svc.dbDir, skipSeed: true, port, token });
    svcAlive = true;
    const tBack = Date.now();
    const gone = await waitBannerTabs(cdp, wsTab, islandTab, false, tBack);
    if (shown.ws.ms > 3000 || shown.island.ms > 3000 || gone.ws.ms > 3000 || gone.island.ms > 3000 || net.stats.emptyTokenRequests > 0) {
      throw new Error(`Critério 5 fora do teto: appear=${shown.ws.ms}/${shown.island.ms}ms, gone=${gone.ws.ms}/${gone.island.ms}ms, empty=${net.stats.emptyTokenRequests}`);
    }
    return {
      ok: true, same_port_rebind_ok: true,
      banner_appear_ms: shown.ws.ms, island_banner_appear_ms: shown.island.ms,
      banner_disappear_ms: gone.ws.ms, island_banner_disappear_ms: gone.island.ms,
      api_requests_observed: net.stats.apiRequests, empty_token_requests: net.stats.emptyTokenRequests,
    };
  } finally {
    net.off();
    if (islandTab) await cdp.closeTab(islandTab.targetId);
    if (wsTab) await cdp.closeTab(wsTab.targetId);
    if (svc && svcAlive) await svc.stop();
  }
}

function addRecordingToDb(dbDir) {
  const py = findPython();
  const seedScript = path.join(REPO_ROOT, "scripts", "ui_seed.py");
  const r = spawnSync(py, [seedScript, "--db", dbDir, "--add-recording-only"], { cwd: REPO_ROOT, encoding: "utf-8" });
  if (r.status !== 0) throw new Error(`ui_seed --add-recording-only falhou: ${r.stderr}`);
}

async function measureCriterion8(cdp, ctx) {
  const port = await getFreePort();
  const token = "f65-c8-fixed-token";
  const enc = encodeURIComponent(token);
  let svc = await startSeededService(
    ctx.distDir, ctx.tmpBase, {},
    { port, token, seedArgs: ["--meetings", "4", "--audio-min", "1", "--pause-queue", "--recording-meetings", "1"] },
  );
  let svcAlive = true;
  let toastTab = null;
  try {
    // Aguarda 5 s sem nenhum assinante SSE antes de abrir a aba que exibe avisos fora da casca.
    await sleep(5000);
    const statsBefore = await (await fetch(`${svc.url}/api/debug/stats`, { headers: { Authorization: `Bearer ${token}` } })).json();
    if (statsBefore.sse_subscribers !== 0) {
      throw new Error(`Esperava 0 assinantes antes da aba toast, obtido ${statsBefore.sse_subscribers}`);
    }
    toastTab = await cdp.openTab(`${svc.url}/overlay.html#/overlay/toast?token=${enc}`, 384, 220);
    if (!(await waitForExpr(cdp, toastTab.sessionId, U217_COUNT_EXPR, 1, 4000))) {
      throw new Error(`Critério 8: U-217 esperado 1 vez após 5 s, obtido ${await cdp.evalJs(toastTab.sessionId, U217_COUNT_EXPR)}`);
    }
    await sleep(700);
    const lateCount = await cdp.evalJs(toastTab.sessionId, U217_COUNT_EXPR);
    if (lateCount !== 1) throw new Error(`Critério 8: U-217 duplicou após estabilizar (${lateCount})`);

    // Fecha o toast atual e reinicia o serviço com nova gravação presa para provar que id=1 do processo novo não é descartado.
    await cdp.evalJs(toastTab.sessionId, `document.querySelector('button')?.click()`);
    await waitForExpr(cdp, toastTab.sessionId, U217_COUNT_EXPR, 0, 2000);
    await killServicePid(svc);
    svcAlive = false;
    await sleep(400);
    addRecordingToDb(svc.dbDir);
    svc = await startSeededService(ctx.distDir, ctx.tmpBase, {}, { dbDir: svc.dbDir, skipSeed: true, port, token });
    svcAlive = true;
    if (!(await waitForExpr(cdp, toastTab.sessionId, U217_COUNT_EXPR, 1, 5000))) {
      throw new Error(`Aviso id=1 do processo novo não apareceu na aba montada (${await cdp.evalJs(toastTab.sessionId, U217_COUNT_EXPR)})`);
    }
    await sleep(600);
    const afterRestartCount = await cdp.evalJs(toastTab.sessionId, U217_COUNT_EXPR);
    if (afterRestartCount !== 1) throw new Error(`Aviso do processo novo apareceu ${afterRestartCount} vezes`);
    return { ok: true, late_connect_wait_ms: 5000, late_connect_toast_count: lateCount, after_restart_toast_count: afterRestartCount };
  } finally {
    if (toastTab) await cdp.closeTab(toastTab.targetId);
    if (svc && svcAlive) await svc.stop();
  }
}

export default async function flow(cdp, ctx) {
  const criterio5 = await measureCriterion5(cdp, ctx);
  const criterio8 = await measureCriterion8(cdp, ctx);
  return { ok: Boolean(criterio5.ok && criterio8.ok), criterio_5: criterio5, criterio_8: criterio8 };
}
