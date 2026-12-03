// Fluxo F6.12 (Critério 4): modal "Reaplicar vozes" (U-222), reabertura sem cache fantasma (B1) e alerta + invalidação (U-223).
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function waitFor(fn, timeoutMs, label) {
  const deadline = Date.now() + timeoutMs;
  let last;
  while (Date.now() < deadline) {
    last = await fn();
    if (last) return last;
    await sleep(40);
  }
  throw new Error(`Timeout aguardando ${label} (último valor: ${JSON.stringify(last)})`);
}

function fulfillJson(cdp, sessionId, requestId, obj) {
  return cdp.send("Fetch.fulfillRequest", {
    requestId, responseCode: 200, responseHeaders: [{ name: "Content-Type", value: "application/json" }],
    body: Buffer.from(JSON.stringify(obj), "utf-8").toString("base64"),
  }, sessionId).catch(() => {});
}

function buildMocks(state) {
  const people = [
    { id: 1, name: "Ana Silva", email: "", role: "PM", company: "Acme", notes: "", is_me: false, meetings_count: 3, samples_count: 3, threshold: 0.62, sample_cluster_id: 10, sample_meeting_id: 1 },
    { id: 2, name: "Bruno Costa", email: "", role: "Dev", company: "Acme", notes: "", is_me: false, meetings_count: 2, samples_count: 2, threshold: 0.65, sample_cluster_id: 11, sample_meeting_id: 1 },
  ];
  const alert = {
    embedding_id: 42, profile_id: 7, person_id: 1, person_name: "Ana Silva", model: "pyannote/test",
    meeting_id: 1, meeting_title: "Sync Semanal", reason: "mais_proxima_de_outra", self_similarity: 0.31,
    other_person_id: 2, other_person_name: "Bruno Costa", other_similarity: 0.89,
  };
  const matches = state.confirmed ? [] : [{
    cluster_id: 99, meeting_id: 1, meeting_title: "Reunião Antiga", started_at: "2026-11-28T10:00:00Z",
    channel: "R", label: "SPK_0", speech_ms: 18000, status: "sem_nome", current_person_id: null,
    suggested_person_id: 1, suggested_person_name: "Ana Silva", similarity: 0.84, margin: 0.25,
    threshold: 0.62, above_threshold: true, t_start_ms: 1000, t_end_ms: 6000,
  }];
  const play = { meeting_id: 1, channel: "R", t0_ms: 1000, t1_ms: 5000 };
  const s1 = { id: 41, profile_id: 7, model: "pyannote/test", meeting_id: 1, meeting_title: "Sync Semanal", source: "confirmacao", created_at: null, play, alert: null };
  const s2 = { id: 42, profile_id: 7, model: "pyannote/test", meeting_id: 1, meeting_title: "Sync Semanal", source: "confirmacao", created_at: null, play, alert };
  return {
    "GET /api/people": () => ({ people, total: people.length }),
    "GET /api/people/voice-health": () => ({ total: state.invalidated ? 0 : 1, alerts: state.invalidated ? [] : [alert], counts_by_person: state.invalidated ? {} : { "1": 1 } }),
    "GET /api/people/retroactive": () => ({ scanned: 1, total: matches.length, above_threshold_count: matches.length, matches }),
    "POST /api/people/retroactive/confirm": (req) => {
      state.confirmed = true;
      state.confirmBody = JSON.parse(req.postData || "{}");
      return { confirmed: 1, skipped: 0, affected_meetings: [1], person_ids: [1] };
    },
    "GET /api/people/1/samples": () => ({ person_id: 1, samples: state.invalidated ? [s1] : [s1, s2], suggested_groups: [] }),
    "POST /api/people/1/samples/42/invalidate": () => {
      state.invalidated = true;
      return { invalidated: true, embedding_id: 42, person_id: 1, profile_id: 7, remaining_samples: 1 };
    },
  };
}

function handlePaused(cdp, sessionId, state, params) {
  const { requestId, request } = params;
  const key = `${request.method} ${new URL(request.url).pathname}`;
  const handler = buildMocks(state)[key];
  if (handler) return fulfillJson(cdp, sessionId, requestId, handler(request));
  return cdp.send("Fetch.continueRequest", { requestId }, sessionId).catch(() => {});
}

