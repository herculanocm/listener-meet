#!/usr/bin/env node
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";
import { UI_DIR, buildUiTemp, findBrowser, findStrayWorkers, launchBrowser, removeTempDir, serveStaticDir, startSeededService } from "./probe_cdp.mjs";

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

function collectStaticJsDeps(distDir, entryFile) {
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
    for (const m of code.matchAll(/\bimport\s*(?:[^"']*from\s*)?["']\.\/([A-Za-z0-9_.-]+\.js)["']/g)) {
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
  for (const e of baseEntries) for (const d of collectStaticJsDeps(distDir, e)) overlayBase.add(d);
  const sumKb = (set) => Number(([...set].reduce((s, n) => s + (byName.get(n) || 0), 0) / 1024).toFixed(2));
  const overlayKb = {};
  for (const [label, prefix] of [["island", "RecordingIslandOverlay-"], ["system_cards", "SystemCardsOverlay-"]]) {
    const chunk = files.find((f) => f.name.startsWith(prefix) && f.name.endsWith(".js"));
    const deps = new Set(overlayBase);
    if (chunk) for (const d of collectStaticJsDeps(distDir, chunk.name)) deps.add(d);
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
    const t3 = await cdp.openTab(`${svc.url}/overlay.html#/overlay/call-prompt?token=${enc}`, 384, 200);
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

const LAYOUT_EXPR = `(() => {
  const sizes = new Set();
  const els = document.querySelectorAll("h1,h2,h3,p,span,button,a,label,input");
  const limit = Math.min(els.length, 400);
  for (let i = 0; i < limit; i++) {
    const el = els[i];
    if (el.offsetParent !== null) sizes.add(getComputedStyle(el).fontSize);
  }
  const mdBtn = Array.from(document.querySelectorAll("button")).find((b) => b.className.includes("h-8"));
  const card = document.querySelector("section");
  const overflow = document.documentElement.scrollWidth > window.innerWidth;
  const clipped = Array.from(document.querySelectorAll("h1,h2,h3")).filter((el) => el.scrollWidth > el.clientWidth + 1).length;
  const header = document.querySelector('[data-meeting-header="true"]');
  const player = document.querySelector("[data-player-compact]");
  const controlsOverflow = header
    ? Array.from(header.querySelectorAll("button, input")).filter((el) => {
        if (el.offsetParent === null) return false;
        const r = el.getBoundingClientRect();
        return r.right > window.innerWidth + 1 || r.left < -1;
      }).length
    : 0;
  return {
    font_sizes: [...sizes], button_md_h: mdBtn ? Math.round(mdBtn.getBoundingClientRect().height) : null,
    card_radius: card ? getComputedStyle(card).borderRadius : null, horizontal_overflow: overflow,
    clipped_headings: clipped, header_stacked: header ? getComputedStyle(header).flexDirection === "column" : null,
    player_compact: player ? player.getAttribute("data-player-compact") === "true" : null,
    header_controls_overflow: controlsOverflow,
  };
})()`;

function collectLayoutFailures(reports, w) {
  const failures = [];
  for (const r of reports) {
    if (r.horizontal_overflow) failures.push(`${r.route}: overflow horizontal`);
    if (r.clipped_headings > 0) failures.push(`${r.route}: ${r.clipped_headings} títulos cortados`);
    if (w < 760 && (r.route === "#/meetings/1" || r.route === "#/meeting/1")) {
      if (!r.header_stacked) failures.push(`${r.route}: cabeçalho não empilhou a ${w}px`);
      if (!r.player_compact) failures.push(`${r.route}: player não ficou compacto a ${w}px`);
      if (r.header_controls_overflow > 0) failures.push(`${r.route}: ${r.header_controls_overflow} controles cortados no cabeçalho`);
    }
  }
  return failures;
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
      const readySel = (route === "#/meetings/1" || route === "#/meeting/1") ? '[data-meeting-header="true"]' : "main, section, h1";
      for (let t = 0; t < 40 && !(await cdp.evalJs(tab.sessionId, `Boolean(document.querySelector(${JSON.stringify(readySel)}))`)); t++) {
        await new Promise((r) => setTimeout(r, 100));
      }
      await new Promise((r) => setTimeout(r, 150));
      reports.push({ route, ...(await cdp.evalJs(tab.sessionId, LAYOUT_EXPR)) });
      await cdp.closeTab(tab.targetId);
    }
    const failures = collectLayoutFailures(reports, w);
    if (failures.length > 0) throw new Error(`Falhas de layout em ${w}x${h}: ${failures.join("; ")}`);
    return { ok: true, size: `${w}x${h}`, failures, routes: reports };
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
    for (const theme of ["light", "dark"]) {
      for (const [w, h] of [[640, 480], [1100, 680], [1920, 1080]]) {
        for (const route of ROUTES) {
          const tab = await cdp.openTab(`${svc.url}/${route}?token=${enc}`, w, h);
          await cdp.evalJs(tab.sessionId, `document.documentElement.setAttribute("data-theme", "${theme}")`);
          const { data } = await cdp.send("Page.captureScreenshot", { format: "png" }, tab.sessionId);
          fs.writeFileSync(path.join(outDir, `${route.replace(/[#\/]+/g, "_").replace(/^_/, "")}-${theme}-${w}x${h}.png`), Buffer.from(data, "base64"));
          count += 1; await cdp.closeTab(tab.targetId);
        }
      }
    }
    for (const overlay of ["island", "toast", "call-prompt"]) {
      for (const bg of ["light", "dark", "checker"]) {
        const tab = await cdp.openTab(`${svc.url}/overlay.html#/overlay/${overlay}?token=${enc}`, 420, 380);
        const cssBg = bg === "light" ? "#f8fafc" : bg === "dark" ? "#0f172a" : "repeating-conic-gradient(#cbd5e1 0% 25%,#94a3b8 0% 50%) 0/16px 16px";
        await cdp.evalJs(tab.sessionId, `document.documentElement.style.background = "${cssBg}"`);
        const { data } = await cdp.send("Page.captureScreenshot", { format: "png" }, tab.sessionId);
        fs.writeFileSync(path.join(outDir, `overlay-${overlay}-${bg}.png`), Buffer.from(data, "base64"));
        count += 1; await cdp.closeTab(tab.targetId);
      }
    }
    return { ok: true, out_dir: outDir, count };
  } finally { await cdp.close(); await svc.stop(); }
}

function prepareBenchEntry(benchSrc, benchDir, files) {
  fs.mkdirSync(benchSrc, { recursive: true });
  const nmLink = path.join(benchSrc, "node_modules");
  if (!fs.existsSync(nmLink)) {
    fs.symlinkSync(fs.realpathSync(path.join(UI_DIR, "node_modules")), nmLink, process.platform === "win32" ? "junction" : "dir");
  }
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

  const benchSrc = path.join(tmpBase, `bench-${lote}-src`);
  const benchOut = path.join(tmpBase, `bench-${lote}-out`);
  prepareBenchEntry(benchSrc, benchDir, files);
  const { build } = await import("vite");
  await build({ configFile: path.join(UI_DIR, "vite.bench.config.ts"), root: benchSrc, logLevel: "silent", build: { outDir: benchOut, emptyOutDir: true } });

  const srv = await serveStaticDir(benchOut);
  const cdp = await launchBrowser(browserPath);
  try {
    const tab = await cdp.openTab(srv.url, 1280, 800);
    return { ok: true, lote, results: await cdp.evalJs(tab.sessionId, "window.__RUN_BENCHES__()") };
  } finally { await cdp.close(); await srv.close(); }
}

async function runFlows(lote, tmpBase, browserPath) {
  if (!lote) throw new Error("Informe o lote: node scripts/probe.mjs flows <lote>");
  const benchDir = path.join(UI_DIR, "bench", lote);
  const files = fs.existsSync(benchDir) ? fs.readdirSync(benchDir).filter((f) => f.endsWith(".flow.mjs")).sort() : [];
  if (!files.length) return { ok: true, lote, flows: {} };

  const distDir = path.join(tmpBase, "dist");
  await buildUiTemp(distDir);
  const seedArgs = ["f623", "f624"].includes(lote) ? ["--meetings", lote === "f623" ? "20" : "12", "--audio-min", "1", "--pause-queue"] : undefined;
  if (lote === "f624") seedArgs.push("--series-change");
  const svc = await startSeededService(distDir, tmpBase, {}, { seedArgs });
  const cdp = await launchBrowser(browserPath);
  const flows = {};
  try {
    for (const f of files) {
      const mod = await import(pathToFileURL(path.join(benchDir, f)).href);
      flows[f] = await mod.default(cdp, { url: svc.url, token: svc.token, distDir, tmpBase });
    }
    return { ok: true, lote, flows };
  } finally { await cdp.close(); await svc.stop(); }
}
async function runAll(tmpBase, browserPath) {
  const benches = {};
  for (const l of ["0b", "1e", "1f", "1g", "1h", "1i", "1j", "1k"]) benches[l] = await runBench(l, tmpBase, browserPath);
  const flows = {};
  for (const l of ["1e", "1g", "1h", "1i", "f64", "f65", "f66", "f67", "f68", "f69", "f610", "f611", "f612", "f613", "f617", "f618", "f619", "f621", "f622", "f623", "f624"]) flows[l] = await runFlows(l, tmpBase, browserPath);
  return {
    budget: await runBudget(tmpBase), contrast: await runContrast(tmpBase, browserPath),
    events: await runEvents(tmpBase, browserPath), layout_1100: await runLayout(tmpBase, browserPath, "1100x680"),
    layout_700: await runLayout(tmpBase, browserPath, "700x800"), layout_640: await runLayout(tmpBase, browserPath, "640x480"),
    benches, flows,
  };
}

async function main() {
  const opts = parseArgs(process.argv);
  const browserPath = opts.cmd === "budget" ? null : findBrowser(opts.browser);
  // F6.3: no Windows o `os.tmpdir()` pode vir no nome curto 8.3 (`USUARI~1.EX`); o Vite resolve o nome longo e monta
  // um caminho relativo inválido para o HTML do bench. O `realpathSync.native` devolve o nome longo.
  const tmpBase = fs.mkdtempSync(path.join(fs.realpathSync.native(os.tmpdir()), "lm-probe-"));
  let runErr = null;
  try {
    let out;
    if (opts.cmd === "budget") out = await runBudget(tmpBase);
    else if (opts.cmd === "contrast") out = await runContrast(tmpBase, browserPath);
    else if (opts.cmd === "events") out = await runEvents(tmpBase, browserPath);
    else if (opts.cmd === "layout") out = await runLayout(tmpBase, browserPath, opts.size);
    else if (opts.cmd === "shots") out = await runShots(tmpBase, browserPath);
    else if (opts.cmd === "bench") out = await runBench(opts.arg, tmpBase, browserPath);
    else if (opts.cmd === "flows") out = await runFlows(opts.arg, tmpBase, browserPath);
    else if (opts.cmd === "all") out = await runAll(tmpBase, browserPath);
    else throw new Error(`Subcomando desconhecido: ${opts.cmd}`);
    console.log(JSON.stringify(out, null, 2));
  } catch (err) { runErr = err; }
  finally {
    let stray = [], strayErr = null;
    try { stray = findStrayWorkers(tmpBase); } catch (err) { strayErr = err instanceof Error ? err : new Error(String(err)); }
    const removed = removeTempDir(tmpBase);
    const postErr = stray.length > 0
      ? new Error(`worker(s) --worker --db solto(s) apontando para ${tmpBase}: PID ${stray.map((p) => p.pid).join(", ")}`)
      : strayErr || (!removed ? new Error(`pasta temporária não removida: ${tmpBase}`) : null);
    if (postErr) { if (!runErr) runErr = postErr; else console.error(postErr.message); }
  }
  if (runErr) throw runErr;
}
main().catch((err) => { console.error(err instanceof Error ? err.message : String(err)); process.exit(1); });
