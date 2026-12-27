import React from "react";
import type { ActionItemRow, ActionRadar, CostsSnapshot, PersonItem, QueueSnapshot, UnknownVoiceGroup } from "../../src/api/types";
import { clearResourceCache } from "../../src/lib/useResource";
import { ActionsPage } from "../../src/pages/ActionsPage";
import { ActivityPage } from "../../src/pages/ActivityPage";
import { PeoplePage } from "../../src/pages/PeoplePage";
import type { BenchContext } from "../harness";

function isoDaysOffset(days: number): string {
  const d = new Date();
  d.setDate(d.getDate() + days);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

function makeFixtures() {
  const people: PersonItem[] = [
    {
      id: 1, name: "Você", email: "", role: "Engenheiro", company: "Acme", notes: "",
      is_me: true, meetings_count: 3, samples_count: 2, threshold: 0.7, sample_cluster_id: 11, sample_meeting_id: 1,
    },
    {
      id: 2, name: "Ana Silva", email: "", role: "Produto", company: "Acme", notes: "",
      is_me: false, meetings_count: 1, samples_count: 1, threshold: 0.72, sample_cluster_id: 12, sample_meeting_id: 1,
    },
  ];
  const queue: QueueSnapshot = {
    paused_manual: false,
    active_count: 1,
    index_active_count: 0,
    jobs: [{
      id: 10, meeting_id: 1, meeting_title: "Alinhamento semanal", kind: "meeting", kind_label: "processar",
      status: "rodando", step: "diarize", step_label: "separando vozes", progress: 0.1, error: null, attempts: 1, created_at: "2026-11-30T10:00:00Z",
    }],
  };
  const costs: CostsSnapshot = { total_usd: 0.12, by_month: [], by_provider: [{ provider: "gemini", calls: 1, cost_usd: 0.12, avg_latency_ms: 420 }] };
  const unknown: UnknownVoiceGroup[] = [{
    group_id: 7, total_speech_ms: 15000,
    clusters: [{ cluster_id: 99, meeting_id: 1, meeting_title: "Alinhamento semanal", started_at: "2026-11-30T10:00:00Z", label: "SPK_2", speech_ms: 15000 }],
  }];
  const actions: ActionItemRow[] = [
    { id: 1, meeting_id: 1, meeting_title: "Alinhamento semanal", text: "Revisar orçamento", owner_person_id: 1, owner: "Você", due: isoDaysOffset(-9), overdue: true, t_ms: 12000, status: "aberta" },
    { id: 2, meeting_id: 1, meeting_title: "Alinhamento semanal", text: "Enviar pauta", owner_person_id: 2, owner: "Ana Silva", due: isoDaysOffset(5), overdue: false, t_ms: 24000, status: "aberta" },
  ];
  const radar: ActionRadar = {
    counts: { all: 2, mine: 1, others: 1, waiting: 0, unassigned: 0, decisions: 0, overdue: 1, repeated: 0, renegotiated: 0, proposals: 0 },
    groups: actions.map((a) => ({
      meetings: 1, tags: a.overdue ? ["mine", "overdue"] : ["others"],
      origins: [{ ...a, meeting_title: a.meeting_title!, started_at: isoDaysOffset(-10), key: `actions:${a.id}`,
        is_me: a.owner_person_id === 1, proposals: [], series_name: null, version: "1" }],
    })),
  };
  return { people, queue, costs, unknown, radar };
}

function installBenchMocks(fx: ReturnType<typeof makeFixtures>) {
  const counts: Record<string, number> = { queue: 0, costs: 0, people: 0, unknown: 0, actions: 0, intervals: 0 };
  const origFetch = window.fetch.bind(window);
  const origSetInterval = window.setInterval.bind(window);
  const origEs = window.EventSource;

  window.fetch = async (input: RequestInfo | URL) => {
    const url = typeof input === "string" ? input : input instanceof Request ? input.url : String(input);
    const json = (obj: unknown) => new Response(JSON.stringify(obj), { status: 200, headers: { "Content-Type": "application/json" } });
    if (url.includes("/api/queue")) { counts.queue += 1; return json(fx.queue); }
    if (url.includes("/api/costs")) { counts.costs += 1; return json(fx.costs); }
    if (url.includes("/api/people/unknown")) { counts.unknown += 1; return json({ groups: fx.unknown }); }
    if (url.includes("/api/people")) { counts.people += 1; return json({ people: fx.people }); }
    if (url.includes("/api/actions/radar")) { counts.actions += 1; return json(fx.radar); }
    return json({});
  };
  window.setInterval = ((...args: Parameters<typeof window.setInterval>) => {
    counts.intervals += 1;
    return origSetInterval(...args);
  }) as typeof window.setInterval;
  window.EventSource = class FakeEventSource {
    onopen: (() => void) | null = null;
    onerror: (() => void) | null = null;
    addEventListener() {}
    close() {}
  } as unknown as typeof EventSource;

  const bc = new BroadcastChannel("listener-events");
  return {
    counts,
    emit: (name: string, data: Record<string, unknown>) => bc.postMessage({ name, data }),
    restore: () => {
      bc.close();
      window.fetch = origFetch;
      window.setInterval = origSetInterval;
      window.EventSource = origEs;
    },
  };
}

async function benchActivity(ctx: BenchContext, fx: ReturnType<typeof makeFixtures>, mocks: ReturnType<typeof installBenchMocks>) {
  let refreshCalls = 0;
  const mounted = await ctx.mount(React.createElement(ActivityPage, { queue: fx.queue, onOpenMeeting: () => {}, onRefresh: () => { refreshCalls += 1; } }));
  await new Promise((r) => setTimeout(r, 80));
  await ctx.flush();

  const queueBefore = mocks.counts.queue;
  mocks.emit("queue.progress", { jobs: [{ id: 10, meeting_id: 1, step: "transcribe_r", progress: 0.65 }] });
  await new Promise((r) => setTimeout(r, 80));
  await ctx.flush();

  const textAfterProgress = ctx.rootEl.textContent || "";
  const getsOnProgress = mocks.counts.queue - queueBefore;
  if (!textAfterProgress.includes("65%") || !textAfterProgress.includes("transcrevendo a reunião")) {
    throw new Error("queue.progress não atualizou progresso/etapa em memória");
  }
  if (getsOnProgress !== 0 || refreshCalls !== 0) {
    throw new Error(`queue.progress disparou GET/refresh indevido: gets=${getsOnProgress}, refresh=${refreshCalls}`);
  }
  if (mocks.counts.intervals !== 0) {
    throw new Error(`ActivityPage registrou setInterval (${mocks.counts.intervals})`);
  }

  mocks.emit("queue.changed", { active_count: 1 });
  await new Promise((r) => setTimeout(r, 60));
  await ctx.flush();
  const getsOnQueueChanged = mocks.counts.queue - queueBefore;
  mounted.unmount();
  if (getsOnQueueChanged < 1) throw new Error("queue.changed não recarregou /api/queue");
  return { getsOnProgress, getsOnQueueChanged, intervals: mocks.counts.intervals };
}

async function benchPeopleAndActions(ctx: BenchContext, fx: ReturnType<typeof makeFixtures>, mocks: ReturnType<typeof installBenchMocks>) {
  const peopleMount = await ctx.mount(React.createElement(PeoplePage, { people: fx.people, meetings: [], onChanged: () => {}, onOpenMeeting: () => {} }));
  await new Promise((r) => setTimeout(r, 60));
  await ctx.flush();

  const unknownBeforeTab = mocks.counts.unknown;
  const peopleBeforeEvent = mocks.counts.people;
  mocks.emit("people.changed", { person_id: 2 });
  await new Promise((r) => setTimeout(r, 60));
  await ctx.flush();
  const unknownAfterEvent = mocks.counts.unknown;
  const peopleReloadsOnEvent = mocks.counts.people - peopleBeforeEvent;

  const tabBtn = Array.from(ctx.rootEl.querySelectorAll("button")).find((b) => b.textContent?.includes("Vozes desconhecidas"));
  if (!tabBtn) throw new Error("Aba Vozes desconhecidas não encontrada");
  tabBtn.click();
  await new Promise((r) => setTimeout(r, 60));
  await ctx.flush();
  const unknownAfterTab = mocks.counts.unknown;
  const heading = ctx.rootEl.querySelector("h1")?.textContent || "";
  peopleMount.unmount();

  if (unknownBeforeTab !== 0 || unknownAfterEvent !== 0 || unknownAfterTab !== 1) {
    throw new Error(`Carga preguiçosa de /api/people/unknown falhou: ${unknownBeforeTab}/${unknownAfterEvent}/${unknownAfterTab}`);
  }
  if (peopleReloadsOnEvent < 1) throw new Error("people.changed não recarregou /api/people");
  if (!heading.includes("Pessoas & Vozes")) throw new Error(`Título inesperado: ${heading}`);

  const actionsMount = await ctx.mount(React.createElement(ActionsPage, { people: fx.people, onOpenMeeting: () => {}, onChanged: () => {} }));
  await new Promise((r) => setTimeout(r, 60));
  await ctx.flush();
  const overdueSpan = Array.from(ctx.rootEl.querySelectorAll("span")).find((s) => s.textContent === "há 9 dias");
  actionsMount.unmount();
  if (!overdueSpan || overdueSpan.className.includes("rounded-full")) {
    throw new Error("U-211 falhou: prazo vencido deve ser texto relativo sem pílula");
  }
  return { unknownBeforeTab, unknownAfterTab, peopleReloadsOnEvent };
}

// Bench 1J: valida ausência de polling e patch queue.progress em Atividade, carga preguiçosa em Pessoas e prazo relativo em Ações
export default async function run(ctx: BenchContext): Promise<Record<string, number>> {
  clearResourceCache();
  const fx = makeFixtures();
  const mocks = installBenchMocks(fx);
  try {
    const act = await benchActivity(ctx, fx, mocks);
    const ppl = await benchPeopleAndActions(ctx, fx, mocks);
    return {
      activity_intervals: act.intervals,
      activity_gets_on_progress: act.getsOnProgress,
      activity_gets_on_queue_changed: act.getsOnQueueChanged,
      people_unknown_gets_initial: ppl.unknownBeforeTab,
      people_unknown_gets_on_tab: ppl.unknownAfterTab,
      people_reloads_on_event: ppl.peopleReloadsOnEvent,
    };
  } finally {
    mocks.restore();
  }
}
