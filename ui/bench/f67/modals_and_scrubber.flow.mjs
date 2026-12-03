// Fluxo F6.7 (Critério 6 e D-153): role="dialog", foco preso (Tab/Shift+Tab) e Esc nos 2 modais; setas no scrubber; botão secundário em "Concluir revisão".
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function waitFor(fn, timeoutMs, label) {
  const deadline = Date.now() + timeoutMs;
  let last;
  while (Date.now() < deadline) {
    last = await fn();
    if (last) return last;
    await sleep(30);
  }
  throw new Error(`Timeout aguardando ${label} (último valor: ${JSON.stringify(last)})`);
}

async function sendKey(cdp, sessionId, key, code, keyCode, modifiers = 0) {
  await cdp.send("Input.dispatchKeyEvent", {
    type: "keyDown", key, code, windowsVirtualKeyCode: keyCode, nativeVirtualKeyCode: keyCode, modifiers,
  }, sessionId);
  await cdp.send("Input.dispatchKeyEvent", {
    type: "keyUp", key, code, windowsVirtualKeyCode: keyCode, nativeVirtualKeyCode: keyCode, modifiers,
  }, sessionId);
  await sleep(25);
}

async function verifyDialogTrapAndEsc(cdp, sessionId, label) {
  const meta = await waitFor(
    () => cdp.evalJs(sessionId, `(() => {
      const dlg = document.querySelector('[role="dialog"]');
      if (!dlg) return null;
      const labelledBy = dlg.getAttribute("aria-labelledby");
      const titleText = labelledBy ? (document.getElementById(labelledBy)?.textContent || "").trim() : "";
      return { modal: dlg.getAttribute("aria-modal"), labelledBy, titleText };
    })()`),
    3000, `modal ${label}`,
  );
  if (meta.modal !== "true" || !meta.labelledBy || !meta.titleText) {
    throw new Error(`Atributos ARIA inválidos em ${label}: ${JSON.stringify(meta)}`);
  }

  for (let i = 0; i < 12; i++) {
    await sendKey(cdp, sessionId, "Tab", "Tab", 9, 0);
    const inside = await cdp.evalJs(sessionId, `Boolean(document.querySelector('[role="dialog"]')?.contains(document.activeElement))`);
    if (!inside) throw new Error(`Foco escapou do modal ${label} no Tab #${i + 1}`);
  }
  for (let i = 0; i < 4; i++) {
    await sendKey(cdp, sessionId, "Tab", "Tab", 9, 8);
    const inside = await cdp.evalJs(sessionId, `Boolean(document.querySelector('[role="dialog"]')?.contains(document.activeElement))`);
    if (!inside) throw new Error(`Foco escapou do modal ${label} no Shift+Tab #${i + 1}`);
  }

  await sendKey(cdp, sessionId, "Escape", "Escape", 27, 0);
  await waitFor(() => cdp.evalJs(sessionId, `!document.querySelector('[role="dialog"]')`), 1500, `fechamento por Esc em ${label}`);
  return meta.titleText;
}

