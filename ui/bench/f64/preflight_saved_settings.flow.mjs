import { startSeededService } from "../../scripts/probe_cdp.mjs";

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function waitPreflightReady(cdp, sessionId, timeoutMs = 10_000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const ready = await cdp.evalJs(
      sessionId,
      `(() => {
        const hasCta = Array.from(document.querySelectorAll("button")).some((b) => b.textContent?.includes("Iniciar gravação"));
        const hasSettings = performance.getEntriesByType("resource").some((e) => e.name.includes("/api/settings"));
        return hasCta && hasSettings;
      })()`,
    );
    if (ready) {
      await sleep(200);
      return;
    }
    await sleep(100);
  }
  throw new Error("PreflightPage + /api/settings não carregaram no prazo");
}

async function readSwitches(cdp, sessionId) {
  return await cdp.evalJs(
    sessionId,
    `({
      live: document.querySelector('button[role="switch"][aria-label="Legenda ao vivo"]')?.getAttribute("aria-checked") === "true",
      partial: document.querySelector('button[role="switch"][aria-label="Resumo parcial"]')?.getAttribute("aria-checked") === "true",
      suggest: document.querySelector('button[role="switch"][aria-label="Sugestões ao vivo"]')?.getAttribute("aria-checked") === "true",
    })`,
  );
}

// Critério 5 da F6.4 (D-134): nas duas bases, Pré-voo respeita live.enabled, live.partial e suggest.enabled salvos sem desfazer toque local.
export default async function flow(cdp, ctx) {
  const enc1 = encodeURIComponent(ctx.token);
  const tab1 = await cdp.openTab(`${ctx.url}/#/preflight?token=${enc1}`, 1100, 680);
  let defaultsState;
  try {
    await waitPreflightReady(cdp, tab1.sessionId);
    defaultsState = await readSwitches(cdp, tab1.sessionId);
  } finally {
    await cdp.closeTab(tab1.targetId);
  }
  if (defaultsState.live !== false || defaultsState.partial !== false || defaultsState.suggest !== true) {
    throw new Error(`Base padrão incorreta: ${JSON.stringify(defaultsState)}`);
  }

  const svc2 = await startSeededService(ctx.distDir, ctx.tmpBase);
  try {
    const patchRes = await fetch(`${svc2.url}/api/settings`, {
      method: "PATCH",
      headers: { Authorization: `Bearer ${svc2.token}`, "Content-Type": "application/json" },
      body: JSON.stringify({ settings: { "live.enabled": "True", "live.partial": "True", "suggest.enabled": "False" } }),
    });
    if (!patchRes.ok) throw new Error(`PATCH /api/settings falhou (${patchRes.status})`);

    const enc2 = encodeURIComponent(svc2.token);
    const tab2 = await cdp.openTab(`${svc2.url}/#/preflight?token=${enc2}`, 1100, 680);
    let savedState;
    let preservedAfterReload;
    try {
      await waitPreflightReady(cdp, tab2.sessionId);
      savedState = await readSwitches(cdp, tab2.sessionId);
      if (savedState.live !== true || savedState.partial !== true || savedState.suggest !== false) {
        throw new Error(`Base com valores salvos incorreta: ${JSON.stringify(savedState)}`);
      }
      // Toque local do usuário não é desfeito por recarga subsequente de `/api/settings` (B2)
      await cdp.evalJs(tab2.sessionId, `document.querySelector('button[role="switch"][aria-label="Legenda ao vivo"]')?.click()`);
      await sleep(100);
      await fetch(`${svc2.url}/api/settings`, {
        method: "PATCH",
        headers: { Authorization: `Bearer ${svc2.token}`, "Content-Type": "application/json" },
        body: JSON.stringify({ settings: { "ui.theme": "dark" } }),
      });
      await sleep(900);
      preservedAfterReload = (await readSwitches(cdp, tab2.sessionId)).live === false;
      if (!preservedAfterReload) throw new Error("Recarga de settings desfez edição manual no Pré-voo");
    } finally {
      await cdp.closeTab(tab2.targetId);
    }
    return { ok: true, default_db: defaultsState, saved_db: savedState, manual_edit_preserved: preservedAfterReload };
  } finally {
    await svc2.stop();
  }
}
