#!/usr/bin/env node
import { spawn, spawnSync } from "node:child_process";
import fs from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const SCRIPT_DIR = path.dirname(fileURLToPath(import.meta.url));
const UI_DIR = path.resolve(SCRIPT_DIR, "..");
const REPO_ROOT = path.resolve(UI_DIR, "..");

const ROUTES = [
  "#/meetings", "#/meetings/1", "#/preflight", "#/actions", "#/ask",
  "#/people", "#/activity", "#/settings", "#/meeting/1",
];

function parseArgs(argv) {
  const opts = { cmd: argv[2] || "all", arg: null, browser: null, size: "1280x800" };
  for (let i = 3; i < argv.length; i++) {
    const a = argv[i];
    if (a === "--browser" && argv[i + 1]) opts.browser = argv[++i];
    else if (a === "--size" && argv[i + 1]) opts.size = argv[++i];
    else if (!a.startsWith("-") && !opts.arg) opts.arg = a;
  }
  return opts;
}

function findBrowser(override) {
  const candidates = [
    override,
    process.env.LISTENER_PROBE_BROWSER,
    "/usr/bin/google-chrome",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
    "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe",
    "C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe",
    "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
  ].filter(Boolean);
  for (const c of candidates) {
    if (fs.existsSync(c)) return c;
  }
  throw new Error("Navegador headless (Chrome/Edge) não encontrado; informe --browser");
}

function findMainRepoRoot() {
  const gitPath = path.join(REPO_ROOT, ".git");
  try {
    if (fs.statSync(gitPath).isFile()) {
      const content = fs.readFileSync(gitPath, "utf-8");
      const m = content.match(/^gitdir:\s*(.+)$/m);
      if (m) {
        const idx = m[1].trim().lastIndexOf(`${path.sep}.git${path.sep}`);
        if (idx > 0) return m[1].trim().slice(0, idx);
      }
    }
  } catch {
    // segue com REPO_ROOT
  }
  return REPO_ROOT;
}

function findPython() {
  const mainRoot = findMainRepoRoot();
  const candidates = [
    process.env.LISTENER_PYTHON,
    path.join(REPO_ROOT, ".venv", "bin", "python"),
    path.join(REPO_ROOT, ".venv", "Scripts", "python.exe"),
    path.join(mainRoot, ".venv", "bin", "python"),
    path.join(mainRoot, ".venv", "Scripts", "python.exe"),
    "python3",
    "python",
  ].filter(Boolean);
  for (const c of candidates) {
    if (!c.includes(path.sep) || fs.existsSync(c)) return c;
  }
  return "python3";
}

function serveStaticDir(dir) {
  const mimeTypes = { ".html": "text/html", ".js": "application/javascript", ".css": "text/css", ".svg": "image/svg+xml" };
  return new Promise((resolve) => {
    const server = http.createServer((req, res) => {
      const reqPath = (req.url || "/").split("?")[0];
      const rel = reqPath === "/" ? "index.html" : reqPath.replace(/^\/+/, "");
      const target = path.resolve(dir, rel);
      const file = target.startsWith(dir) && fs.existsSync(target) && fs.statSync(target).isFile()
        ? target
        : path.join(dir, "index.html");
      const ext = path.extname(file);
      res.writeHead(200, { "Content-Type": `${mimeTypes[ext] || "application/octet-stream"}; charset=utf-8` });
      fs.createReadStream(file).pipe(res);
    });
    server.listen(0, "127.0.0.1", () => {
      const addr = server.address();
      resolve({ url: `http://127.0.0.1:${addr.port}`, close: () => new Promise((r) => server.close(r)) });
    });
  });
}

async function buildUiTemp(outDir) {
  const { build } = await import("vite");
  await build({ configFile: path.join(UI_DIR, "vite.config.ts"), root: UI_DIR, logLevel: "silent", build: { outDir, emptyOutDir: true } });
}

