// Fluxo CDP da F6.18 (U-234 a U-236): Integrações, importação de contatos e Agenda de hoje no Pré-voo
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function waitFor(fn, timeoutMs = 6000, label = "condição") {
  const end = Date.now() + timeoutMs;
  while (Date.now() < end) {
    const val = await fn();
    if (val) return val;
    await sleep(60);
  }
  throw new Error(`Timeout aguardando ${label}`);
}

function makeDevicesPayload(suggestedTitle) {
  return JSON.stringify({
    mics: [{ id: "mic-1", name: "Mic Teste", channels: 1, sample_rate: 16000, is_default: true }],
    outputs: [{ id: "out-1", name: "Fone Teste", is_default: true }],
    apps: [
      { pid: 4242, exe: "ms-teams.exe", title: `${suggestedTitle} | Microsoft Teams`, suggested_title: suggestedTitle, is_meeting: true, level: 0.42 },
    ],
    monitors: [{ key: "mon-1", label: "Monitor 1", width: 1920, height: 1080, primary: true }],
  });
}

function makeCalendarPayload(titleA, titleB) {
  const now = Date.parse("2026-12-26T14:37:00-03:00");
  const iso = (ms) => new Date(ms).toISOString();
  const evA = {
    title: titleA,
    start_at: iso(now - 7 * 60_000),
    end_at: iso(now + 25 * 60_000),
    source: "ics",
    is_online: true,
    attendees_count: 2,
    participants_text: "Carla Teste, Bruno Novo",
    expected_people_ids: [42],
  };
  const evB = {
    title: titleB,
    start_at: iso(now + 60 * 60_000),
    end_at: iso(now + 90 * 60_000),
    source: "ics",
    is_online: true,
    attendees_count: 0,
    participants_text: "",
    expected_people_ids: [],
  };
  return JSON.stringify({ enabled: true, events: [evA, evB], active_event: evA, sources: ["ics"], errors: {} });
}

async function testSettingsIntegrations(cdp, ctx) {
  const tab = await cdp.openTab(`${ctx.url}/#/settings?token=${encodeURIComponent(ctx.token)}`, 1200, 820);
  try {
    await waitFor(() => cdp.evalJs(tab.sessionId, `Boolean(Array.from(document.querySelectorAll('button')).find((b) => b.textContent?.includes('Integrações')))`), 6000, "item Integrações na barra lateral");
    await cdp.evalJs(tab.sessionId, `Array.from(document.querySelectorAll('button')).find((b) => b.textContent?.includes('Integrações')).click()`);
    await waitFor(() => cdp.evalJs(tab.sessionId, `Boolean(document.querySelector('[data-testid="settings-integrations-section"]'))`), 4000, "seção Integrações");
    const cardsOk = await cdp.evalJs(tab.sessionId, `Boolean(
      document.querySelector('[data-testid="integrations-card-m365"]')
      && document.querySelector('[data-testid="integrations-card-ics"]')
      && document.querySelector('[data-testid="integrations-card-local"]')
    )`);
    if (!cardsOk) throw new Error("Um ou mais cartões de Integrações ausentes (U-234)");
    return { settings_cards_ok: true };
  } finally {
    await cdp.closeTab(tab.targetId);
  }
}

