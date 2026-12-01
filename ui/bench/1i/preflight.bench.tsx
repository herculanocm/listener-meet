import React from "react";
import type { RecordingState } from "../../src/api/types";
import { PreflightPage } from "../../src/pages/PreflightPage";
import type { BenchContext } from "../harness";

const IDLE_REC: RecordingState = { state: "idle", active: false };
const ACTIVE_REC: RecordingState = { state: "recording", active: true, meeting_id: 1, title: "Reunião teste", elapsed_s: 12 };

function makeDevicesPayload() {
  return {
    mics: [{ id: "mic-1", name: "Mic Teste", channels: 1, sample_rate: 16000, is_default: true }],
    outputs: [{ id: "out-1", name: "Fone Teste", is_default: true }],
    apps: [],
    monitors: [
      { key: "mon-1", label: "Monitor 1", width: 1920, height: 1080, primary: true },
      { key: "mon-2", label: "Monitor 2", width: 2560, height: 1440, primary: false },
    ],
  };
}

// Bench 1I: valida fetch único ao montar já gravando e zero jargão no texto principal (1I.1, U-214)
export default async function run(ctx: BenchContext): Promise<Record<string, number>> {
  const origFetch = window.fetch.bind(window);
  let deviceCalls = 0;
  window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === "string" ? input : input instanceof Request ? input.url : String(input);
    if (url.includes("/api/devices") && !url.includes("monitor-preview")) {
      deviceCalls += 1;
      return new Response(JSON.stringify(makeDevicesPayload()), { status: 200, headers: { "Content-Type": "application/json" } });
    }
    return new Response("{}", { status: 200, headers: { "Content-Type": "application/json" } });
  };

  try {
    // 1) Montagem direta em gravação ativa: deve fazer exatamente 1 fetch inicial para ActiveRecordingView
    const recMount = await ctx.mount(
      React.createElement(PreflightPage, { recording: ACTIVE_REC, presets: [], onRecordingChange: () => {}, onOpenMeeting: () => {} }),
    );
    await new Promise((r) => setTimeout(r, 120));
    const singleFetch = deviceCalls;
    recMount.unmount();

    // 2) Montagem em idle: legenda ao vivo false, zero jargão "Canal L" / "Whisper"
    deviceCalls = 0;
    const idleMount = await ctx.mount(
      React.createElement(PreflightPage, { recording: IDLE_REC, presets: [], onRecordingChange: () => {}, onOpenMeeting: () => {} }),
    );
    await new Promise((r) => setTimeout(r, 80));
    const text = ctx.rootEl.textContent || "";
    const liveSwitch = ctx.rootEl.querySelector('button[role="switch"][aria-label="Legenda ao vivo"]');
    const liveDefaultOff = liveSwitch?.getAttribute("aria-checked") === "false" ? 1 : 0;
    const jargonHits = (/Canal L|16 kHz|Whisper/.test(text) ? 1 : 0);
    idleMount.unmount();

    if (singleFetch !== 1) throw new Error(`Esperado 1 fetch ao montar já gravando, obtido ${singleFetch}`);
    if (liveDefaultOff !== 1) throw new Error("Legenda ao vivo deveria nascer desligada (D-129)");
    if (jargonHits !== 0) throw new Error("Texto principal ainda contém jargão técnico (U-214)");

    return { active_mount_devices_fetches: singleFetch, live_default_off: liveDefaultOff, jargon_hits: jargonHits };
  } finally {
    window.fetch = origFetch;
  }
}