async function startSeededService(uiDir, tmpBase) {
  const py = findPython();
  const dbDir = path.join(tmpBase, "db");
  fs.mkdirSync(dbDir, { recursive: true });
  const seedScript = path.join(REPO_ROOT, "scripts", "ui_seed.py");
  const env = { ...process.env, PYTHONPATH: REPO_ROOT, LISTENER_PIPELINE: "fake", LISTENER_LLM: "fake", LISTENER_LIVE: "fake" };

  if (fs.existsSync(seedScript)) {
    const r = spawnSync(py, [seedScript, "--db", dbDir, "--meetings", "12", "--audio-min", "1"], { cwd: REPO_ROOT, env, encoding: "utf-8" });
    if (r.status !== 0) throw new Error(`ui_seed falhou: ${r.stderr}`);
  } else {
    const inline = [
      "import sys; from pathlib import Path; from listener.store import Store",
      "s = Store(Path(sys.argv[1])); s.upsert_me('Você')",
      "s.people.create_person('Ana Silva', role='Produto')",
      "m = s.create_meeting('Alinhamento semanal', 'sistema', None, None)",
      "s.finish_meeting(m, 95000); s.close()",
    ].join("; ");
    const r = spawnSync(py, ["-c", inline, dbDir], { cwd: REPO_ROOT, env, encoding: "utf-8" });
    if (r.status !== 0) throw new Error(`seed mínimo falhou: ${r.stderr}`);
  }

  const proc = spawn(py, ["-m", "listener", "--service", "--db", dbDir, "--port", "0", "--ui-dir", uiDir], { cwd: REPO_ROOT, env });
  const handshake = await new Promise((resolve, reject) => {
    let buf = "";
    const timer = setTimeout(() => reject(new Error("timeout esperando handshake do serviço")), 15_000);
    proc.stdout.on("data", (chunk) => {
      buf += chunk.toString("utf-8");
      const nl = buf.indexOf("\n");
      if (nl >= 0) {
        clearTimeout(timer);
        resolve(JSON.parse(buf.slice(0, nl).trim()));
      }
    });
    proc.stderr.on("data", () => {});
    proc.on("exit", (code) => { clearTimeout(timer); reject(new Error(`serviço encerrou cedo (${code})`)); });
  });

  return {
    url: handshake.url,
    token: handshake.token,
    stop: async () => {
      proc.kill("SIGTERM");
      await new Promise((r) => { proc.once("exit", r); setTimeout(() => { proc.kill("SIGKILL"); r(); }, 2000); });
    },
  };
}

class CdpClient {
  constructor(ws, proc, profileDir) {
    this.ws = ws;
    this.proc = proc;
    this.profileDir = profileDir;
    this.seq = 0;
    this.pending = new Map();
    this.handlers = new Set();
    ws.addEventListener("message", (ev) => {
      const msg = JSON.parse(String(ev.data));
      if (msg.id && this.pending.has(msg.id)) {
        const { resolve, reject } = this.pending.get(msg.id);
        this.pending.delete(msg.id);
        if (msg.error) reject(new Error(msg.error.message || JSON.stringify(msg.error)));
        else resolve(msg.result);
      } else if (msg.method) {
        for (const h of this.handlers) h(msg);
      }
    });
  }
  send(method, params = {}, sessionId = undefined) {
    const id = ++this.seq;
    const payload = sessionId ? { id, method, params, sessionId } : { id, method, params };
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify(payload));
    });
  }
  onEvent(fn) {
    this.handlers.add(fn);
    return () => this.handlers.delete(fn);
  }
  async openTab(url, width = 1280, height = 800) {
    const { targetId } = await this.send("Target.createTarget", { url: "about:blank" });
    const { sessionId } = await this.send("Target.attachToTarget", { targetId, flatten: true });
    await this.send("Page.enable", {}, sessionId);
    await this.send("Runtime.enable", {}, sessionId);
    await this.send("Network.enable", {}, sessionId);
    await this.send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: false }, sessionId);
    const loaded = new Promise((resolve) => {
      const off = this.onEvent((m) => {
        if (m.sessionId === sessionId && m.method === "Page.loadEventFired") { off(); resolve(); }
      });
      setTimeout(() => { off(); resolve(); }, 8000);
    });
    await this.send("Page.navigate", { url }, sessionId);
    await loaded;
    await new Promise((r) => setTimeout(r, 250));
    return { targetId, sessionId };
  }
  async evalJs(sessionId, expression) {
    const res = await this.send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true }, sessionId);
    if (res.exceptionDetails) throw new Error(res.exceptionDetails.text || JSON.stringify(res.exceptionDetails.exception));
    return res.result?.value;
  }
  async closeTab(targetId) {
    await this.send("Target.closeTarget", { targetId });
  }
  async close() {
    this.ws.close();
    this.proc.kill("SIGTERM");
    await new Promise((r) => { this.proc.once("exit", r); setTimeout(() => { this.proc.kill("SIGKILL"); r(); }, 2000); });
    fs.rmSync(this.profileDir, { recursive: true, force: true });
  }
}

