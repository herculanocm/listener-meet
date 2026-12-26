// Rascunho em memória do Pré-voo: preserva campos ao trocar de seção no Workspace sem gravar em disco (F6.7, CP3, CP9)
export type AutoTitleSource = "window" | "calendar";

export interface PreflightDraftState {
  title: string;
  clearedFor: string | null;
  titleAutoValue: string | null;
  titleAutoSource: AutoTitleSource | null;
  participants: string;
  participantsAutoIds: number[] | null;
  participantsEdited: boolean;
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
    clearedFor: null,
    titleAutoValue: null,
    titleAutoSource: null,
    participants: "",
    participantsAutoIds: null,
    participantsEdited: false,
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