async function testEnrollScrubberAndReview(cdp, ctx) {
  const enc = encodeURIComponent(ctx.token);
  const tab = await cdp.openTab(`${ctx.url}/#/meetings/1?token=${enc}`, 1100, 760);
  let enrollPosts = 0;
  const offNet = cdp.onEvent((m) => {
    if (m.sessionId === tab.sessionId && m.method === "Network.requestWillBeSent") {
      if ((m.params?.request?.url || "").includes("/enroll-range")) enrollPosts += 1;
    }
  });
  try {
    await waitFor(
      () => cdp.evalJs(tab.sessionId, `Boolean(document.querySelector('button[title="Mais ações"]'))`),
      8000,
      "cabeçalho da reunião",
    ).catch(async (err) => {
      const diag = await cdp.evalJs(tab.sessionId, `({ hash: location.hash, text: (document.body.innerText || "").slice(0, 300) })`).catch(() => null);
      throw new Error(`${err.message} | diag=${JSON.stringify(diag)}`);
    });
    await cdp.send("Page.bringToFront", {}, tab.sessionId);

    // 1) EnrollRangeModal: dialog, Tab preso, Esc fecha sem salvar
    await cdp.evalJs(tab.sessionId, `document.querySelector('button[title="Mais ações"]')?.click()`);
    await waitFor(
      () => cdp.evalJs(tab.sessionId, `Array.from(document.querySelectorAll("button")).some((b) => (b.textContent || "").includes("Cadastrar voz de trecho livre"))`),
      2000, "opção Cadastrar voz",
    );
    await cdp.evalJs(tab.sessionId, `Array.from(document.querySelectorAll("button")).find((b) => (b.textContent || "").includes("Cadastrar voz de trecho livre"))?.click()`);
    const enrollTitle = await verifyDialogTrapAndEsc(cdp, tab.sessionId, "EnrollRangeModal");
    if (enrollPosts !== 0) throw new Error(`Esc no EnrollRangeModal enviou ${enrollPosts} POST(s)`);

    // 2) WaveformScrubber: setas direita/esquerda e Home/End movem aria-valuenow
    const maxVal = await waitFor(
      () => cdp.evalJs(tab.sessionId, `Number(document.querySelector('[role="slider"]')?.getAttribute("aria-valuemax") || 0)`),
      3000, "aria-valuemax > 0 no scrubber",
    );
    await cdp.evalJs(tab.sessionId, `document.querySelector('[role="slider"]')?.focus()`);
    await sendKey(cdp, tab.sessionId, "ArrowRight", "ArrowRight", 39, 0);
    const afterRight = await cdp.evalJs(tab.sessionId, `Number(document.querySelector('[role="slider"]')?.getAttribute("aria-valuenow") || 0)`);
    if (afterRight <= 0) throw new Error(`ArrowRight no scrubber não avançou (aria-valuenow=${afterRight}, max=${maxVal})`);
    await sendKey(cdp, tab.sessionId, "ArrowLeft", "ArrowLeft", 37, 0);
    const afterLeft = await cdp.evalJs(tab.sessionId, `Number(document.querySelector('[role="slider"]')?.getAttribute("aria-valuenow") || 0)`);
    if (afterLeft >= afterRight) throw new Error(`ArrowLeft no scrubber não recuou (antes=${afterRight}, depois=${afterLeft})`);
    await sendKey(cdp, tab.sessionId, "End", "End", 35, 0);
    const afterEnd = await cdp.evalJs(tab.sessionId, `Number(document.querySelector('[role="slider"]')?.getAttribute("aria-valuenow") || 0)`);
    await sendKey(cdp, tab.sessionId, "Home", "Home", 36, 0);
    const afterHome = await cdp.evalJs(tab.sessionId, `Number(document.querySelector('[role="slider"]')?.getAttribute("aria-valuenow") || 0)`);
    if (afterEnd !== maxVal || afterHome !== 0) throw new Error(`End/Home no scrubber falhou: end=${afterEnd}/${maxVal}, home=${afterHome}`);

    // 3) Revisão: "Concluir revisão" não é mais botão primário (D-153)
    let finishIsSecondary = null;
    const hasReviewBtn = await cdp.evalJs(tab.sessionId, `Array.from(document.querySelectorAll("button")).some((b) => (b.textContent || "").includes("Revisar vozes"))`);
    if (hasReviewBtn) {
      await cdp.evalJs(tab.sessionId, `Array.from(document.querySelectorAll("button")).find((b) => (b.textContent || "").includes("Revisar vozes"))?.click()`);
      finishIsSecondary = await waitFor(
        () => cdp.evalJs(tab.sessionId, `(() => {
          const btn = Array.from(document.querySelectorAll("button")).find((b) => (b.textContent || "").includes("Concluir revisão"));
          if (!btn) return null;
          return !btn.className.includes("bg-[var(--accent)]");
        })()`),
        2000, "botão Concluir revisão secundário",
      );
    }

    return { enroll_title: enrollTitle, scrubber: { maxVal, afterRight, afterLeft, afterEnd, afterHome }, finish_is_secondary: finishIsSecondary };
  } finally {
    offNet();
    await cdp.closeTab(tab.targetId);
  }
}

