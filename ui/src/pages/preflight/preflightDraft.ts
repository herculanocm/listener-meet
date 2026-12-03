// Rascunho em memória do Pré-voo: preserva campos ao trocar de seção no Workspace sem gravar em disco (F6.7, CP3, CP9)
export interface PreflightDraftState {
  title: string;
  participants: string;
  goal: string;
  glossary: string;
  language: string;
  inRoom: boolean;
  liveEnabled: boolean | null;
  livePartial: boolean | null;
  suggestEnabled: boolean | null;
  recordScreen: boolean;
  touchedLive: boolean;
  touchedPartial: boolean;
  touchedSuggest: boolean;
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
    participants: "",
    goal: "",
    glossary: "",
    language: "pt-BR",
    inRoom: false,
    liveEnabled: null,
    livePartial: null,
    suggestEnabled: null,
    recordScreen: false,
    touchedLive: false,
    touchedPartial: false,
    touchedSuggest: false,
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
