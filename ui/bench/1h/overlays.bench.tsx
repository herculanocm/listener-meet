import React from "react";
import { onEvent } from "../../src/api/client";
import { applyTheme } from "../../src/lib/theme";
import { LiveDrawerOverlay } from "../../src/overlays/LiveDrawerOverlay";
import { RecordingIslandOverlay } from "../../src/overlays/RecordingIslandOverlay";
import { SuggestTabPanel } from "../../src/overlays/SuggestTabPanel";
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
    live_status: "live",
    captions: [{ id: 1, channel: "R", t_start_ms: 1000, t_end_ms: 2500, text: "Legenda de teste", label: "Ana" }],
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
    const drawerBtns = ctx.rootEl.querySelectorAll("button[title*='Legendas']").length;
    prof.unmount();
    prof = null;

    if (stubOpened < 1) throw new Error(`1H.2 falhou: stub de EventSource não interceptou o barramento (${stubOpened})`);
    if (connStateEvents !== 0) {
      throw new Error(`1H.2 falhou: recebeu ${connStateEvents} evento(s) connection.state nos ticks`);
    }
    if (renders !== 0) throw new Error(`1H.2 falhou: RecordingIslandOverlay re-renderizou ${renders}x nos ticks`);
    if (clockText !== "00:10") throw new Error(`1H.2 falhou: relógio esperado 00:10, obtido ${clockText}`);
    if (!(levelVal > 0)) throw new Error(`1H.2 falhou: --level do medidor esperado > 0, obtido ${levelVal}`);
    if (drawerBtns !== 1) throw new Error(`U-212 falhou: esperado 1 botão para o drawer, obtido ${drawerBtns}`);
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

async function benchDrawerTicks(ctx: BenchContext): Promise<Record<string, number>> {
  seedRecording(0);
  const drawerProf = await ctx.mountProfiled("drawer", () => React.createElement(LiveDrawerOverlay));
  drawerProf.resetStats();

  for (let i = 1; i <= 10; i++) {
    recordingStore.set((cur) => ({ ...cur, elapsed_s: i, levels: { L: 0.4, R: 0.5 } }));
  }
  await ctx.flush();
  const drawerRenders = drawerProf.renders();
  const captionEl = ctx.rootEl.querySelector("[title*='marcador']") as HTMLElement | null;
  const captionFontPx = captionEl ? parseFloat(getComputedStyle(captionEl).fontSize) : 0;
  drawerProf.unmount();

  if (drawerRenders !== 0) throw new Error(`1H.3 falhou: LiveDrawerOverlay re-renderizou ${drawerRenders}x nos ticks`);
  if (captionFontPx !== 14) throw new Error(`U-212 falhou: legenda ao vivo esperada 14px, obtido ${captionFontPx}px`);
  return { drawer_renders_on_10_ticks: drawerRenders, caption_font_px: captionFontPx };
}

async function benchSuggestPanel(ctx: BenchContext): Promise<Record<string, number>> {
  const sugMount = await ctx.mount(
    React.createElement(SuggestTabPanel, {
      rec: {
        state: "recording", active: true, live_status: "live",
        suggest: {
          active: true, enabled: true, in_flight: false, budget_stopped: null, name_hint: false,
          screen_visible: true, screen_enabled: true, screen_tip: "", screen_consent_needed: false,
          screen_provider: "gemini", screen_source: "auto", dossier_chars: 0, streaming_options: [],
          items: [{
            id: 42, t_ms: 5000, mode: "fala", status: "done",
            screen: { status: "ok", source: "auto", app: "Teams", thumb_url: "/api/live/suggestions/42/thumb" },
            options: [{ idx: 0, kind: "Direta", text: "Sugestão visível primeiro", facts: [], evidence: "ok", screen: true }],
          }],
        },
      },
      streamOpts: [], streamScreen: null, onRefresh: () => {},
    }),
  );
  await new Promise((r) => setTimeout(r, 40));
  await ctx.flush();
  const imgSrc = ctx.rootEl.querySelector("img")?.getAttribute("src") || "";
  const sugText = Array.from(ctx.rootEl.querySelectorAll("p")).find((el) => el.textContent?.includes("Sugestão visível primeiro"));
  const askBtn = Array.from(ctx.rootEl.querySelectorAll("button")).find((el) => el.textContent?.includes("Nova sugestão"));
  const orderOk = Boolean(sugText && askBtn && (sugText.compareDocumentPosition(askBtn) & Node.DOCUMENT_POSITION_FOLLOWING));
  sugMount.unmount();

  if (!imgSrc.includes("/api/live/suggestions/42/thumb")) throw new Error(`Contrato 14 falhou: src=${imgSrc}`);
  if (!orderOk) throw new Error("U-212 falhou: sugestões devem aparecer antes dos controles");
  return { suggest_order_and_thumb_ok: 1 };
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

// Bench 1H: valida zero re-render por tick na ilha/drawer, legenda 14px, ordem/thumb_url em sugestões e tema (F6.3)
export default async function run(ctx: BenchContext): Promise<Record<string, number>> {
  const esStub = installStaticEventSourceStub();
  try {
    const island = await benchIslandTicks(ctx, esStub.openedCount);
    const drawer = await benchDrawerTicks(ctx);
    const suggest = await benchSuggestPanel(ctx);
    const theme = verifyOverlayThemes();
    return { ...island, ...drawer, ...suggest, ...theme };
  } finally {
    esStub.restore();
  }
}
