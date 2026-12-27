import { spawn, spawnSync } from "node:child_process";
import fs from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const SCRIPT_DIR = path.dirname(fileURLToPath(import.meta.url));
export const UI_DIR = path.resolve(SCRIPT_DIR, "..");
export const REPO_ROOT = path.resolve(UI_DIR, "..");

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function unlinkBenchJunctions(dir) {
  let entries = [];
  try {
    entries = fs.readdirSync(dir, { withFileTypes: true });
  } catch {
    return;
  }
  for (const entry of entries) {
    if (!entry.isDirectory()) continue;
    const nm = path.join(dir, entry.name, "node_modules");
    try {
      if (fs.lstatSync(nm).isSymbolicLink()) fs.unlinkSync(nm);
    } catch {
      // sem junção nesta subpasta
    }
  }
}

export function removeTempDir(dir) {
  if (!dir || !fs.existsSync(dir)) return true;
  unlinkBenchJunctions(dir);
  try {
    fs.rmSync(dir, { recursive: true, force: true, maxRetries: 15, retryDelay: 250 });
  } catch {
    // fallback específico no Windows abaixo
  }
  if (fs.existsSync(dir) && process.platform === "win32") {
    spawnSync("cmd", ["/c", "rmdir", "/s", "/q", dir], { stdio: "ignore", timeout: 10_000 });
  }
  if (fs.existsSync(dir)) {
    console.warn(`probe: pasta temporária não removida (${dir})`);
    return false;
  }
  return true;
}

function isPidAlive(pid) {
  if (!pid || !Number.isInteger(pid) || pid <= 0) return false;
  try {
    process.kill(pid, 0);
    return true;
  } catch (err) {
    return err && err.code === "EPERM";
  }
}

export function terminateProcessTree(pid, signal = "SIGTERM") {
  if (!pid || !Number.isInteger(pid) || pid <= 0) return;
  if (process.platform === "win32") {
    spawnSync("taskkill", ["/F", "/T", "/PID", String(pid)], { stdio: "ignore", timeout: 5000 });
    return;
  }
  try {
    process.kill(pid, signal);
  } catch {
    // processo já encerrou
  }
}

async function waitProcessExit(proc, timeoutMs) {
  if (proc.exitCode !== null || proc.signalCode !== null) return true;
  return await new Promise((resolve) => {
    const timer = setTimeout(() => {
      proc.off("exit", onExit);
      resolve(false);
    }, timeoutMs);
    const onExit = () => {
      clearTimeout(timer);
      resolve(true);
    };
    proc.once("exit", onExit);
  });
}

export async function waitPidDead(pid, timeoutMs) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (!isPidAlive(pid)) return true;
    await sleep(50);
  }
  return !isPidAlive(pid);
}

function normalizeCmdPath(value) {
  return String(value || "").replace(/\\/g, "/").toLowerCase();
}

function matchesProbeDir(cmdLine, targetDir) {
  const normCmd = normalizeCmdPath(cmdLine);
  if (!/(^|\s)--worker(\s|$)/.test(normCmd) || !/(^|\s)--db(\s|$)/.test(normCmd)) return false;
  const normDir = normalizeCmdPath(targetDir).replace(/\/+$/, "");
  if (normDir && normCmd.includes(normDir)) return true;
  const base = path.basename(targetDir).toLowerCase().replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return Boolean(base) && new RegExp(`/${base}(?:$|["'\\s/])`).test(normCmd);
}