async function verifyRetroactiveAndReopen(cdp, sid, state) {
  await cdp.evalJs(sid, `document.querySelector('[data-testid="retroactive-open-btn"]')?.click();`);
  await waitFor(() => cdp.evalJs(sid, `Boolean(document.querySelector('[data-testid="retroactive-confirm-btn"]:not(:disabled)'))`), 5000, "botão confirmar retroativo");
  await cdp.evalJs(sid, `document.querySelector('[data-testid="retroactive-confirm-btn"]')?.click();`);
  await waitFor(() => Promise.resolve(state.confirmed), 5000, "POST /api/people/retroactive/confirm");
  await waitFor(() => cdp.evalJs(sid, `!document.querySelector('[data-testid="retroactive-voice-modal"]')`), 4000, "fechamento do modal retroativo");
  // B1: reabrir modal após confirmação deve mostrar lista vazia e botão desabilitado (0 seleção fantasma)
  await cdp.evalJs(sid, `document.querySelector('[data-testid="retroactive-open-btn"]')?.click();`);
  await waitFor(() => cdp.evalJs(sid, `Boolean(document.querySelector('[data-testid="retroactive-voice-modal"]') && (document.body.textContent || "").includes("Nenhuma correspondência nova"))`), 4000, "estado vazio na 2ª abertura");
  const reopenDisabled = await cdp.evalJs(sid, `Boolean(document.querySelector('[data-testid="retroactive-confirm-btn"]')?.disabled)`);
  await cdp.evalJs(sid, `document.querySelector('[data-testid="retroactive-voice-modal"] button[aria-label="Fechar"]')?.click();`);
  await waitFor(() => cdp.evalJs(sid, `!document.querySelector('[data-testid="retroactive-voice-modal"]')`), 3000, "fechar 2ª abertura");
  if (!reopenDisabled) throw new Error("Botão confirmar ficou habilitado na 2ª abertura com lista vazia (B1)");
  return reopenDisabled;
}

export default async function run(cdp, ctx) {
  const tab = await cdp.openTab(`${ctx.url}/#/people?token=${encodeURIComponent(ctx.token)}`, 1100, 720);
  const state = { confirmed: false, invalidated: false, confirmBody: null };
  const consoleErrors = [];
  await cdp.send("Fetch.enable", { patterns: [{ urlPattern: "*://127.0.0.1:*/api/people*" }] }, tab.sessionId);
  const off = cdp.onEvent((m) => {
    if (m.sessionId !== tab.sessionId) return;
    if (m.method === "Fetch.requestPaused") void handlePaused(cdp, tab.sessionId, state, m.params);
    if (m.method === "Runtime.consoleAPICalled" && m.params?.type === "error") {
      consoleErrors.push(m.params.args?.map((a) => a.value || a.description).join(" "));
    }
  });

  try {
    await cdp.send("Page.reload", {}, tab.sessionId);
    await waitFor(() => cdp.evalJs(tab.sessionId, `Boolean(document.querySelector('[data-testid="voice-health-badge-1"]'))`), 6000, "selo amostra suspeita");
    const reopenClean = await verifyRetroactiveAndReopen(cdp, tab.sessionId, state);

    await cdp.evalJs(tab.sessionId, `document.querySelector('[data-testid="voice-health-badge-1"]')?.click();`);
    await waitFor(() => cdp.evalJs(tab.sessionId, `Boolean(document.querySelector('[data-testid="invalidate-sample-42"]'))`), 5000, "botão invalidar amostra 42");
    const hasPlayBtn = await cdp.evalJs(tab.sessionId, `Boolean(document.querySelector('[data-testid="play-sample-42"]'))`);
    const hasAlertReason = await cdp.evalJs(tab.sessionId, `(document.body.textContent || "").includes("Mais parecida com Bruno Costa")`);
    if (!hasPlayBtn || !hasAlertReason) throw new Error(`Modal de amostras incompleto: play=${hasPlayBtn}, reason=${hasAlertReason}`);
    await cdp.evalJs(tab.sessionId, `document.querySelector('[data-testid="invalidate-sample-42"]')?.click();`);
    await waitFor(() => Promise.resolve(state.invalidated), 5000, "POST invalidate amostra 42");
    await waitFor(() => cdp.evalJs(tab.sessionId, `!document.querySelector('[data-testid="invalidate-sample-42"]')`), 4000, "remoção da amostra invalidada");
    if (consoleErrors.length > 0) throw new Error(`Erros no console: ${consoleErrors.join("; ")}`);

    return {
      ok: true, retro_confirmed: state.confirmed, retro_learn_default: state.confirmBody?.learn === false,
      retro_reopen_clean: reopenClean, sample_play_visible: hasPlayBtn, sample_invalidated: state.invalidated,
      alert_reason_visible: hasAlertReason, console_errors: consoleErrors.length,
    };
  } finally {
    off();
    await cdp.closeTab(tab.targetId);
  }
}
