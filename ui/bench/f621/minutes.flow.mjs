// F6.21. Duas janelas reais sobre a mesma reunião da base temporária da sonda.
export default async function run(cdp, ctx) {
  const tabs = [];
  const evaluate = (tab, js) => cdp.evalJs(tabs[tab].sessionId, js);
  const click = (tab, label) => evaluate(tab,
    `Array.from(document.querySelectorAll("button")).find(b => b.textContent.trim() === ${JSON.stringify(label)})?.click()`);
  async function wait(tab, js) {
    for (let i = 0; i < 100; i++) {
      if (await evaluate(tab, js)) return;
      await new Promise((resolve) => setTimeout(resolve, 50));
    }
    throw new Error("Estado da ata não atingido na janela " + tab + " em " + js);
  }
  try {
    for (const i of [0, 1]) {
      tabs.push(await cdp.openTab(`${ctx.url}/#/meetings/1?token=${encodeURIComponent(ctx.token)}`, 1100, 760));
      await wait(i, 'Array.from(document.querySelectorAll("button")).some(b => b.textContent.trim() === "Editar")');
      await click(i, "Editar");
      await wait(i, '!!document.querySelector("textarea")');
      await evaluate(i, `(() => {
        const el = document.querySelector("textarea");
        Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value").set.call(el, "Texto ${i}");
        el.dispatchEvent(new Event("input", { bubbles: true }));
      })()`);
    }
    await click(1, "Revisar itens da ata");
    await wait(1, '!!document.querySelector("[data-testid=minutes-owner]")');
    await evaluate(1, `(() => {
      const el = document.querySelector("[data-testid=minutes-owner]");
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(el, "Equipe");
      el.dispatchEvent(new Event("input", { bubbles: true }));
      el.closest("fieldset").querySelector("input[type=checkbox]").click();
    })()`);
    await click(0, "Salvar ata");
    await wait(0, 'document.body.innerText.includes("Itens pendentes")');
    await click(1, "Salvar ata");
    await wait(1, 'document.querySelector("[data-testid=minutes-conflict]")?.innerText.includes("Texto 0")');
    await wait(1, 'document.querySelector("textarea")?.value === "Texto 1"');
    await click(1, "Manter meu texto e revisar os itens da versão atual");
    await wait(1, '!document.querySelector("[data-testid=minutes-conflict]") && document.querySelector("textarea")?.value === "Texto 1"');
    await wait(1, 'document.querySelector("[data-testid=minutes-owner]")?.value === "Equipe" && !document.querySelector("fieldset input[type=checkbox]").checked');
    return { ok: true, windows: tabs.length };
  } finally {
    for (const tab of tabs) await cdp.closeTab(tab.targetId);
  }
}
