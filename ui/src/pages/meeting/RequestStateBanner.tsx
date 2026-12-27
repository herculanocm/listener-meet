import { AlertTriangle, Clock, Loader2, Play, RefreshCw, Sparkles, Users } from "lucide-react";
import type { LlmRequestStateItem, MeetingDetail } from "../../api/types";
import { Badge, Button } from "../../components/Primitives";
import { plural } from "../../lib/format";
import type { RequestGenOptions } from "./useMeetingActions";

export type RequestGenWithMode = (species: "minutes" | "summary", opts?: RequestGenOptions) => void;

const SPECIES_LABELS: Record<"minutes" | "summary", string> = {
  minutes: "Ata e ações",
  summary: "Resumo executivo",
};

const ROW_CLS = "flex flex-wrap items-center justify-between gap-2 rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-surface)] px-3.5 py-2.5 text-xs leading-4";

function FailedRequestRow({
  species, label, item, onRetry,
}: {
  species: "minutes" | "summary"; label: string; item: LlmRequestStateItem; onRetry: () => void;
}) {
  const hasCustom = Boolean(item.custom && item.custom.length > 0);
  return (
    <div data-testid={`request-state-${species}`} className={ROW_CLS}>
      <div className="space-y-1 text-[var(--text)]">
        <div className="inline-flex flex-wrap items-center gap-2">
          <Badge tone="danger"><AlertTriangle className="mr-1 inline h-3 w-3" /> Falhou</Badge>
          <span><strong>{label}:</strong> {item.error || "falha ao gerar na última tentativa."}</span>
        </div>
        {hasCustom && (
          <p className="text-[var(--text-muted)]">
            Prompt personalizado ativo — se o erro persistir, restaure o padrão em Configurações &rarr; Prompts.
          </p>
        )}
      </div>
      <Button size="sm" variant="secondary" data-testid={`request-retry-${species}`} onClick={onRetry}>
        <RefreshCw className="h-3.5 w-3.5" /> Tentar de novo
      </Button>
    </div>
  );
}

function PendingRequestRow({
  species, label, pendingVoices, canForceNow, waitingTranscription, onForceNow,
}: {
  species: "minutes" | "summary"; label: string; pendingVoices: number;
  canForceNow: boolean; waitingTranscription: boolean; onForceNow: () => void;
}) {
  return (
    <div data-testid={`request-state-${species}`} className={ROW_CLS}>
      <span className="inline-flex flex-wrap items-center gap-2 text-[var(--text)]">
        <Badge tone="warning"><Clock className="mr-1 inline h-3 w-3" /> Aguardando</Badge>
        <span>
          <strong>{label}:</strong>{" "}
          {canForceNow
            ? `pedido aguardando confirmação de ${plural(pendingVoices, "voz pendente", "vozes pendentes")}.`
            : waitingTranscription
              ? "pedido aguardando o término da transcrição na fila."
              : "pedido registrado na fila."}
        </span>
      </span>
      {canForceNow && (
        <Button size="sm" variant="secondary" data-testid={`request-force-now-${species}`} onClick={onForceNow}>
          <Sparkles className="h-3.5 w-3.5" /> Gerar agora mesmo assim
        </Button>
      )}
    </div>
  );
}