async function testSplitProfileModal(cdp, ctx) {
  const enc = encodeURIComponent(ctx.token);
  const tab = await cdp.openTab(`${ctx.url}/#/people?token=${enc}`, 1100, 760);
  let splitPosts = 0;
  await cdp.send("Fetch.enable", { patterns: [{ urlPattern: "*api/people*" }] }, tab.sessionId);
  const off = cdp.onEvent((m) => {
    if (m.sessionId !== tab.sessionId || m.method !== "Fetch.requestPaused") return;
    const { requestId, request } = m.params;
    const url = request?.url || "";
    if (request?.method === "POST" && url.includes("/split")) {
      splitPosts += 1;
      void cdp.send("Fetch.continueRequest", { requestId }, tab.sessionId).catch(() => {});
      return;
    }
    if (request?.method === "GET" && /\/api\/people(\?|$)/.test(url)) {
      const body = {
        people: [
          { id: 1, name: "Ana Lima", role: "PM", company: "Acme", email: "", is_me: false, meetings_count: 2, samples_count: 2 },
          { id: 2, name: "Bruno Reis", role: "Eng", company: "Acme", email: "", is_me: true, meetings_count: 2, samples_count: 1 },
        ],
      };
      void cdp.send("Fetch.fulfillRequest", {
        requestId, responseCode: 200,
        responseHeaders: [{ name: "Content-Type", value: "application/json" }],
        body: Buffer.from(JSON.stringify(body), "utf-8").toString("base64"),
      }, tab.sessionId).catch(() => {});
      return;
    }
    if (request?.method === "GET" && /\/api\/people\/1\/samples/.test(url)) {
      const body = {
        samples: [
          { id: 101, meeting_id: 1, meeting_title: "Reunião 1", source: "confirmado", play: null },
          { id: 102, meeting_id: 1, meeting_title: "Reunião 1", source: "manual", play: null },
        ],
        suggested_groups: [],
      };
      void cdp.send("Fetch.fulfillRequest", {
        requestId, responseCode: 200,
        responseHeaders: [{ name: "Content-Type", value: "application/json" }],
        body: Buffer.from(JSON.stringify(body), "utf-8").toString("base64"),
      }, tab.sessionId).catch(() => {});
      return;
    }
    void cdp.send("Fetch.continueRequest", { requestId }, tab.sessionId).catch(() => {});
  });
  try {
    // Recarrega para passar pelo interceptor de /api/people
    await cdp.send("Page.reload", {}, tab.sessionId);
    await waitFor(() => cdp.evalJs(tab.sessionId, `Boolean(document.querySelector('button[title="Separar perfil de voz"]'))`), 5000, "botão Separar perfil de voz");
    await cdp.send("Page.bringToFront", {}, tab.sessionId);
    await cdp.evalJs(tab.sessionId, `document.querySelector('button[title="Separar perfil de voz"]')?.click()`);
    const splitTitle = await verifyDialogTrapAndEsc(cdp, tab.sessionId, "SplitProfileModal");
    if (splitPosts !== 0) throw new Error(`Esc no SplitProfileModal enviou ${splitPosts} POST(s)`);
    return { split_title: splitTitle, split_posts_after_esc: splitPosts };
  } finally {
    off();
    await cdp.send("Fetch.disable", {}, tab.sessionId).catch(() => {});
    await cdp.closeTab(tab.targetId);
  }
}

export default async function run(cdp, ctx) {
  const part1 = await testEnrollScrubberAndReview(cdp, ctx);
  const part2 = await testSplitProfileModal(cdp, ctx);
  return { ok: true, ...part1, ...part2 };
}
