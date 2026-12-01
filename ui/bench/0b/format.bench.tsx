import { dateGroup, formatDate, formatShortDate, plural, relativeDue } from "../../src/lib/format";
import type { BenchContext } from "../harness";

// Bench 0B.3: mede 500 formatações de data com Intl reutilizado no módulo (alvo <= 5 ms)
export default async function run(ctx: BenchContext): Promise<Record<string, number>> {
  const dates: string[] = [];
  const base = Date.UTC(2026, 10, 1, 9, 0, 0);
  for (let i = 0; i < 500; i++) {
    dates.push(new Date(base + i * 3_600_000).toISOString());
  }

  // Aquecimento leve do JIT
  formatDate(dates[0]);
  formatShortDate(dates[0]);
  relativeDue("2026-11-25");
  dateGroup(dates[0]);
  plural(3, "item", "itens");

  let checksum = 0;
  const format_500_dates_ms = await ctx.measureMs(() => {
    for (const iso of dates) {
      checksum += formatDate(iso).length;
    }
  });

  const format_500_short_and_groups_ms = await ctx.measureMs(() => {
    for (const iso of dates) {
      checksum += formatShortDate(iso).length + dateGroup(iso).length;
    }
  });

  if (checksum <= 0) throw new Error("checksum inválido");
  if (format_500_dates_ms > 5) {
    throw new Error(`0B.3 acima do alvo: ${format_500_dates_ms} ms > 5 ms`);
  }
  return { format_500_dates_ms, format_500_short_and_groups_ms };
}