async function testPeopleSyncModal(cdp, ctx) {
  const seed = await fetch(`${ctx.url}/api/people`, {
    method: "POST",
    headers: { Authorization: `Bearer ${ctx.token}`, "Content-Type": "application/json" },
    body: JSON.stringify({ name: "Carla Teste", email: "carla@acme.com", role: "" }),
  });
  if (!seed.ok) throw new Error(`Falha ao criar pessoa seed: HTTP ${seed.status}`);

  const tab = await cdp.openTab(`${ctx.url}/#/people?token=${encodeURIComponent(ctx.token)}`, 1200, 820);
  try {
    await waitFor(() => cdp.evalJs(tab.sessionId, `Boolean(document.querySelector('[data-testid="contacts-sync-open-btn"]'))`), 6000, "botão Importar / Sincronizar");
    await cdp.evalJs(tab.sessionId, `document.querySelector('[data-testid="contacts-sync-open-btn"]').click()`);
    await waitFor(() => cdp.evalJs(tab.sessionId, `Boolean(document.querySelector('[data-testid="contacts-sync-modal"]'))`), 3000, "modal de sincronização");

    const csv = "Display Name,Email Address,Job Title,Company\nCarla Teste,carla@acme.com,Gerente de Produto,Acme\nBruno Novo,bruno@acme.com,Arquiteto,Acme\n";
    await cdp.evalJs(tab.sessionId, `(() => {
      const sel = document.querySelector('[data-testid="contacts-sync-mode-select"]');
      sel.value = 'all';
      sel.dispatchEvent(new Event('change', { bubbles: true }));
      const inp = document.querySelector('[data-testid="contacts-sync-file-input"]');
      const dt = new DataTransfer();
      dt.items.add(new File([${JSON.stringify(csv)}], 'contatos.csv', { type: 'text/csv' }));
      inp.files = dt.files;
      inp.dispatchEvent(new Event('change', { bubbles: true }));
    })()`);

    await sleep(150);
    await cdp.evalJs(tab.sessionId, `document.querySelector('[data-testid="contacts-sync-preview-btn"]').click()`);
    await waitFor(() => cdp.evalJs(tab.sessionId, `(() => {
      const txt = document.querySelector('[data-testid="contacts-sync-preview"]')?.textContent || '';
      return txt.includes('1 atualizado(s)') && txt.includes('1 novo(s)');
    })()`), 5000, "prévia 1 atualizado + 1 novo");

    await cdp.evalJs(tab.sessionId, `document.querySelector('[data-testid="contacts-sync-apply-btn"]').click()`);
    await waitFor(() => cdp.evalJs(tab.sessionId, `!document.querySelector('[data-testid="contacts-sync-modal"]')`), 5000, "fechamento do modal após aplicar");

    const peopleRes = await fetch(`${ctx.url}/api/people`, { headers: { Authorization: `Bearer ${ctx.token}` } });
    const peopleJson = await peopleRes.json();
    const list = peopleJson.people || peopleJson.items || peopleJson;
    const carla = list.find((p) => p.email === "carla@acme.com");
    const bruno = list.find((p) => p.email === "bruno@acme.com");
    if (!carla || carla.role !== "Gerente de Produto" || !bruno) {
      throw new Error(`Persistência pós-sync inesperada: ${JSON.stringify({ carla, bruno })}`);
    }
    return { people_sync_ok: true };
  } finally {
    await cdp.closeTab(tab.targetId);
  }
}

async function checkTeamsSuggestion(cdp, session, state, checkStart) {
  const title = () => cdp.evalJs(session, `document.querySelector('input[placeholder*="Alinhamento semanal"]').value`);
  await cdp.evalJs(session, `new BroadcastChannel("listener-events").postMessage({
    name: "hotkey.action", data: { action: "start", source_exe: "ms-teams.exe", source_label: "Teams" }
  })`);
  await waitFor(async () => await title() === state.winTitle, 4000, "Teams sem evento correspondente");
  const unmatched = await checkStart([]);
  if (unmatched.title !== state.winTitle || unmatched.participants) throw new Error("Associação indevida com a agenda");
  state.calTitleA = "Janela Teams Secundária";
  const expected = state.calTitleA + " — 26/12/2026 14:30";
  await cdp.evalJs(session, `document.querySelector('[data-testid="preflight-calendar-refresh"]').click()`);
  await waitFor(async () => await title() === expected, 4000, "início agendado em horário local");
  const sent = await checkStart([42]);
  if (sent.title !== expected || sent.source_pid !== 4242) throw new Error("Título ou PID incorreto ao iniciar");
  await cdp.evalJs(session, `document.querySelector('[data-testid="preflight-calendar-event-1"]').click()`);
  await waitFor(async () => await title() === state.calTitleB + " — 26/12/2026 15:37", 3000, "horário de outro evento");
  await checkStart([]);
}

