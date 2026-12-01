import React, { Profiler } from "react";
import type { TranscriptRow } from "../../src/api/types";
import { speakerColorsByOrder } from "../../src/lib/format";
import { createPlayerTimeStore, findActiveSegmentId } from "../../src/pages/meeting/playerTimeStore";
import { TranscriptList } from "../../src/pages/meeting/TranscriptPanel";
import type { BenchContext } from "../harness";

function buildRows(count: number): TranscriptRow[] {
  const speakers = [
    { name: "Ana Lima", role: "Gerente de Produto", ch: "R" },
    { name: "Você", role: "Engenharia", ch: "L" },
    { name: "Bruno Reis", role: "Arquitetura", ch: "R" },
    { name: "Carla Dias", role: "Design", ch: "R" },
  ];
  const rows: TranscriptRow[] = [];
  for (let i = 0; i < count; i++) {
    const sp = speakers[i % speakers.length];
    const startMs = i * 4000;
    const endMs = startMs + 3600;
    const mm = String(Math.floor(startMs / 60_000)).padStart(2, "0");
    const ss = String(Math.floor((startMs % 60_000) / 1000)).padStart(2, "0");
    rows.push({
      segment_id: i + 1,
      channel: sp.ch,
      t_start_ms: startMs,
      t_end_ms: endMs,
      stamp: `${mm}:${ss}`,
      name: sp.name,
      role: sp.role,
      person_id: (i % speakers.length) + 1,
      text: `Fala sintética ${i + 1} para validar renderização compacta e busca binária O(log n).`,
      text_original: `Fala sintética ${i + 1}.`,
      text_llm: null,
      play_from_ms: startMs,
    });
  }
  return rows;
}

function median(values: number[]): number {
  const sorted = [...values].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 === 1 ? sorted[mid] : Number(((sorted[mid - 1] + sorted[mid]) / 2).toFixed(3));
}

async function measureTimeUpdates(
  ctx: BenchContext,
  rows: TranscriptRow[],
  store: ReturnType<typeof createPlayerTimeStore>,
  getStats: () => { commits: number; durations: number[] },
  resetStats: () => void,
) {
  resetStats();
  for (let step = 1; step <= 25; step++) {
    const targetMs = step * 120_000 + 800;
    store.setTime(targetMs);
    await ctx.nextFrame();
    const activeNow = Array.from(ctx.rootEl.querySelectorAll('[data-active="true"]')).map((el) => Number(el.getAttribute("data-segment-id")));
    const expected = findActiveSegmentId(rows, targetMs);
    if (activeNow.length !== 1 || activeNow[0] !== expected) {
      throw new Error(`Passo ${step}: ativo=${JSON.stringify(activeNow)}, esperado=${expected}`);
    }
  }
  const { commits: commitsOnSegmentChanges, durations } = getStats();
  const sameSegMs = 25 * 120_000 + 1200;
  for (let i = 0; i < 10; i++) store.setTime(sameSegMs + i * 100);
  await ctx.nextFrame();
  const commitsOnSameSegment = getStats().commits - commitsOnSegmentChanges;
  return { commitsOnSegmentChanges, commitsOnSameSegment, timeupdate_median_ms: Number(median(durations).toFixed(3)) };
}

// Bench 1F.3 (Critério 13): 3.000 falas com store externo, busca binária e React.memo
export default async function run(ctx: BenchContext): Promise<Record<string, number>> {
  const rows = buildRows(3000);
  const colors = speakerColorsByOrder(rows.map((r) => r.name));
  if (colors.get("Ana Lima") !== "var(--speaker-0)" || colors.get("Você") !== "var(--speaker-1)") {
    throw new Error("U-211 falhou: ordem de cores dos falantes incorreta");
  }
  if (findActiveSegmentId(rows, 1500 * 4000 + 500) !== 1501) throw new Error("Busca binária falhou");

  const store = createPlayerTimeStore();
  let commitCount = 0;
  const reactDurations: number[] = [];
  const onRender: React.ProfilerOnRenderCallback = (_id, _phase, actualDuration) => {
    commitCount += 1;
    reactDurations.push(actualDuration);
  };

  let mounted: Awaited<ReturnType<BenchContext["mount"]>> | null = null;
  const mount_3000_ms = await ctx.measureMs(async () => {
    mounted = await ctx.mount(
      React.createElement(Profiler, { id: "transcript-3000", onRender },
        React.createElement(TranscriptList, { rows, speakerColors: colors, timeStore: store, onSeek: () => {}, onEnroll: () => {} }),
      ),
    );
  });

  const stats = await measureTimeUpdates(
    ctx, rows, store,
    () => ({ commits: commitCount, durations: [...reactDurations] }),
    () => { commitCount = 0; reactDurations.length = 0; },
  );
  mounted!.unmount();

  if (stats.commitsOnSegmentChanges !== 25) throw new Error(`Esperados 25 commits, obtidos ${stats.commitsOnSegmentChanges}`);
  if (stats.commitsOnSameSegment !== 0) throw new Error(`Ticks na mesma fala geraram ${stats.commitsOnSameSegment} commits`);
  if (mount_3000_ms > 150) throw new Error(`Montagem acima do alvo (<= 150 ms): ${mount_3000_ms} ms`);
  if (stats.timeupdate_median_ms > 3) throw new Error(`timeupdate mediana acima do alvo (<= 3 ms): ${stats.timeupdate_median_ms} ms`);

  return {
    mount_3000_ms,
    timeupdate_median_ms: stats.timeupdate_median_ms,
    commits_on_25_changes: stats.commitsOnSegmentChanges,
    commits_on_same_segment: stats.commitsOnSameSegment,
  };
}
