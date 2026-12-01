import React from "react";
import type { ActionProposalItem, MeetingItem, PersonItem, ReviewVoiceItem } from "../../src/api/types";
import { ActionProposalsBanner } from "../../src/components/ActionProposalsBanner";
import { EnrollRangeModal } from "../../src/components/EnrollRangeModal";
import { InlineReviewPanel } from "../../src/components/InlineReviewPanel";
import { dateGroup } from "../../src/lib/format";
import { MeetingsPage } from "../../src/pages/MeetingsPage";
import type { BenchContext } from "../harness";

function makeSyntheticMeetings(count: number): { meetings: MeetingItem[]; expectedGroups: string[] } {
  const now = new Date();
  const baseOffsets = [0, 1, 3, 12, 45];
  const sampleDates = baseOffsets.map((d) => new Date(now.getFullYear(), now.getMonth(), now.getDate() - d, 10, 0, 0).toISOString());
  const expectedSet = new Set(sampleDates.map((iso) => dateGroup(iso)));
  const order = ["Hoje", "Ontem", "Esta semana", "Este mês", "Antes"];
  const expectedGroups = order.filter((g) => expectedSet.has(g as ReturnType<typeof dateGroup>));

  const meetings: MeetingItem[] = Array.from({ length: count }, (_, idx) => ({
    id: idx + 1,
    title: `Reunião de Produto #${idx + 1}`,
    title_user: null,
    title_llm: null,
    started_at: sampleDates[idx % sampleDates.length],
    duration_ms: 1_800_000,
    status: idx % 3 === 0 ? "processada" : "revisada",
    platform: "ms-teams.exe",
    language: "pt-BR",
    cost_usd: 0.04,
    pending_voices: idx % 10 === 0 ? 1 : 0,
    participants: ["Ana Silva — Produto", "Bruno Souza — Engenharia", "Carla Lima — Design"],
    has_screen: idx % 4 === 0,
    pre_summary: "Alinhamento de entregas e próximos passos.",
  }));
  return { meetings, expectedGroups };
}

function makePeople(): PersonItem[] {
  return [{
    id: 1, name: "Ana Silva", email: "", role: "Produto", company: "Alfa", notes: "",
    is_me: false, meetings_count: 5, samples_count: 2, threshold: null, sample_cluster_id: null, sample_meeting_id: null,
  }];
}

async function verifyReviewAndModals(ctx: BenchContext, people: PersonItem[], meetings: MeetingItem[]): Promise<void> {
  const items: ReviewVoiceItem[] = [
    {
      cluster_id: 1, label: "SPEAKER_01", display_name: "Voz 1", channel: "R", status: "pendente", pending: true,
      speech_ms: 45_000, minutes_text: "0:45", person_id: 1, person_name: "Ana Silva", similarity: 0.81, margin: 0.09,
      merged_into: null, has_centroid: false, learned: false, llm_person_id: null, llm_name: "Ana Silva",
      llm_confidence: 0.85, llm_text: "Citada como Ana na fala.", llm_evidence: [], summary: "Comentou sobre o cronograma.",
    },
  ];
  const proposals: ActionProposalItem[] = [
    { action_id: 1, status: "aberta", reason: "Confirmada na gravação.", text: "Enviar ata", owner: "Ana", segments: [{ segment_id: 1, t_start_ms: 12_000 }] },
  ];
  const mounted = await ctx.mount(
    React.createElement("div", null,
      React.createElement(InlineReviewPanel, { meetingId: 1, items, people, onUpdated: () => {}, onClose: () => {} }),
      React.createElement(ActionProposalsBanner, { proposals, onAccept: async () => {}, onIgnore: async () => {}, onSeek: () => {} }),
      React.createElement(EnrollRangeModal, { people, meetings, onEnqueued: () => {}, onClose: () => {} }),
    ),
  );
  const txt = ctx.rootEl.textContent || "";
  mounted.unmount();
  if (!txt.includes("1 voz para confirmar")) throw new Error("Plural do InlineReviewPanel incorreto");
  if (!txt.includes("Ações anteriores possivelmente concluídas")) throw new Error("ActionProposalsBanner não renderizou");
  if (!txt.includes("Cadastrar voz de trecho livre")) throw new Error("EnrollRangeModal não renderizou");
}

// Bench 1G.1/1G.2: valida agrupamento por data, ListRow memoizada, botão secundário e componentes de revisão (F6.3, 1G)
export default async function run(ctx: BenchContext): Promise<Record<string, number>> {
  const { meetings, expectedGroups } = makeSyntheticMeetings(200);
  const people = makePeople();
  const renderPage = (rate: number) => React.createElement(MeetingsPage, {
    meetings, people, selectedId: null, initialSeekMs: null, playbackRate: rate,
    onChangeRate: () => {}, onSelectMeeting: () => {}, onNewRecording: () => {}, onRefresh: () => {},
  });

  const t0 = performance.now();
  const profiled = await ctx.mountProfiled("meetings-1g", () => renderPage(1));
  const mountMs = Number((performance.now() - t0).toFixed(2));

  const headings = Array.from(ctx.rootEl.querySelectorAll("section[aria-label] h2")).map((el) => el.textContent?.trim() || "");
  if (JSON.stringify(headings) !== JSON.stringify(expectedGroups)) {
    throw new Error(`Grupos inesperados: ${JSON.stringify(headings)} vs ${JSON.stringify(expectedGroups)}`);
  }

  const newRecBtn = Array.from(ctx.rootEl.querySelectorAll("button")).find((b) => b.textContent?.includes("Nova gravação"));
  if (!newRecBtn || newRecBtn.className.includes("bg-[var(--accent)]")) {
    throw new Error("Botão Nova gravação deveria ser secundário (U-210)");
  }

  const wrapper = ctx.rootEl.firstElementChild?.firstElementChild as HTMLElement | null;
  const maxWidth = wrapper ? parseFloat(getComputedStyle(wrapper).maxWidth) : 0;
  if (maxWidth !== 1200) throw new Error(`max-width esperado 1200px, obtido ${maxWidth}`);

  const rowsCount = ctx.rootEl.querySelectorAll("section[aria-label] button").length;
  profiled.resetStats();
  const t1 = performance.now();
  await profiled.rerender(() => renderPage(1.5));
  const rerenderMs = Number((performance.now() - t1).toFixed(2));
  const rerenderCount = profiled.renders();
  profiled.unmount();

  await verifyReviewAndModals(ctx, people, meetings.slice(0, 3));
  return { mount_ms: mountMs, rerender_ms: rerenderMs, rerender_count: rerenderCount, groups_count: headings.length, rows_count: rowsCount, max_width_px: maxWidth };
}