async function launchBrowser(browserPath) {
  const profileDir = fs.mkdtempSync(path.join(os.tmpdir(), "lm-chrome-"));
  const proc = spawn(browserPath, [
    "--headless=new", "--remote-debugging-port=0", "--no-sandbox",
    "--disable-gpu", "--disable-dev-shm-usage", `--user-data-dir=${profileDir}`, "about:blank",
  ]);
  const wsUrl = await new Promise((resolve, reject) => {
    let err = "";
    const timer = setTimeout(() => reject(new Error(`timeout abrindo navegador: ${err}`)), 12_000);
    proc.stderr.on("data", (d) => {
      err += d.toString("utf-8");
      const m = err.match(/DevTools listening on (ws:\/\/[^\s]+)/);
      if (m) { clearTimeout(timer); resolve(m[1]); }
    });
    proc.on("exit", (code) => { clearTimeout(timer); reject(new Error(`navegador saiu (${code}): ${err}`)); });
  });
  const ws = new WebSocket(wsUrl);
  await new Promise((resolve, reject) => { ws.addEventListener("open", resolve, { once: true }); ws.addEventListener("error", reject, { once: true }); });
  return new CdpClient(ws, proc, profileDir);
}

function collectOverlayDeps(distDir, entryFile) {
  const assetsDir = path.join(distDir, "assets");
  const seen = new Set();
  const stack = [entryFile];
  while (stack.length) {
    const name = stack.pop();
    if (!name || seen.has(name)) continue;
    const p = path.join(assetsDir, name);
    if (!fs.existsSync(p)) continue;
    seen.add(name);
    const code = fs.readFileSync(p, "utf-8");
    for (const m of code.matchAll(/["']\.\/([A-Za-z0-9_.-]+\.js)["']/g)) {
      stack.push(m[1]);
    }
  }
  return seen;
}

async function runBudget(tmpBase) {
  const distDir = path.join(tmpBase, "dist");
  await buildUiTemp(distDir);
  const assetsDir = path.join(distDir, "assets");
  const files = fs.readdirSync(assetsDir).map((name) => {
    const bytes = fs.statSync(path.join(assetsDir, name)).size;
    return { name, bytes, kb: Number((bytes / 1024).toFixed(2)) };
  });
  const byName = new Map(files.map((f) => [f.name, f.bytes]));
  const overlayHtml = fs.readFileSync(path.join(distDir, "overlay.html"), "utf-8");
  const baseEntries = [...overlayHtml.matchAll(/\/assets\/([A-Za-z0-9_.-]+\.js)/g)].map((m) => m[1]);
  const overlayBase = new Set();
  for (const e of baseEntries) for (const d of collectOverlayDeps(distDir, e)) overlayBase.add(d);
  const sumKb = (set) => Number(([...set].reduce((s, n) => s + (byName.get(n) || 0), 0) / 1024).toFixed(2));
  const overlayKb = {};
  for (const [label, prefix] of [["island", "RecordingIslandOverlay-"], ["drawer", "LiveDrawerOverlay-"], ["system_cards", "SystemCardsOverlay-"]]) {
    const chunk = files.find((f) => f.name.startsWith(prefix) && f.name.endsWith(".js"));
    const deps = new Set(overlayBase);
    if (chunk) for (const d of collectOverlayDeps(distDir, chunk.name)) deps.add(d);
    overlayKb[label] = sumKb(deps);
  }
  const jsFiles = files.filter((f) => f.name.endsWith(".js"));
  const totalJsKb = Number(jsFiles.reduce((s, f) => s + f.kb, 0).toFixed(2));
  const maxChunkKb = Math.max(0, ...jsFiles.map((f) => f.kb));
  const maxOverlayKb = Math.max(0, ...Object.values(overlayKb));
  return { ok: maxOverlayKb <= 280, overlay_js_kb: overlayKb, max_overlay_kb: maxOverlayKb, total_js_kb: totalJsKb, max_chunk_kb: maxChunkKb, files };
}

const CONTRAST_EXPR = `(() => {
  const ctx = document.createElement("canvas").getContext("2d");
  const parseColor = (v) => {
    ctx.clearRect(0,0,1,1); ctx.fillStyle = "#000000"; ctx.fillStyle = v.trim(); ctx.fillRect(0,0,1,1);
    const [r,g,b] = ctx.getImageData(0,0,1,1).data; return [r,g,b];
  };
  const lum = ([r,g,b]) => {
    const c = [r,g,b].map(x => { const s = x/255; return s <= 0.03928 ? s/12.92 : ((s+0.055)/1.055)**2.4; });
    return 0.2126*c[0] + 0.7152*c[1] + 0.0722*c[2];
  };
  const cr = (a, b) => { const la = lum(parseColor(a)), lb = lum(parseColor(b)); return (Math.max(la,lb)+0.05)/(Math.min(la,lb)+0.05); };
  const textTokens = ["--text","--text-secondary","--text-muted","--text-placeholder","--accent","--danger-text","--danger","--success","--warning","--info","--status-recording","--status-paused","--status-processing","--status-done","--status-error","--channel-mic","--channel-meeting"];
  const bgTokens = ["--bg-app","--bg-layer","--bg-layer-alt","--bg-surface","--bg-elevated","--bg-subtle"];
  const failures = []; let checked = 0;
  for (const theme of ["light","dark"]) {
    document.documentElement.setAttribute("data-theme", theme);
    const st = getComputedStyle(document.documentElement);
    const get = (k) => st.getPropertyValue(k).trim();
    for (const fg of textTokens) for (const bg of bgTokens) {
      checked++; const ratio = cr(get(fg), get(bg));
      if (ratio < 4.5) failures.push({ theme, pair: fg + " on " + bg, ratio: Number(ratio.toFixed(2)), min: 4.5 });
    }
    const extra = [
      ["--accent","--accent-soft",4.5],["--danger-text","--danger-bg",4.5],["--success","--success-bg",4.5],
      ["--warning","--warning-bg",4.5],["--info","--info-bg",4.5],["--on-accent","--accent",4.5],
      ["--on-accent","--accent-hover",4.5],["--on-danger","--danger-fill",4.5],
      ...Array.from({length:8}, (_,i) => ["--on-speaker","--speaker-"+i,4.5]),
      ...["--stroke-control","--stroke-focus"].flatMap(s => ["--bg-app","--bg-layer","--bg-surface","--bg-subtle"].map(b => [s,b,3.0])),
    ];
    for (const [fg,bg,min] of extra) {
      checked++; const ratio = cr(get(fg), get(bg));
      if (ratio < min) failures.push({ theme, pair: fg + " on " + bg, ratio: Number(ratio.toFixed(2)), min });
    }
  }
  return { ok: failures.length === 0, checked, failures };
})()`;

async function runContrast(tmpBase, browserPath) {
  const distDir = path.join(tmpBase, "dist");
  await buildUiTemp(distDir);
  const srv = await serveStaticDir(distDir);
  const cdp = await launchBrowser(browserPath);
  try {
    const tab = await cdp.openTab(srv.url, 1280, 800);
    const result = await cdp.evalJs(tab.sessionId, CONTRAST_EXPR);
    if (!result.ok) throw new Error(`Falhas de contraste: ${JSON.stringify(result.failures)}`);
    return result;
  } finally {
    await cdp.close();
    await srv.close();
  }
}

async function fetchDebugStats(svc) {
  const res = await fetch(`${svc.url}/api/debug/stats`, { headers: { Authorization: `Bearer ${svc.token}` } });
  return res.ok ? await res.json() : null;
}

async function patchTheme(svc, theme) {
  await fetch(`${svc.url}/api/settings`, {
    method: "PATCH",
    headers: { Authorization: `Bearer ${svc.token}`, "Content-Type": "application/json" },
    body: JSON.stringify({ settings: { "ui.theme": theme } }),
  });
}

async function runEvents(tmpBase, browserPath) {
  const distDir = path.join(tmpBase, "dist");
  await buildUiTemp(distDir);
  const svc = await startSeededService(distDir, tmpBase);
  const cdp = await launchBrowser(browserPath);
  const sseReqs = [];
  const offNet = cdp.onEvent((m) => {
    if (m.method === "Network.requestWillBeSent" && m.params?.request?.url?.includes("/api/events")) {
      sseReqs.push({ sessionId: m.sessionId, ts: Date.now() });
    }
  });
  try {
    const enc = encodeURIComponent(svc.token);
    const t1 = await cdp.openTab(`${svc.url}/#token=${enc}`, 1280, 800);
    const t2 = await cdp.openTab(`${svc.url}/overlay.html#/overlay/island?token=${enc}`, 380, 180);
    const t3 = await cdp.openTab(`${svc.url}/overlay.html#/overlay/drawer?token=${enc}`, 400, 340);
    await new Promise((r) => setTimeout(r, 900));
    const statsBefore = await fetchDebugStats(svc);
    if (statsBefore && statsBefore.sse_subscribers !== 1) throw new Error(`sse_subscribers esperado 1, obtido ${statsBefore.sse_subscribers}`);
    if (sseReqs.length !== 1) throw new Error(`CDP viu ${sseReqs.length} pedidos /api/events (esperado 1)`);
    const setupTap = `(() => { window.__probeBc = []; new BroadcastChannel("listener-events").onmessage = (e) => window.__probeBc.push(e.data); return true; })()`;
    await cdp.evalJs(t2.sessionId, setupTap);
    await cdp.evalJs(t3.sessionId, setupTap);
    await patchTheme(svc, "dark");
    await new Promise((r) => setTimeout(r, 350));
    const bcAll = [...(await cdp.evalJs(t2.sessionId, "window.__probeBc")), ...(await cdp.evalJs(t3.sessionId, "window.__probeBc"))];
    if (!bcAll.some((e) => e.name === "settings.changed")) throw new Error("BroadcastChannel não entregou settings.changed para seguidoras");
    const beforeFailover = sseReqs.length;
    await cdp.closeTab(t1.targetId);
    await new Promise((r) => setTimeout(r, 1200));
    await patchTheme(svc, "light");
    await new Promise((r) => setTimeout(r, 250));
    const statsAfter = await fetchDebugStats(svc);
    const bcAfter = [...(await cdp.evalJs(t2.sessionId, "window.__probeBc")), ...(await cdp.evalJs(t3.sessionId, "window.__probeBc"))];
    const resyncSeen = bcAfter.some((e) => e.name === "resync");
    const failoverReqs = sseReqs.length - beforeFailover;
    if (failoverReqs !== 1 || !resyncSeen) throw new Error(`Failover falhou: novos /api/events=${failoverReqs}, resync=${resyncSeen}`);
    if (statsAfter && statsAfter.sse_subscribers !== 1) throw new Error(`sse_subscribers após failover esperado 1, obtido ${statsAfter.sse_subscribers}`);
    return { ok: true, sse_requests_before: beforeFailover, sse_requests_after_failover: failoverReqs, sse_subscribers_server: statsBefore?.sse_subscribers ?? null, resync_broadcast: resyncSeen };
  } finally {
    offNet();
    await cdp.close();
    await svc.stop();
  }
}

async function runLayout(tmpBase, browserPath, sizeArg) {
  const [w, h] = sizeArg.split("x").map(Number);
  const distDir = path.join(tmpBase, "dist");
  await buildUiTemp(distDir);
  const svc = await startSeededService(distDir, tmpBase);
  const cdp = await launchBrowser(browserPath);
  try {
    const enc = encodeURIComponent(svc.token);
    const reports = [];
    for (const route of ROUTES) {
      const tab = await cdp.openTab(`${svc.url}/${route}?token=${enc}`, w, h);
      await new Promise((r) => setTimeout(r, 500));
      const rep = await cdp.evalJs(tab.sessionId, `(() => {
        const sizes = new Set();
        document.querySelectorAll("h1,h2,h3,p,span,button,a,label,input").forEach(el => {
          if (el.offsetParent !== null) sizes.add(getComputedStyle(el).fontSize);
        });
        const mdBtn = Array.from(document.querySelectorAll("button")).find(b => b.className.includes("h-8"));
        const card = document.querySelector("section");
        const overflow = document.documentElement.scrollWidth > window.innerWidth;
        const clipped = Array.from(document.querySelectorAll("h1,h2,h3")).filter(el => el.scrollWidth > el.clientWidth + 1).length;
        return {
          font_sizes: [...sizes],
          button_md_h: mdBtn ? Math.round(mdBtn.getBoundingClientRect().height) : null,
          card_radius: card ? getComputedStyle(card).borderRadius : null,
          horizontal_overflow: overflow,
          clipped_headings: clipped,
        };
      })()`);
      reports.push({ route, ...rep });
      await cdp.closeTab(tab.targetId);
    }
    return { ok: true, size: `${w}x${h}`, routes: reports };
  } finally {
    await cdp.close();
    await svc.stop();
  }
}

async function runShots(tmpBase, browserPath) {
  const distDir = path.join(tmpBase, "dist");
  await buildUiTemp(distDir);
  const svc = await startSeededService(distDir, tmpBase);
  const cdp = await launchBrowser(browserPath);
  const outDir = fs.mkdtempSync(path.join(os.tmpdir(), "lm-probe-shots-"));
  let count = 0;
  try {
    const enc = encodeURIComponent(svc.token);
    const sizes = [[640, 480], [1100, 680], [1920, 1080]];
    for (const theme of ["light", "dark"]) {
      for (const [w, h] of sizes) {
        for (const route of ROUTES) {
          const tab = await cdp.openTab(`${svc.url}/${route}?token=${enc}`, w, h);
          await cdp.evalJs(tab.sessionId, `document.documentElement.setAttribute("data-theme", "${theme}")`);
          const { data } = await cdp.send("Page.captureScreenshot", { format: "png" }, tab.sessionId);
          const slug = route.replace(/[#\/]+/g, "_").replace(/^_/, "");
          fs.writeFileSync(path.join(outDir, `${slug}-${theme}-${w}x${h}.png`), Buffer.from(data, "base64"));
          count += 1;
          await cdp.closeTab(tab.targetId);
        }
      }
    }
    for (const overlay of ["island", "drawer", "toast", "call-prompt"]) {
      for (const bg of ["light", "dark", "checker"]) {
        const tab = await cdp.openTab(`${svc.url}/overlay.html#/overlay/${overlay}?token=${enc}`, 420, 380);
        const cssBg = bg === "light" ? "#f8fafc" : bg === "dark" ? "#0f172a" : "repeating-conic-gradient(#cbd5e1 0% 25%,#94a3b8 0% 50%) 0/16px 16px";
        await cdp.evalJs(tab.sessionId, `document.documentElement.style.background = "${cssBg}"`);
        const { data } = await cdp.send("Page.captureScreenshot", { format: "png" }, tab.sessionId);
        fs.writeFileSync(path.join(outDir, `overlay-${overlay}-${bg}.png`), Buffer.from(data, "base64"));
        count += 1;
        await cdp.closeTab(tab.targetId);
      }
    }
    return { ok: true, out_dir: outDir, count };
  } finally {
    await cdp.close();
    await svc.stop();
  }
}

function prepareBenchEntry(benchSrc, benchDir, files) {
  fs.mkdirSync(benchSrc, { recursive: true });
  fs.symlinkSync(
    fs.realpathSync(path.join(UI_DIR, "node_modules")),
    path.join(benchSrc, "node_modules"),
    process.platform === "win32" ? "junction" : "dir",
  );
  const imports = files.map((f, i) => `import b${i} from ${JSON.stringify(path.join(benchDir, f))};`).join("\n");
  const list = files.map((f, i) => `[${JSON.stringify(f)}, b${i}]`).join(", ");
  fs.writeFileSync(path.join(benchSrc, "index.html"), `<div id="bench-root"></div><script type="module" src="./entry.ts"></script>`);
  fs.writeFileSync(path.join(benchSrc, "bench.css"), [
    `@import ${JSON.stringify(path.join(UI_DIR, "src", "styles", "tokens.css"))};`,
    `@source ${JSON.stringify(path.join(UI_DIR, "src"))};`,
    `@source ${JSON.stringify(path.join(UI_DIR, "bench"))};`,
  ].join("\n"));
  fs.writeFileSync(path.join(benchSrc, "entry.ts"), [
    `import "./bench.css";`,
    `import { createBenchContext } from ${JSON.stringify(path.join(UI_DIR, "bench", "harness.ts"))};`,
    imports,
    `window.__RUN_BENCHES__ = async () => {`,
    `  const host = document.getElementById("bench-root"); const out = {};`,
    `  for (const [name, fn] of [${list}]) {`,
    `    const ctx = createBenchContext(host); try { out[name] = await fn(ctx); } finally { ctx.cleanup(); }`,
    `  } return out;`,
    `};`,
  ].join("\n"));
}

async function runBench(lote, tmpBase, browserPath) {
  if (!lote) throw new Error("Informe o lote: node scripts/probe.mjs bench <lote>");
  const benchDir = path.join(UI_DIR, "bench", lote);
  const files = fs.existsSync(benchDir) ? fs.readdirSync(benchDir).filter((f) => f.endsWith(".bench.tsx")).sort() : [];
  if (!files.length) return { ok: true, lote, results: {} };

  const benchSrc = path.join(tmpBase, "bench-src");
  const benchOut = path.join(tmpBase, "bench-out");
  prepareBenchEntry(benchSrc, benchDir, files);
  const { build } = await import("vite");
  await build({ configFile: path.join(UI_DIR, "vite.bench.config.ts"), root: benchSrc, logLevel: "silent", build: { outDir: benchOut, emptyOutDir: true } });

  const srv = await serveStaticDir(benchOut);
  const cdp = await launchBrowser(browserPath);
  try {
    const tab = await cdp.openTab(srv.url, 1280, 800);
    const results = await cdp.evalJs(tab.sessionId, "window.__RUN_BENCHES__()");
    return { ok: true, lote, results };
  } finally {
    await cdp.close();
    await srv.close();
  }
}

async function runFlows(lote, tmpBase, browserPath) {
  if (!lote) throw new Error("Informe o lote: node scripts/probe.mjs flows <lote>");
  const benchDir = path.join(UI_DIR, "bench", lote);
  const files = fs.existsSync(benchDir) ? fs.readdirSync(benchDir).filter((f) => f.endsWith(".flow.mjs")).sort() : [];
  if (!files.length) return { ok: true, lote, flows: {} };

  const distDir = path.join(tmpBase, "dist");
  await buildUiTemp(distDir);
  const svc = await startSeededService(distDir, tmpBase);
  const cdp = await launchBrowser(browserPath);
  const flows = {};
  try {
    for (const f of files) {
      const mod = await import(pathToFileURL(path.join(benchDir, f)).href);
      flows[f] = await mod.default(cdp, { url: svc.url, token: svc.token });
    }
    return { ok: true, lote, flows };
  } finally {
    await cdp.close();
    await svc.stop();
  }
}

async function main() {
  const opts = parseArgs(process.argv);
  const browserPath = opts.cmd === "budget" ? null : findBrowser(opts.browser);
  const tmpBase = fs.mkdtempSync(path.join(os.tmpdir(), "lm-probe-"));
  try {
    let out;
    if (opts.cmd === "budget") out = await runBudget(tmpBase);
    else if (opts.cmd === "contrast") out = await runContrast(tmpBase, browserPath);
    else if (opts.cmd === "events") out = await runEvents(tmpBase, browserPath);
    else if (opts.cmd === "layout") out = await runLayout(tmpBase, browserPath, opts.size);
    else if (opts.cmd === "shots") out = await runShots(tmpBase, browserPath);
    else if (opts.cmd === "bench") out = await runBench(opts.arg, tmpBase, browserPath);
    else if (opts.cmd === "flows") out = await runFlows(opts.arg, tmpBase, browserPath);
    else if (opts.cmd === "all") {
      const benches = {};
      for (const l of ["0b", "1e", "1f", "1g", "1h", "1i", "1j", "1k"]) benches[l] = await runBench(l, tmpBase, browserPath);
      const flows = {};
      for (const l of ["1e", "1g", "1h", "1i"]) flows[l] = await runFlows(l, tmpBase, browserPath);
      out = {
        budget: await runBudget(tmpBase),
        contrast: await runContrast(tmpBase, browserPath),
        events: await runEvents(tmpBase, browserPath),
        layout_1100: await runLayout(tmpBase, browserPath, "1100x680"),
        layout_640: await runLayout(tmpBase, browserPath, "640x480"),
        benches,
        flows,
      };
    } else {
      throw new Error(`Subcomando desconhecido: ${opts.cmd}`);
    }
    console.log(JSON.stringify(out, null, 2));
  } finally {
    fs.rmSync(tmpBase, { recursive: true, force: true });
  }
}

main().catch((err) => {
  console.error(err instanceof Error ? err.message : String(err));
  process.exit(1);
});
