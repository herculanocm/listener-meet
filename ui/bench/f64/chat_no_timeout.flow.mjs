import { startSeededService } from "../../scripts/probe_cdp.mjs";

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function waitUntil(fn, timeoutMs, label) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const val = await fn();
    if (val) return val;
    await sleep(120);
  }
  throw new Error(`Timeout aguardando: ${label}`);
}

async function activateFakeProvider(svc) {
  const res = await fetch(`${svc.url}/api/providers/gemini`, {
    method: "PUT",
    headers: { Authorization: `Bearer ${svc.token}`, "Content-Type": "application/json" },
    body: JSON.stringify({
      api_key: "AIzaSy-f64-fake-probe-key-00001",
      fast_model: "fake-fast",
      strong_model: "fake-strong",
      is_active_llm: true,
    }),
  });
  if (!res.ok) throw new Error(`Falha ao ativar provedor fake (${res.status}): ${await res.text()}`);
}

async function openChatAndSend(cdp, sessionId, question) {
  await waitUntil(
    () => cdp.evalJs(sessionId, `Array.from(document.querySelectorAll("button")).some((b) => b.textContent?.trim() === "Chat")`),
    10_000,
    "aba Chat da reunião",
  );
  await cdp.evalJs(sessionId, `Array.from(document.querySelectorAll("button")).find((b) => b.textContent?.trim() === "Chat")?.click()`);
  await waitUntil(
    () => cdp.evalJs(sessionId, `Boolean(document.querySelector('input[placeholder="Pergunte sobre esta reunião…"]'))`),
    5_000,
    "campo de pergunta do Chat",
  );
  const t0 = Date.now();
  await cdp.evalJs(
    sessionId,
    `(() => {
      const inp = document.querySelector('input[placeholder="Pergunte sobre esta reunião…"]');
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set;
      setter.call(inp, ${JSON.stringify(question)});
      inp.dispatchEvent(new Event("input", { bubbles: true }));
    })()`,
  );
  await sleep(80);
  await cdp.evalJs(sessionId, `document.querySelector('input[placeholder="Pergunte sobre esta reunião…"]')?.parentElement?.querySelector("button")?.click()`);
  return t0;
}

async function waitChatReply(cdp, sessionId) {
  return await waitUntil(
    () =>
      cdp.evalJs(
        sessionId,
        `(() => {
          const inp = document.querySelector('input[placeholder="Pergunte sobre esta reunião…"]');
          const alerts = Array.from(document.querySelectorAll('[role="alert"]')).map((el) => el.textContent?.trim() || "").filter(Boolean);
          const hasTimeoutErr = /Tempo limite|Erro ao enviar/i.test(document.body.innerText || "");
          const replies = Array.from(document.querySelectorAll("aside .max-w-\\\\[72ch\\\\]")).map((el) => el.textContent?.trim() || "");
          if (alerts.length > 0 || hasTimeoutErr) return { done: true, alerts, hasTimeoutErr, replies };
          if (replies.length >= 2 && inp && inp.value === "") return { done: true, alerts: [], hasTimeoutErr: false, replies };
          return null;
        })()`,
      ),
    35_000,
    "resposta do chat após atraso de 20 s",
  );
}

// Critério 1 da F6.4: chat (POST sem prazo) com LLM fake atrasada em 20 s termina com resposta e 0 erros na tela.
export default async function flow(cdp, ctx) {
  const slowSvc = await startSeededService(ctx.distDir, ctx.tmpBase, { LISTENER_LLM_FAKE_DELAY_S: "20" });
  try {
    await activateFakeProvider(slowSvc);
    const enc = encodeURIComponent(slowSvc.token);
    const tab = await cdp.openTab(`${slowSvc.url}/#/meetings/1?token=${enc}`, 1280, 800);
    try {
      const t0 = await openChatAndSend(cdp, tab.sessionId, "Qual foi o prazo acordado?");
      const done = await waitChatReply(cdp, tab.sessionId);
      const elapsedMs = Date.now() - t0;
      const errCount = done.alerts.length + (done.hasTimeoutErr ? 1 : 0);
      if (errCount > 0) throw new Error(`Erro exibido no chat lento: ${JSON.stringify(done)}`);
      if (elapsedMs < 19_500) throw new Error(`Chat terminou rápido demais (${elapsedMs} ms; esperado >= 19500 ms)`);
      const replyText = done.replies[done.replies.length - 1] || "";
      if (!replyText) throw new Error("Resposta do assistente vazia");
      return { ok: true, elapsed_ms: elapsedMs, assistant_reply_len: replyText.length, errors_on_screen: errCount };
    } finally {
      await cdp.closeTab(tab.targetId);
    }
  } finally {
    await slowSvc.stop();
  }
}