async function testPreflightCalendar(cdp, ctx) {
  const enc = encodeURIComponent(ctx.token);
  const tab = await cdp.openTab(`${ctx.url}/#/about?token=${enc}`, 1200, 820);
  await cdp.send("Emulation.setTimezoneOverride", { timezoneId: "America/Sao_Paulo" }, tab.sessionId);
  await cdp.evalJs(tab.sessionId, `(() => {
    const now = Date.now;
    const offset = Date.parse("2026-12-26T14:37:00-03:00") - now();
    Date.now = () => now() + offset;
  })()`);
  const starts = [];
  const state = { calTitleA: "Planning Sprint 12", calTitleB: "1:1 Arquitetura", winTitle: "Janela Teams Secundaria" };
  await waitFor(() => cdp.evalJs(tab.sessionId, `Boolean(document.body.innerText.trim())`), 6000, "shell inicial carregado");
  await cdp.send("Fetch.enable", {
    patterns: [{ urlPattern: "*://127.0.0.1:*/api/recording/start" }, { urlPattern: "*://127.0.0.1:*/api/devices*" }, { urlPattern: "*://127.0.0.1:*/api/integrations/calendar/today*" }],
  }, tab.sessionId);
  const off = cdp.onEvent(async (m) => {
    if (m.sessionId !== tab.sessionId || m.method !== "Fetch.requestPaused") return;
    const { requestId, request } = m.params;
    const url = request.url || "";
    if (url.endsWith("/api/recording/start")) {
      starts.push(JSON.parse(request.postData));
      await cdp.send("Fetch.fulfillRequest", { requestId, responseCode: 409, body: Buffer.from("{}").toString("base64") }, tab.sessionId);
      return;
    }
    const body = url.includes("/api/integrations/calendar/today")
      ? makeCalendarPayload(state.calTitleA, state.calTitleB)
      : url.includes("/api/devices") ? makeDevicesPayload(state.winTitle) : null;
    if (body) {
      await cdp.send("Fetch.fulfillRequest", {
        requestId, responseCode: 200,
        responseHeaders: [{ name: "Content-Type", value: "application/json" }],
        body: Buffer.from(body, "utf-8").toString("base64"),
      }, tab.sessionId);
    } else {
      await cdp.send("Fetch.continueRequest", { requestId }, tab.sessionId);
    }
  });
  async function checkStart(expected) {
    const count = starts.length;
    const button = "Array.from(document.querySelectorAll('footer button')).find(b => b.textContent.includes('Iniciar gravação'))";
    await cdp.evalJs(tab.sessionId, `${button}.click()`);
    await waitFor(() => starts.length > count, 2500, "pedido de gravação");
    const sent = starts.at(-1);
    if (JSON.stringify(sent.expected_people_ids) !== JSON.stringify(expected)) throw new Error("IDs de convidados incorretos");
    await waitFor(() => cdp.evalJs(tab.sessionId, `Boolean(${button})`), 2500, "fim do pedido");
    return sent;
  }
  try {
    await cdp.evalJs(tab.sessionId, `window.location.hash = '#/preflight?token=${enc}'`);
    await waitFor(() => cdp.evalJs(tab.sessionId, `Boolean(document.querySelector('[data-testid="preflight-calendar-strip"]'))`), 6000, "faixa Agenda de hoje");
    await waitFor(() => cdp.evalJs(tab.sessionId, `(() => {
      const t = Array.from(document.querySelectorAll('input')).find((i) => (i.placeholder || '').includes('Alinhamento semanal'))?.value;
      const p = Array.from(document.querySelectorAll('input')).find((i) => (i.placeholder || '').includes('Ana, Rodrigo'))?.value;
      const h = document.querySelector('[data-testid="preflight-auto-title-hint"]')?.textContent || '';
      return t === 'Planning Sprint 12' && p === 'Carla Teste, Bruno Novo' && h.includes('Sugerido pela agenda');
    })()`), 5000, "autopreenchimento da agenda vencendo janela Teams");

    await checkStart([42]);
    await checkTeamsSuggestion(cdp, tab.sessionId, state, checkStart);
    await cdp.evalJs(tab.sessionId, `Array.from(document.querySelectorAll('button')).find(b => b.textContent.includes('Sistema inteiro')).click()`);
    await cdp.evalJs(tab.sessionId, `document.querySelector('[data-testid="preflight-calendar-refresh"]').click()`);
    await cdp.evalJs(tab.sessionId, `document.querySelector('[data-testid="preflight-calendar-event-1"]').click()`);
    await waitFor(() => cdp.evalJs(tab.sessionId, `(() => {
      const t = Array.from(document.querySelectorAll('input')).find((i) => (i.placeholder || '').includes('Alinhamento semanal'))?.value;
      const p = Array.from(document.querySelectorAll('input')).find((i) => (i.placeholder || '').includes('Ana, Rodrigo'))?.value;
      return t === '1:1 Arquitetura' && p === '';
    })()`), 3000, "clique no segundo evento da agenda");
    await checkStart([]);
    await cdp.evalJs(tab.sessionId, `document.querySelector('[data-testid="preflight-calendar-event-0"]').click()`);
    await cdp.evalJs(tab.sessionId, `(() => {
      const input = document.querySelector('input[placeholder*="Ana, Rodrigo"]');
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(input, '');
      input.dispatchEvent(new Event('input', { bubbles: true }));
    })()`);

    await cdp.evalJs(tab.sessionId, `(() => {
      const el = Array.from(document.querySelectorAll('input')).find((i) => (i.placeholder || '').includes('Alinhamento semanal'));
      const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
      set.call(el, 'Meu Título Manual');
      el.dispatchEvent(new Event('input', { bubbles: true }));
    })()`);
    state.calTitleA = "Outro Evento";
    await cdp.evalJs(tab.sessionId, `document.querySelector('[data-testid="preflight-calendar-refresh"]').click()`);
    await sleep(250);
    const manualOk = await cdp.evalJs(tab.sessionId, `(() => {
      const t = Array.from(document.querySelectorAll('input')).find((i) => (i.placeholder || '').includes('Alinhamento semanal'))?.value;
      return t === 'Meu Título Manual' && document.querySelector('input[placeholder*="Ana, Rodrigo"]').value === '' && !document.querySelector('[data-testid="preflight-auto-title-hint"]');
    })()`);
    if (!manualOk) throw new Error("Edição manual do título foi sobrescrita ao atualizar agenda");
    await checkStart([]);
    await cdp.evalJs(tab.sessionId, `(() => {
      const input = document.querySelector('input[placeholder*="Alinhamento semanal"]');
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(input, '');
      input.dispatchEvent(new Event('input', { bubbles: true }));
      document.querySelector('[data-testid="preflight-calendar-refresh"]').click();
    })()`);
    await waitFor(() => cdp.evalJs(tab.sessionId, `!document.querySelector('[data-testid="preflight-calendar-refresh"]').disabled`));
    if ((await checkStart([])).title) throw new Error("Foi reposto um título apagado à mão");
    await cdp.evalJs(tab.sessionId, `document.querySelector('[data-testid="preflight-window-title-chip"]').click()`);
    if ((await checkStart([])).title !== state.winTitle) throw new Error("O evento ativo sobrescreveu a janela escolhida");
    return { preflight_calendar_ok: true, teams_schedule: true, immediate_guest_ids: true };
  } finally {
    off();
    await cdp.send("Fetch.disable", {}, tab.sessionId).catch(() => {});
    await cdp.closeTab(tab.targetId);
  }
}

export default async function flow(cdp, ctx) {
  const s = await testSettingsIntegrations(cdp, ctx);
  const p = await testPeopleSyncModal(cdp, ctx);
  const c = await testPreflightCalendar(cdp, ctx);
  return { ok: true, ...s, ...p, ...c };
}
