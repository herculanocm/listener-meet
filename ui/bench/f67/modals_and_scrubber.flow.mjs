// Fluxo F6.7 (Critério 6, D-153 e regressão B2): role="dialog", foco preso (Tab/Shift+Tab), sem roubo de foco em re-render do pai, Esc fecha, setas no scrubber e "Concluir revisão" secundário.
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
  const base = { key, code, windowsVirtualKeyCode: keyCode, nativeVirtualKeyCode: keyCode, modifiers };
  await cdp.send("Input.dispatchKeyEvent", { type: "keyDown", ...base }, sessionId);
  await cdp.send("Input.dispatchKeyEvent", { type: "keyUp", ...base }, sessionId);
  await sleep(25);
}

async function verifyDialogTrapAndEsc(cdp, sessionId, label, whileOpenFn) {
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
  if (whileOpenFn) await whileOpenFn();
  for (let i = 0; i < 12; i++) {
    await sendKey(cdp, sessionId, "Tab", "Tab", 9, 0);
    if (!(await cdp.evalJs(sessionId, `Boolean(document.querySelector('[role="dialog"]')?.contains(document.activeElement))`))) {
      throw new Error(`Foco escapou do modal ${label} no Tab #${i + 1}`);
    }
  }
  for (let i = 0; i < 4; i++) {
    await sendKey(cdp, sessionId, "Tab", "Tab", 9, 8);
    if (!(await cdp.evalJs(sessionId, `Boolean(document.querySelector('[role="dialog"]')?.contains(document.activeElement))`))) {
      throw new Error(`Foco escapou do modal ${label} no Shift+Tab #${i + 1}`);
    }
  }
  await sendKey(cdp, sessionId, "Escape", "Escape", 27, 0);
  await waitFor(() => cdp.evalJs(sessionId, `!document.querySelector('[role="dialog"]')`), 1500, `fechamento por Esc em ${label}`);
  return meta.titleText;
}

async function assertFocusSurvivesParentRerender(cdp, sessionId, ctx) {
  await cdp.evalJs(sessionId, `document.querySelector('[role="dialog"] input[type="number"]')?.focus()`);
  const before = await cdp.evalJs(sessionId, `document.activeElement?.tagName`);
  const orig = await (await fetch(`${ctx.url}/api/meetings/1`, { headers: { Authorization: `Bearer ${ctx.token}` } })).json();
  await fetch(`${ctx.url}/api/meetings/1`, {
    method: "PATCH",
    headers: { Authorization: `Bearer ${ctx.token}`, "Content-Type": "application/json" },
    body: JSON.stringify({ title: `${orig.title} ` }),
  });
  await sleep(350);
  const after = await cdp.evalJs(sessionId, `document.activeElement?.tagName`);
  await fetch(`${ctx.url}/api/meetings/1`, {
    method: "PATCH",
    headers: { Authorization: `Bearer ${ctx.token}`, "Content-Type": "application/json" },
    body: JSON.stringify({ title: orig.title }),
  });
  if (before !== "INPUT" || after !== "INPUT") {
    throw new Error(`Foco roubado em re-render do pai (B2): antes=${before}, depois=${after}`);
  }
}

async function verifyScrubberKeys(cdp, sessionId) {
  const maxVal = await waitFor(
    () => cdp.evalJs(sessionId, `Number(document.querySelector('[role="slider"]')?.getAttribute("aria-valuemax") || 0)`),
    3000, "aria-valuemax > 0 no scrubber",
  );
  const readVal = () => cdp.evalJs(sessionId, `Number(document.querySelector('[role="slider"]')?.getAttribute("aria-valuenow") || 0)`);
  await cdp.evalJs(sessionId, `document.querySelector('[role="slider"]')?.focus()`);
  await sendKey(cdp, sessionId, "ArrowRight", "ArrowRight", 39, 0);
  const afterRight = await readVal();
  await sendKey(cdp, sessionId, "ArrowLeft", "ArrowLeft", 37, 0);
  const afterLeft = await readVal();
  await sendKey(cdp, sessionId, "End", "End", 35, 0);
  const afterEnd = await readVal();
  await sendKey(cdp, sessionId, "Home", "Home", 36, 0);
  const afterHome = await readVal();
  if (afterRight <= 0 || afterLeft >= afterRight || afterEnd !== maxVal || afterHome !== 0) {
    throw new Error(`Teclado no scrubber falhou: ${JSON.stringify({ maxVal, afterRight, afterLeft, afterEnd, afterHome })}`);
  }
  return { maxVal, afterRight, afterLeft, afterEnd, afterHome };
}

async function verifyReviewSecondaryButton(cdp, sessionId) {
  const hasBtn = await cdp.evalJs(sessionId, `Array.from(document.querySelectorAll("button")).some((b) => (b.textContent || "").includes("Revisar vozes"))`);
  if (!hasBtn) return null;
  await cdp.evalJs(sessionId, `Array.from(document.querySelectorAll("button")).find((b) => (b.textContent || "").includes("Revisar vozes"))?.click()`);
  return await waitFor(
    () => cdp.evalJs(sessionId, `(() => {
      const btn = Array.from(document.querySelectorAll("button")).find((b) => (b.textContent || "").includes("Concluir revisão"));
      return btn ? !btn.className.includes("bg-[var(--accent)]") : null;
    })()`),
    2000, "botão Concluir revisão secundário",
  );
}