function SingleRequestStateRow({
  species, item, pendingVoices, canForceNow, waitingTranscription, baseOpts, onRequestGen,
}: {
  species: "minutes" | "summary"; item: LlmRequestStateItem; pendingVoices: number;
  canForceNow: boolean; waitingTranscription: boolean;
  baseOpts?: RequestGenOptions; onRequestGen: RequestGenWithMode;
}) {
  const label = SPECIES_LABELS[species];
  const forceNow = () => onRequestGen(species, { ...baseOpts, mode: "now" });

  if (item.state === "gerando") {
    return (
      <div data-testid={`request-state-${species}`} className={ROW_CLS}>
        <span className="inline-flex items-center gap-2 text-[var(--text)]">
          <Badge tone="info"><Loader2 className="mr-1 inline h-3 w-3 animate-spin" /> Gerando</Badge>
          <span><strong>{label}:</strong> geração em andamento na fila leve.</span>
        </span>
      </div>
    );
  }
  if (item.state === "pedido") {
    return (
      <PendingRequestRow
        species={species} label={label} pendingVoices={pendingVoices}
        canForceNow={canForceNow} waitingTranscription={waitingTranscription} onForceNow={forceNow}
      />
    );
  }
  if (item.state === "falhou") {
    return <FailedRequestRow species={species} label={label} item={item} onRetry={forceNow} />;
  }
  if (item.state === "desatualizado") {
    const reasons = item.reasons.length > 0 ? item.reasons.join(", ") : "dados alterados";
    return (
      <div data-testid={`request-state-${species}`} className={ROW_CLS}>
        <span className="inline-flex flex-wrap items-center gap-2 text-[var(--text)]">
          <Badge tone="warning">Desatualizado</Badge>
          <span><strong>{label}:</strong> mudou ({reasons}) desde a última geração.</span>
        </span>
        <Button size="sm" variant="secondary" data-testid={`request-refresh-${species}`} onClick={forceNow}>
          <RefreshCw className="h-3.5 w-3.5" /> Atualizar
        </Button>
      </div>
    );
  }
  return null;
}

export function ProcessingAndVoiceBanner({
  detail, transcriptCount, onKickQueue, onOpenReview,
}: {
  detail: MeetingDetail; transcriptCount: number; onKickQueue: () => void; onOpenReview?: () => void;
}) {
  const unindexed = (detail.status === "gravada" || detail.status === "interrompida") && transcriptCount === 0;
  if (!unindexed) return null;
  if (detail.total_voices > 0) {
    return (
      <div
        data-testid="early-voice-review-banner"
        className="flex flex-wrap items-center justify-between gap-2 rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-surface)] px-4 py-3 text-xs leading-4"
      >
        <span className="text-[var(--text)]">
          <strong>{plural(detail.total_voices, "voz separada", "vozes separadas")}</strong> — você já pode ouvir trechos de 5 s e confirmar quem falou enquanto o Whisper termina a transcrição.
        </span>
        {onOpenReview && (
          <Button size="sm" variant="primary" data-testid="early-voice-review-btn" onClick={onOpenReview}>
            <Users className="h-3.5 w-3.5" /> Revisar vozes agora
          </Button>
        )}
      </div>
    );
  }
  return (
    <div className="flex flex-wrap items-center justify-between gap-2 rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-surface)] px-4 py-3 text-xs leading-4">
      <span className="text-[var(--text)]">Aguardando processamento na fila (diarização, vozes e transcrição).</span>
      <Button size="sm" variant="primary" onClick={onKickQueue}><Play className="h-3.5 w-3.5" /> Processar agora</Button>
    </div>
  );
}

export function RequestStatesStack({
  detail, minutesOpts, onRequestGen,
}: {
  detail: MeetingDetail; minutesOpts: RequestGenOptions; onRequestGen: RequestGenWithMode;
}) {
  const minState = detail.request_states?.minutes;
  const sumState = detail.request_states?.summary;
  const activeStates = (["minutes", "summary"] as const).filter((sp) => {
    const st = detail.request_states?.[sp]?.state;
    return st === "gerando" || st === "pedido" || st === "falhou" || st === "desatualizado";
  });
  if (activeStates.length === 0) return null;
  const processedReady = (detail.status === "processada" || detail.status === "revisada") && !detail.pending_language;
  const canForceNow = processedReady && detail.pending_voices > 0;
  const waitingTranscription = !processedReady;
  return (
    <div className="space-y-2" data-testid="request-states-stack">
      {minState && (
        <SingleRequestStateRow
          species="minutes" item={minState} pendingVoices={detail.pending_voices}
          canForceNow={canForceNow} waitingTranscription={waitingTranscription}
          baseOpts={minutesOpts} onRequestGen={onRequestGen}
        />
      )}
      {sumState && (
        <SingleRequestStateRow
          species="summary" item={sumState} pendingVoices={detail.pending_voices}
          canForceNow={canForceNow} waitingTranscription={waitingTranscription}
          baseOpts={minutesOpts} onRequestGen={onRequestGen}
        />
      )}
    </div>
  );
}
