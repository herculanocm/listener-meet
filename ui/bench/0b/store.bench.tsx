import React from "react";
import { recordingStore, useRecording } from "../../src/state/recording";
import type { BenchContext } from "../harness";

function StatusLabel() {
  const state = useRecording((s) => s.state);
  return React.createElement("span", null, state);
}

function ElapsedClock() {
  const elapsed = useRecording((s) => s.elapsed_s ?? 0);
  return React.createElement("span", null, String(elapsed));
}

// Bench 0B.4: garante que 10 recording.tick não re-renderizam quem lê apenas state (alvo: 0 renders)
export default async function run(ctx: BenchContext): Promise<Record<string, number>> {
  recordingStore.set({
    state: "recording",
    active: true,
    meeting_id: 1,
    elapsed_s: 0,
    levels: { L: 0.1, R: 0.1 },
    health: { L: "ok", R: "ok" },
    paused: false,
    muted: false,
    markers: 0,
  });

  const statusProf = await ctx.mountProfiled("status-label", () => React.createElement(StatusLabel));
  const clockProf = await ctx.mountProfiled("elapsed-clock", () => React.createElement(ElapsedClock));

  statusProf.resetStats();
  clockProf.resetStats();

  for (let i = 1; i <= 10; i++) {
    recordingStore.set((cur) => ({
      ...cur,
      elapsed_s: i,
      levels: { L: 0.1 + i * 0.01, R: 0.1 },
    }));
  }
  await ctx.flush();

  const status_renders_on_10_ticks = statusProf.renders();
  const clock_renders_on_10_ticks = clockProf.renders();

  statusProf.unmount();
  clockProf.unmount();

  if (status_renders_on_10_ticks !== 0) {
    throw new Error(`0B.4 falhou: StatusLabel re-renderizou ${status_renders_on_10_ticks}x`);
  }
  if (clock_renders_on_10_ticks === 0) {
    throw new Error("0B.4 falhou: ElapsedClock não atualizou com elapsed_s");
  }
  return { status_renders_on_10_ticks, clock_renders_on_10_ticks };
}
