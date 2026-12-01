import React from "react";
import { Button, Card, LevelMeter, Skeleton, InlineError, ListRow, SplitPane } from "../../src/components/Primitives";
import { dateGroup, plural, relativeDue, speakerColorsByOrder } from "../../src/lib/format";
import { clearResourceCache, invalidate, useResource } from "../../src/lib/useResource";
import type { BenchContext } from "../harness";

function ResourceProbe({ rKey, fetcher }: { rKey: string; fetcher: (s: AbortSignal) => Promise<string> }) {
  const res = useResource(rKey, fetcher);
  return React.createElement("div", { "data-testid": "res", "data-loading": String(res.loading) }, res.data ?? "empty");
}

async function checkPrimitives(ctx: BenchContext) {
  const mounted = await ctx.mount(
    React.createElement(
      "div",
      null,
      React.createElement(Button, { size: "sm", id: "b-sm" }, "Pequeno"),
      React.createElement(Button, { size: "md", id: "b-md" }, "Médio"),
      React.createElement(Button, { size: "lg", id: "b-lg" }, "Grande"),
      React.createElement(Card, { title: "Cartão" }, React.createElement(LevelMeter, { value: 0.8 })),
      React.createElement(Skeleton, { lines: 2 }),
      React.createElement(InlineError, { message: "Falha", onRetry: () => {} }),
      React.createElement(ListRow, { title: "Linha" }),
      React.createElement(SplitPane, { ratio: 0.58, onChange: () => {}, left: "E", right: "D" }),
    ),
  );
  const smH = Math.round(document.getElementById("b-sm")!.getBoundingClientRect().height);
  const mdH = Math.round(document.getElementById("b-md")!.getBoundingClientRect().height);
  const lgH = Math.round(document.getElementById("b-lg")!.getBoundingClientRect().height);
  const cardRadius = getComputedStyle(ctx.rootEl.querySelector("section")!).borderRadius;
  const meterBar = ctx.rootEl.querySelector("[role='meter'] > div") as HTMLElement | null;
  const levelVar = meterBar?.style.getPropertyValue("--level");
  mounted.unmount();
  if (smH !== 24 || mdH !== 32 || lgH !== 40) throw new Error(`Alturas de Button inválidas: ${smH}/${mdH}/${lgH}`);
  if (cardRadius !== "8px") throw new Error(`Raio do Card esperado 8px, obtido ${cardRadius}`);
  if (!levelVar) throw new Error("LevelMeter sem variável CSS --level");
  return { smH, mdH, lgH };
}

async function checkResourceAndFormat(ctx: BenchContext): Promise<number> {
  let abortedCount = 0;
  let calls = 0;
  const fetcher = (signal: AbortSignal) =>
    new Promise<string>((resolve, reject) => {
      const id = ++calls;
      signal.addEventListener("abort", () => { abortedCount += 1; reject(new DOMException("Aborted", "AbortError")); });
      setTimeout(() => resolve(`ok-${id}`), id === 1 ? 80 : 10);
    });
  const resMount = await ctx.mount(React.createElement(ResourceProbe, { rKey: "meetings:1", fetcher }));
  await resMount.rerender(React.createElement(ResourceProbe, { rKey: "meetings:2", fetcher }));
  await new Promise((r) => setTimeout(r, 40));
  await ctx.flush();
  const txtAfterKeyChange = ctx.rootEl.querySelector("[data-testid='res']")?.textContent;
  invalidate("meetings:");
  await new Promise((r) => setTimeout(r, 40));
  await ctx.flush();
  const txtAfterInvalidate = ctx.rootEl.querySelector("[data-testid='res']")?.textContent;
  resMount.unmount();
  if (abortedCount < 1 || txtAfterKeyChange !== "ok-2" || txtAfterInvalidate !== "ok-3") {
    throw new Error(`useResource falhou: aborted=${abortedCount}, k2=${txtAfterKeyChange}, inv=${txtAfterInvalidate}`);
  }
  const sp = speakerColorsByOrder(["Ana", "Bruno", "Ana", "Carla"]);
  if (sp.get("Ana") !== "var(--speaker-0)" || sp.get("Bruno") !== "var(--speaker-1)" || sp.get("Carla") !== "var(--speaker-2)") {
    throw new Error("speakerColorsByOrder fora da ordem esperada");
  }
  if (plural(1, "voz", "vozes") !== "1 voz" || plural(2, "voz", "vozes") !== "2 vozes") throw new Error("plural falhou");
  const now = new Date();
  const todayIso = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
  if (relativeDue(todayIso) !== "hoje" || dateGroup(todayIso) !== "Hoje") throw new Error("relativeDue/dateGroup para hoje falhou");
  return abortedCount;
}

// Bench 0B.5/0B.8/Contrato 3/16: valida medidas dos primitivos, useResource (abort/cache) e utilitários PT-BR
export default async function run(ctx: BenchContext): Promise<Record<string, number>> {
  clearResourceCache();
  const { smH, mdH, lgH } = await checkPrimitives(ctx);
  const abortedCount = await checkResourceAndFormat(ctx);
  return { button_sm_px: smH, button_md_px: mdH, button_lg_px: lgH, card_radius_px: 8, aborted_on_key_change: abortedCount };
}
