// F6.26. Banco temporário. O retrato histórico abre localmente e só o botão SQL consulta a base atual.
const summaries = 'document.querySelectorAll("[data-testid=ask-coverage]")';
const details = 'document.querySelectorAll("[data-testid=ask-coverage-details]")';

async function checkSaved(js) {
  for (let i = 0; i < 150 && !await js(`${summaries}.length === 3`); i++) {
    await new Promise((resolve) => setTimeout(resolve, 60));
  }
  const texts = await js(`Array.from(${summaries}, el => el.innerText)`);
  if (texts.length !== 3 || !["SQL", "SQL · Busca híbrida", "Busca só por palavras"].every((s, i) => texts[i].includes(s))) {
    throw new Error("Modo de busca divergente");
  }
  if (!texts.every((t) => t.includes("3 reuniões no recorte · 1 citada") && t.includes("1 sem transcrição") && t.includes("Cobertura parcial"))) {
    throw new Error("Resumo incompleto");
  }
  if (!texts[1].includes("1 com texto e sem vetores") || !texts[2].includes("Busca por sentido indisponível")) {
    throw new Error("Lacunas da busca ausentes");
  }
  if (!await js('document.body.innerText.includes("Cobertura não registrada para esta resposta.")')) {
    throw new Error("Histórico antigo sem indicação");
  }
  return texts;
}

export default async function run(cdp, ctx) {
  const url = `${ctx.url}/#/ask?token=${encodeURIComponent(ctx.token)}`;
  const tab = await cdp.openTab(url, 700, 800);
  const js = (code) => cdp.evalJs(tab.sessionId, code);
  try {
    const initial = await checkSaved(js);
    await js(`window.__askPosts = []; const original = window.fetch;
      window.fetch = (url, init) => {
        if (init?.method === "POST" && String(url).includes("/api/ask/")) window.__askPosts.push(String(url));
        return original(url, init);
      };`);
    await js(`${details}.forEach(el => el.querySelector("summary").click())`);
    const correct = await js(`Array.from(${details}).every(el => el.open && el.innerText.includes("modelo-simulado")
      && Array.from(el.querySelectorAll("dd"), n => n.innerText).join(",") === "3,2,2,1,1,1")`);
    if (!correct || await js("window.__askPosts.length")) throw new Error("Ver dados alterou ou recalculou o histórico");
    await js(`${details}[1].querySelector("button").click()`);
    const result = `${details}[1].querySelector("td")?.innerText === "3"`;
    for (let i = 0; i < 100 && !await js(result); i++) await new Promise((resolve) => setTimeout(resolve, 60));
    if (!await js(`${result} && window.__askPosts.length === 1`)) throw new Error("A repetição do SQL perdeu o filtro");
    const second = await cdp.openTab(url, 640, 480);
    try {
      const reopened = await checkSaved((code) => cdp.evalJs(second.sessionId, code));
      if (JSON.stringify(reopened) !== JSON.stringify(initial)) throw new Error("O histórico mudou ao reabrir");
    } finally {
      await cdp.closeTab(second.targetId);
    }
    return { ok: true, modes: 3, legacy: true, posts_to_read_coverage: 0, filtered_sql_count: 3, reopened: true };
  } finally {
    await cdp.closeTab(tab.targetId);
  }
}