async function testEnrollScrubberAndReview(cdp, ctx) {
  const tab = await cdp.openTab(`${ctx.url}/#/meetings/1?token=${encodeURIComponent(ctx.token)}`, 1100, 760);
  let enrollPosts = 0;
  const offNet = cdp.onEvent((m) => {
    if (m.sessionId === tab.sessionId && m.method === "Network.requestWillBeSent" && (m.params?.request?.url || "").includes("/enroll-range")) enrollPosts += 1;
  });
  try {
    await waitFor(() => cdp.evalJs(tab.sessionId, `Boolean(document.querySelector('button[title="Mais ações"]'))`), 8000, "cabeçalho da reunião");
    await cdp.send("Page.bringToFront", {}, tab.sessionId);
    await cdp.evalJs(tab.sessionId, `document.querySelector('button[title="Mais ações"]')?.click()`);
    await waitFor(() => cdp.evalJs(tab.sessionId, `Array.from(document.querySelectorAll("button")).some((b) => (b.textContent || "").includes("Cadastrar voz de trecho livre"))`), 2000, "opção Cadastrar voz");
    await cdp.evalJs(tab.sessionId, `Array.from(document.querySelectorAll("button")).find((b) => (b.textContent || "").includes("Cadastrar voz de trecho livre"))?.click()`);
    const enrollTitle = await verifyDialogTrapAndEsc(cdp, tab.sessionId, "EnrollRangeModal", () => assertFocusSurvivesParentRerender(cdp, tab.sessionId, ctx));
    if (enrollPosts !== 0) throw new Error(`Esc no EnrollRangeModal enviou ${enrollPosts} POST(s)`);
    const scrubber = await verifyScrubberKeys(cdp, tab.sessionId);
    const finishIsSecondary = await verifyReviewSecondaryButton(cdp, tab.sessionId);
    return { enroll_title: enrollTitle, focus_preserved_on_rerender: true, scrubber, finish_is_secondary: finishIsSecondary };
  } finally {
    offNet();
    await cdp.closeTab(tab.targetId);
  }
}

function attachPeopleMocks(cdp, sessionId) {
  let splitPosts = 0;
  const fulfillJson = (requestId, obj) => cdp.send("Fetch.fulfillRequest", {
    requestId, responseCode: 200, responseHeaders: [{ name: "Content-Type", value: "application/json" }],
    body: Buffer.from(JSON.stringify(obj), "utf-8").toString("base64"),
  }, sessionId).catch(() => {});
  const off = cdp.onEvent((m) => {
    if (m.sessionId !== sessionId || m.method !== "Fetch.requestPaused") return;
    const { requestId, request } = m.params;
    const url = request?.url || "";
    if (request?.method === "POST" && url.includes("/split")) { splitPosts += 1; void cdp.send("Fetch.continueRequest", { requestId }, sessionId).catch(() => {}); return; }
    if (request?.method === "GET" && /\/api\/people(\?|$)/.test(url)) {
      void fulfillJson(requestId, { people: [{ id: 1, name: "Ana Lima", role: "PM", company: "Acme", email: "", is_me: false, meetings_count: 2, samples_count: 2 }, { id: 2, name: "Bruno Reis", role: "Eng", company: "Acme", email: "", is_me: true, meetings_count: 2, samples_count: 1 }] });
      return;
    }
    if (request?.method === "GET" && /\/api\/people\/1\/samples/.test(url)) {
      void fulfillJson(requestId, { samples: [{ id: 101, meeting_id: 1, meeting_title: "Reunião 1", source: "confirmado", play: null }, { id: 102, meeting_id: 1, meeting_title: "Reunião 1", source: "manual", play: null }], suggested_groups: [] });
      return;
    }
    void cdp.send("Fetch.continueRequest", { requestId }, sessionId).catch(() => {});
  });
  return { getPosts: () => splitPosts, off };
}

async function testSplitProfileModal(cdp, ctx) {
  const tab = await cdp.openTab(`${ctx.url}/#/people?token=${encodeURIComponent(ctx.token)}`, 1100, 760);
  await cdp.send("Fetch.enable", { patterns: [{ urlPattern: "*api/people*" }] }, tab.sessionId);
  const mock = attachPeopleMocks(cdp, tab.sessionId);
  try {
    await cdp.send("Page.reload", {}, tab.sessionId);
    await waitFor(() => cdp.evalJs(tab.sessionId, `Boolean(document.querySelector('button[title="Separar perfil de voz"]'))`), 5000, "botão Separar perfil de voz");
    await cdp.send("Page.bringToFront", {}, tab.sessionId);
    await cdp.evalJs(tab.sessionId, `document.querySelector('button[title="Separar perfil de voz"]')?.click()`);
    const splitTitle = await verifyDialogTrapAndEsc(cdp, tab.sessionId, "SplitProfileModal");
    if (mock.getPosts() !== 0) throw new Error(`Esc no SplitProfileModal enviou ${mock.getPosts()} POST(s)`);
    return { split_title: splitTitle, split_posts_after_esc: mock.getPosts() };
  } finally {
    mock.off();
    await cdp.send("Fetch.disable", {}, tab.sessionId).catch(() => {});
    await cdp.closeTab(tab.targetId);
  }
}

export default async function run(cdp, ctx) {
  return { ok: true, ...(await testEnrollScrubberAndReview(cdp, ctx)), ...(await testSplitProfileModal(cdp, ctx)) };
}
