// F6.27. Serviço e banco temporários. A sonda intercepta só o download local e a reprodução física.
const panel = 'document.querySelector("[data-testid=minutes-checks]")';
const dialog = 'document.querySelector("[data-testid=minutes-export-review]")';
const row = (kind) => `${panel}.querySelector("[data-check=${kind}]")`;

function page(cdp, tab) {
  const js = (code) => cdp.evalJs(tab.sessionId, code);
  async function wait(code) {
    for (let attempt = 0; attempt < 150; attempt++) {
      if (await js(code)) return;
      await new Promise((resolve) => setTimeout(resolve, 40));
    }
    throw new Error("Estado não atingido em " + code);
  }
  const click = (title, root = "document") => js(
    `Array.from(${root}.querySelectorAll("button")).find(b => b.textContent.trim() === "${title}").click()`,
  );
  async function preview() {
    await click("Exportar");
    await wait('document.body.innerText.includes("Apenas ata")');
    await click("Apenas ata (.md)");
    await wait(`!!${dialog}`);
  }
  return { js, wait, click, preview };
}

async function inspect({ js, wait, click, preview }) {
  await preview();
  await click("Cancelar", dialog);
  await wait(`!${dialog}`);
  await preview();
  await click("Revisar na ata", dialog);
  await wait(`${panel}?.querySelector("details")?.open`);
  for (const kind of ["identity", "date", "owner", "evidence", "contradiction"]) await wait(`!!${row(kind)}`);
  if (await js(`${row("evidence")}.querySelector("blockquote") !== null`)) throw new Error("Evidência fabricada");
  await js('HTMLMediaElement.prototype.play = function() { window.__clip = new URL(this.src).searchParams.get("t0_ms"); return Promise.resolve(); }');
  await js(`${row("identity")}.querySelector("button").click()`);
  await wait('window.__clip === "10000"');
  await click("Corrigir", row("date"));
  await wait('document.activeElement?.closest("[data-item-key]")?.dataset.itemKey.startsWith("actions:")');
  await click("Cancelar");
  await wait(`!!${panel}`);
  if (await js("window.__writes.length")) throw new Error("Cancelar alterou a reunião");
}

async function review({ js, wait, click }) {
  await js(`${panel}.querySelector("details").open = true`);
  await click("Confirmar manualmente", row("evidence"));
  await wait(`${panel}?.textContent.includes("Confirmado manualmente")`);
  await click("Revisar voz", row("identity"));
  await wait('!!document.querySelector(\'[title="Fechar painel de revisão (Esc)"]\')');
}

export default async function run(cdp, ctx) {
  const times = [];
  let edits = 0;
  for (let mid = 2; mid <= 11; mid++) {
    const tab = await cdp.openTab(`${ctx.url}/#/meetings/${mid}?token=${encodeURIComponent(ctx.token)}`, 1100, 760);
    const p = page(cdp, tab);
    try {
      await p.wait(`!!${panel}`);
      await p.js(`window.__writes = []; const original = window.fetch;
        window.fetch = (url, init) => {
          if (["POST", "PUT", "PATCH"].includes(init?.method) && String(url).includes("/api/meetings/")) window.__writes.push(String(url));
          return original(url, init);
        };
        HTMLAnchorElement.prototype.click = function() { window.__file = this.download; };`);
      if (mid === 2) await inspect(p);
      const start = performance.now();
      await p.preview();
      await p.click("Exportar mesmo assim", dialog);
      await p.wait('window.__file?.endsWith(".md")');
      times.push(Math.round(performance.now() - start));
      const writes = await p.js("window.__writes");
      if (writes.filter((u) => u.endsWith("/export")).length !== 1) throw new Error("Exportação ausente ou repetida");
      edits += writes.filter((u) => !u.endsWith("/export")).length;
      if (mid === 2) await review(p);
    } finally { await cdp.closeTab(tab.targetId); }
  }
  if (edits) throw new Error("Escritas extras ao exportar");
  return { ok: true, automated_export_ms: times, export_edits: edits, cancel_writes: 0, alerts: 5 };
}
