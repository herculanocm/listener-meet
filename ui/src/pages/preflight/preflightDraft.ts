// Rascunho em memória do Pré-voo: preserva campos ao trocar de seção no Workspace sem gravar em disco (F6.7, CP3, CP9)
export type AutoTitleSource = "window" | "calendar";

export interface PreflightDraftState {
  title: string;
  titleAutoValue: string | null;
  titleAutoSource: AutoTitleSource | null;
  participants: string;
  participantsAutoValue: string | null;
  goal: string;
  glossary: string;
  language: string;
  minutesTemplate: string;
  seriesId: number | null;
  inRoom: boolean;
  recordScreen: boolean;
  micId: string;
  sourceKind: "app" | "system";
  sourcePid: number | null;
  sourceExe: string;
  sourceLabel: string;
  monitorKey: string;
}

function emptyDraft(): PreflightDraftState {
  return {
    title: "",
    titleAutoValue: null,
    titleAutoSource: null,
    participants: "",
    participantsAutoValue: null,
    goal: "",
    glossary: "",
    language: "pt-BR",
    minutesTemplate: "padrao",
    seriesId: null,
    inRoom: false,
    recordScreen: false,
    micId: "follow",
    sourceKind: "system",
    sourcePid: null,
    sourceExe: "",
    sourceLabel: "Sistema inteiro",
    monitorKey: "",
  };
}

let draftStore: PreflightDraftState = emptyDraft();

export function getPreflightDraft(): PreflightDraftState {
  return draftStore;
}

export function patchPreflightDraft(patch: Partial<PreflightDraftState>): void {
  draftStore = { ...draftStore, ...patch };
}

export function resetPreflightDraft(): void {
  draftStore = emptyDraft();
}
