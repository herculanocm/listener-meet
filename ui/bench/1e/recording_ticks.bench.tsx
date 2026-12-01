import React from "react";
import { clearResourceCache } from "../../src/lib/useResource";
import { WorkspaceShell } from "../../src/shell/WorkspaceShell";
import type { BenchContext } from "../harness";

type Listener = (ev: Event) => void;

class FakeEventSource {
  static instances: FakeEventSource[] = [];
  readonly url: string;
  readyState = 1;
  onopen: ((ev: Event) => void) | null = null;
  onerror: ((ev: Event) => void) | null = null;
  private listeners = new Map<string, Set<Listener>>();

  constructor(url: string) {
    this.url = url;
    FakeEventSource.instances.push(this);
    queueMicrotask(() => {
      this.onopen?.(new Event("open"));
      this.dispatch("ready", {});
    });
  }

  addEventListener(name: string, fn: Listener): void {
    const set = this.listeners.get(name) ?? new Set<Listener>();
    set.add(fn);
    this.listeners.set(name, set);
  }

  removeEventListener(name: string, fn: Listener): void {
    this.listeners.get(name)?.delete(fn);
  }

  dispatch(name: string, data: Record<string, unknown>): void {
    const ev = new MessageEvent(name, { data: JSON.stringify(data) });
    for (const fn of [...(this.listeners.get(name) ?? [])]) fn(ev);
  }

  close(): void {
    this.readyState = 2;
  }
}

const MOCK_MEETING = {
  id: 1, title: "Reunião de alinhamento", title_user: null, title_llm: null,
  started_at: "2026-11-30T10:00:00Z", duration_ms: 120_000, status: "done",
  platform: "Teams", language: "pt", cost_usd: 0, pending_voices: 0,
  participants: ["Ana"], has_screen: false, pre_summary: "Resumo da reunião",
};

const MOCK_SETTINGS = {
  settings: [], languages: [], providers: [], hf_token: "", prompts: [], presets: [], me: {},
  storage: {
    total_bytes: 0, main_bytes: 0, audio_bytes: 0, screen_bytes: 0,
    projected_monthly_bytes: 0, disk_free_bytes: 0, disk_total_bytes: 0, files: [], schema_version: 12,
  },
};

const MOCK_ROUTES: Record<string, unknown> = {
  "/api/status": {
    ok: true, first_run: false, recording: { state: "idle", active: false },
    queue: { paused_manual: false, active_count: 0, index_active_count: 0, jobs: [] },
    theme: "light", playback_rate: 1, sidebar_collapsed: false,
  },
  "/api/meetings": { meetings: [MOCK_MEETING] },
  "/api/people": { people: [] },
  "/api/actions": { actions: [], overdue_count: 0 },
  "/api/settings": MOCK_SETTINGS,
  "/api/queue": { paused_manual: false, active_count: 0, index_active_count: 0, jobs: [] },
  "/api/recording/state": { state: "recording", active: true, meeting_id: 1, elapsed_s: 0 },
};

function makeMockResponse(url: string): Response {
  const path = url.replace(/^https?:\/\/[^/]+/, "").split("?")[0];
  const payload = MOCK_ROUTES[path] ?? {};
  return new Response(JSON.stringify(payload), { status: 200, headers: { "Content-Type": "application/json" } });
}

async function waitUntil(pred: () => boolean, label: string, timeoutMs = 2000): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  while (!pred()) {
    if (Date.now() > deadline) throw new Error(`Timeout aguardando: ${label}`);
    await new Promise((r) => setTimeout(r, 15));
  }
}

function installBenchStubs() {
  clearResourceCache();
  FakeEventSource.instances = [];
  const origFetch = window.fetch;
  const origEs = window.EventSource;
  window.fetch = async (input) => makeMockResponse(typeof input === "string" ? input : input instanceof URL ? input.href : input.url);
  (window as unknown as { EventSource: typeof FakeEventSource }).EventSource = FakeEventSource;
  return () => {
    window.fetch = origFetch;
    window.EventSource = origEs;
  };
}

// Bench 0B.4 / Critério 14: 0 renders da página aberta em 10 eventos recording.tick
export default async function run(ctx: BenchContext): Promise<Record<string, number>> {
  const restore = installBenchStubs();
  let openPageRenders = 0;
  let mounted: Awaited<ReturnType<BenchContext["mount"]>> | null = null;
  try {
    mounted = await ctx.mount(
      React.createElement(WorkspaceShell, {
        route: { kind: "workspace", section: "meetings", meetingId: null },
        onPageRender: () => { openPageRenders += 1; },
      }),
    );
    await waitUntil(
      () => Boolean(ctx.rootEl.textContent?.includes("Reunião de alinhamento")) && FakeEventSource.instances.length > 0,
      `render=${ctx.rootEl.textContent?.slice(0, 80) ?? ""} es=${FakeEventSource.instances.length}`,
    );
    await ctx.flush();

    const es = FakeEventSource.instances[0];
    es.dispatch("recording.state", { state: "recording", active: true, meeting_id: 1, elapsed_s: 0, levels: { L: 0, R: 0 } });
    await ctx.flush();
    openPageRenders = 0;

    for (let i = 1; i <= 10; i++) {
      es.dispatch("recording.tick", { elapsed_s: i, levels: { L: 0.1 + i * 0.05, R: 0.2 } });
    }
    await ctx.flush();

    const clockUpdated = (ctx.rootEl.textContent ?? "").includes("00:10") ? 1 : 0;
    if (openPageRenders !== 0) throw new Error(`Critério 14 falhou: página aberta renderizou ${openPageRenders}x em 10 recording.tick`);
    if (!clockUpdated) throw new Error("Relógio da sidebar não atualizou para 00:10 após 10 ticks");
    return { open_page_renders_on_10_ticks: openPageRenders, sidebar_clock_updated: clockUpdated };
  } finally {
    mounted?.unmount();
    await new Promise((r) => setTimeout(r, 250));
    restore();
  }
}