// F6.4 (C3 / Comportamento 5): lista workers `--worker --db` apontando para `targetDir` sem encerrar nenhum processo.
export function findStrayWorkers(targetDir) {
  if (!targetDir) return [];
  let rows = [];
  if (process.platform === "win32") {
    const ps =
      "@(Get-CimInstance Win32_Process -Filter \"CommandLine LIKE '%--worker%' AND CommandLine LIKE '%--db%'\" " +
      "| Where-Object { $_.ProcessId -ne $PID } | Select-Object ProcessId,CommandLine) | ConvertTo-Json -Compress";
    const r = spawnSync("powershell", ["-NoProfile", "-Command", ps], { encoding: "utf-8", timeout: 15_000 });
    if (r.status !== 0) throw new Error(`falha ao listar workers no Windows: ${(r.stderr || "").trim()}`);
    const raw = (r.stdout || "").trim();
    if (raw && raw !== "null") {
      const parsed = JSON.parse(raw);
      rows = (Array.isArray(parsed) ? parsed : [parsed]).map((p) => ({
        pid: Number(p.ProcessId),
        commandLine: String(p.CommandLine || ""),
      }));
    }
  } else {
    const r = spawnSync("ps", ["-eo", "pid=,args="], { encoding: "utf-8", timeout: 10_000 });
    if (r.status !== 0) throw new Error(`falha ao listar processos: ${(r.stderr || "").trim()}`);
    rows = (r.stdout || "").split(/\r?\n/).map((line) => {
      const m = line.match(/^\s*(\d+)\s+(.*)$/);
      return m ? { pid: Number(m[1]), commandLine: m[2] } : null;
    }).filter(Boolean);
  }
  return rows.filter((p) => Number.isInteger(p.pid) && p.pid > 0 && matchesProbeDir(p.commandLine, targetDir));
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

async function stopSeededService(proc, handshake) {
  const servicePid = Number.isInteger(handshake?.pid) ? handshake.pid : null;
  try {
    await fetch(`${handshake.url}/api/app/shutdown`, {
      method: "POST",
      headers: { Authorization: `Bearer ${handshake.token}` },
      signal: AbortSignal.timeout(3000),
    });
  } catch {
    // serviço pode já ter fechado
  }
  const exited = await waitProcessExit(proc, 4000);
  if (!exited) {
    terminateProcessTree(proc.pid, "SIGTERM");
    await waitProcessExit(proc, 1500);
    if (proc.exitCode === null && proc.signalCode === null) terminateProcessTree(proc.pid, "SIGKILL");
  }
  // No Windows, `.venv/Scripts/python.exe` é lançador e o serviço real tem `handshake.pid` diferente (`memory/maquina.md`).
  if (servicePid && servicePid !== proc.pid && !(await waitPidDead(servicePid, 2000))) {
    terminateProcessTree(servicePid, "SIGTERM");
    if (!(await waitPidDead(servicePid, 1500))) terminateProcessTree(servicePid, "SIGKILL");
  }
  proc.stdout?.destroy();
  proc.stderr?.destroy();
}

export async function startSeededService(uiDir, tmpBase, extraEnv = {}, opts = {}) {
  const py = findPython();
  const dbDir = opts.dbDir || fs.mkdtempSync(path.join(tmpBase, "db-"));
  const seedScript = path.join(REPO_ROOT, "scripts", "ui_seed.py");
  const env = {
    ...process.env,
    PYTHONPATH: REPO_ROOT,
    LISTENER_PIPELINE: "fake",
    LISTENER_LLM: "fake",
    ...extraEnv,
  };
  if (!opts.skipSeed) {
    const count = { f623: "20", f625: "5", f627: "11", f628: "5", f629: "2" }[opts.lote] ?? "12";
    const flags = { f624: ["--series-change"], f625: ["--radar"], f626: ["--coverage"], f627: ["--checks"], f628: ["--productivity"], f629: ["--visual-preview"] }[opts.lote] ?? [];
    const seedArgs = opts.seedArgs || ["--meetings", count, "--audio-min", "1", "--pause-queue", ...flags];
    const r = spawnSync(py, [seedScript, "--db", dbDir, ...seedArgs], { cwd: REPO_ROOT, env, encoding: "utf-8" });
    if (r.status !== 0) throw new Error(`ui_seed falhou: ${r.stderr}`);
  }
  const svcArgs = ["-m", "listener", "--service", "--db", dbDir, "--port", String(opts.port ?? 0), "--ui-dir", uiDir];
  if (opts.token) svcArgs.push("--token", String(opts.token));
  const proc = spawn(py, svcArgs, { cwd: REPO_ROOT, env });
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
    pid: handshake.pid,
    procPid: proc.pid,
    dbDir,
    stop: () => stopSeededService(proc, handshake),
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
    try {
      await Promise.race([this.send("Browser.close").catch(() => {}), sleep(1000)]);
    } catch {
      // conexão pode já ter fechado
    }
    this.ws.close();
    if (!(await waitProcessExit(this.proc, 2500))) {
      terminateProcessTree(this.proc.pid, "SIGTERM");
      if (!(await waitProcessExit(this.proc, 1500))) terminateProcessTree(this.proc.pid, "SIGKILL");
    }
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
