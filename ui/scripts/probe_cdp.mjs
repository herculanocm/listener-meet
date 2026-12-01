import { spawn, spawnSync } from "node:child_process";
import fs from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const SCRIPT_DIR = path.dirname(fileURLToPath(import.meta.url));
export const UI_DIR = path.resolve(SCRIPT_DIR, "..");
export const REPO_ROOT = path.resolve(UI_DIR, "..");

// F6.3: no Windows os filhos do Edge e o worker que o serviço solta seguram arquivos da pasta temporária depois de
// sair (EPERM no rmSync); a sobra numa pasta temporária não pode derrubar a sonda depois das medidas.
export function removeTempDir(dir) {
  try {
    fs.rmSync(dir, { recursive: true, force: true, maxRetries: 10, retryDelay: 300 });
  } catch (err) {
    console.warn(`probe: pasta temporária não removida (${err.code ?? err.message})`);
  }
}

export function findBrowser(override) {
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
      const m = fs.readFileSync(gitPath, "utf-8").match(/^gitdir:\s*(.+)$/m);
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

export function findPython() {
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

export function serveStaticDir(dir) {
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

export async function buildUiTemp(outDir) {
  const { build } = await import("vite");
  await build({ configFile: path.join(UI_DIR, "vite.config.ts"), root: UI_DIR, logLevel: "silent", build: { outDir, emptyOutDir: true } });
}

export async function startSeededService(uiDir, tmpBase) {
  const py = findPython();
  const dbDir = path.join(tmpBase, "db");
  fs.mkdirSync(dbDir, { recursive: true });
  const seedScript = path.join(REPO_ROOT, "scripts", "ui_seed.py");
  const env = { ...process.env, PYTHONPATH: REPO_ROOT, LISTENER_PIPELINE: "fake", LISTENER_LLM: "fake", LISTENER_LIVE: "fake" };
  const r = spawnSync(py, [seedScript, "--db", dbDir, "--meetings", "12", "--audio-min", "1"], { cwd: REPO_ROOT, env, encoding: "utf-8" });
  if (r.status !== 0) throw new Error(`ui_seed falhou: ${r.stderr}`);

  const proc = spawn(py, ["-m", "listener", "--service", "--db", dbDir, "--port", "0", "--ui-dir", uiDir], { cwd: REPO_ROOT, env });
  const handshake = await new Promise((resolve, reject) => {
    let buf = "";
    const timer = setTimeout(() => reject(new Error("timeout esperando handshake do serviço")), 15_000);
    proc.stdout.on("data", (chunk) => {
      buf += chunk.toString("utf-8");
      const nl = buf.indexOf("\n");
      if (nl >= 0) { clearTimeout(timer); resolve(JSON.parse(buf.slice(0, nl).trim())); }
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

export class CdpClient {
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
    if (res.exceptionDetails) {
      const detail = res.exceptionDetails.exception?.description || res.exceptionDetails.text || JSON.stringify(res.exceptionDetails);
      throw new Error(detail);
    }
    return res.result?.value;
  }
  async closeTab(targetId) {
    await this.send("Target.closeTarget", { targetId });
  }
  async close() {
    this.ws.close();
    this.proc.kill("SIGTERM");
    await new Promise((r) => { this.proc.once("exit", r); setTimeout(() => { this.proc.kill("SIGKILL"); r(); }, 2000); });
    removeTempDir(this.profileDir);
  }
}

export async function launchBrowser(browserPath) {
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
