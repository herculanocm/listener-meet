import React from "react";
import { onEvent } from "../../src/api/client";
import { applyTheme } from "../../src/lib/theme";
import { RecordingIslandOverlay } from "../../src/overlays/RecordingIslandOverlay";
import { recordingStore } from "../../src/state/recording";
import type { BenchContext } from "../harness";

function seedRecording(elapsedS = 0) {
  recordingStore.set({
    state: "recording",
    active: true,
    meeting_id: 1,
    elapsed_s: elapsedS,
    levels: { L: 0.1, R: 0.15 },
    health: { L: "ok", R: "ok" },
    paused: false,
    muted: false,
    markers: 0,
  });
}

// Substitui EventSource contra o servidor estático do bench para o 1H.2 não receber connection.state sintético (F6.6, D-150)
function installStaticEventSourceStub(): { restore: () => void; openedCount: () => number } {
  const Original = window.EventSource;
  let opened = 0;
  class StaticBenchEventSource {
    static readonly CONNECTING = 0;
    static readonly OPEN = 1;
    static readonly CLOSED = 2;
    readonly CONNECTING = 0;
    readonly OPEN = 1;
    readonly CLOSED = 2;
    readonly url: string;
    readonly withCredentials: boolean;
    readyState = 1;
    onopen: ((ev: Event) => void) | null = null;
    onmessage: ((ev: MessageEvent) => void) | null = null;
    onerror: ((ev: Event) => void) | null = null;

    constructor(url: string | URL, init?: EventSourceInit) {
      opened += 1;
      this.url = String(url);
      this.withCredentials = Boolean(init?.withCredentials);
      queueMicrotask(() => {
        if (this.readyState === 1) this.onopen?.(new Event("open"));
      });
    }

    addEventListener(): void {}
    removeEventListener(): void {}
    dispatchEvent(): boolean { return false; }
    close(): void { this.readyState = 2; }
  }
  window.EventSource = StaticBenchEventSource as unknown as typeof EventSource;
  return {
    restore: () => { window.EventSource = Original; },
    openedCount: () => opened,
  };
}

async function waitForEventSource(openedCount: () => number, timeoutMs = 500): Promise<number> {
  const deadline = performance.now() + timeoutMs;
  while (openedCount() === 0 && performance.now() < deadline) {
    await new Promise((r) => window.setTimeout(r, 10));
  }
  return openedCount();
}

async function benchIslandTicks(ctx: BenchContext, openedCount: () => number): Promise<Record<string, number>> {
  let offConn: (() => void) | null = null;
  let prof: Awaited<ReturnType<BenchContext["mountProfiled"]>> | null = null;
  try {
    seedRecording(0);
    prof = await ctx.mountProfiled("island", () => React.createElement(RecordingIslandOverlay));
    const stubOpened = await waitForEventSource(openedCount);
    await ctx.flush();
    prof.resetStats();

    let connStateEvents = 0;
    offConn = onEvent("connection.state", () => { connStateEvents += 1; });
    for (let i = 1; i <= 10; i++) {
      recordingStore.set((cur) => ({ ...cur, elapsed_s: i, levels: { L: Math.min(0.95, 0.1 * i), R: 0.35 } }));
    }
    await ctx.flush();
    offConn();
    offConn = null;

    const renders = prof.renders();
    const clockText = ctx.rootEl.querySelector("[data-testid='island-clock']")?.textContent?.trim() || "";
    const meterBar = ctx.rootEl.querySelector("[role='meter'] > div") as HTMLElement | null;
    const levelVal = Number(meterBar?.style.getPropertyValue("--level") || "0");
    prof.unmount();
    prof = null;

    if (stubOpened < 1) throw new Error(`1H.2 falhou: stub de EventSource não interceptou o barramento (${stubOpened})`);
    if (connStateEvents !== 0) {
      throw new Error(`1H.2 falhou: recebeu ${connStateEvents} evento(s) connection.state nos ticks`);
    }
    if (renders !== 0) throw new Error(`1H.2 falhou: RecordingIslandOverlay re-renderizou ${renders}x nos ticks`);
    if (clockText !== "00:10") throw new Error(`1H.2 falhou: relógio esperado 00:10, obtido ${clockText}`);
    if (!(levelVal > 0)) throw new Error(`1H.2 falhou: --level do medidor esperado > 0, obtido ${levelVal}`);
    return {
      island_renders_on_10_ticks: renders,
      island_connection_state_events: connStateEvents,
      island_eventsource_stub_opened: stubOpened,
      island_meter_pct: Math.round(levelVal * 100),
    };
  } finally {
    offConn?.();
    prof?.unmount();
  }
}

function verifyOverlayThemes(): Record<string, number> {
  applyTheme("dark");
  const darkTheme = document.documentElement.getAttribute("data-theme");
  const darkBg = getComputedStyle(document.documentElement).getPropertyValue("--overlay-bg").trim();
  applyTheme("light");
  const lightTheme = document.documentElement.getAttribute("data-theme");
  const lightBg = getComputedStyle(document.documentElement).getPropertyValue("--overlay-bg").trim();

  if (darkTheme !== "dark" || lightTheme !== "light" || !darkBg || darkBg === lightBg) {
    throw new Error(`1H.5 falhou: dark=${darkTheme}(${darkBg}), light=${lightTheme}(${lightBg})`);
  }
  return { theme_switch_ok: 1 };
}

// Bench 1H: valida zero re-render por tick na ilha e alternância de tema dos overlays (F6.3)
export default async function run(ctx: BenchContext): Promise<Record<string, number>> {
  const esStub = installStaticEventSourceStub();
  try {
    const island = await benchIslandTicks(ctx, esStub.openedCount);
    const theme = verifyOverlayThemes();
    return { ...island, ...theme };
  } finally {
    esStub.restore();
  }
}
