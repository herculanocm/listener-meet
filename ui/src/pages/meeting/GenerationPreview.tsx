import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { api, onEvent } from "../../api/client";
import type { GenerationPreview, ScreenSelection } from "../../api/types";
import { Button, InlineError, Skeleton } from "../../components/Primitives";
import { formatDuration, plural } from "../../lib/format";
import { useDialogA11y } from "../../lib/keyboard";
import type { RequestGenFn } from "./MeetingDocPanel";
import type { RequestGenOptions } from "./useMeetingActions";

type Species = "minutes" | "summary";
type Intent = { mid: number; species: Species; opts: RequestGenOptions };
type Remembered = React.MutableRefObject<ScreenSelection | undefined>;
type Send = (species: Species, selection?: ScreenSelection) => void;
const labels = { minutes: "Ata", executive: "Resumo executivo", pre_summary: "Pré-resumo" };
const currency = new Intl.NumberFormat("pt-BR", { style: "currency", currency: "USD", maximumFractionDigits: 6 });

function usePreviewData(mid: number, species: Species, visual: boolean) {
  const [data, setData] = useState<GenerationPreview>();
  const [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    const invalidate = () => {
      controller.abort();
      setData(undefined);
      setError("A origem ou a configuração mudou. Atualize a prévia para conferir o envio.");
    };
    const off = [
      onEvent("settings.changed", invalidate), onEvent("resync", invalidate),
      onEvent("meetings.changed", (event) => { if (event.meeting_id === mid) invalidate(); }),
    ];
    const params = new URLSearchParams({ species, include_screen: visual ? "1" : "0" });
    api.get<GenerationPreview>(`/api/meetings/${mid}/generate-preview?${params}`, { signal, timeoutMs: null })
      .then((value) => { if (!signal.aborted) setData(value); })
      .catch(() => { if (!signal.aborted) setError("Não foi possível preparar a prévia local."); });
    return () => { controller.abort(); off.forEach((unsubscribe) => unsubscribe()); };
  }, [mid, species, visual]);
  return { data, error };
}

function FramePicker({ data, selected, change, loaded, failed }: {
  data: GenerationPreview; selected: number[]; change: (ids: number[]) => void;
  loaded: () => void; failed: () => void;
}) {
  return (
    <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,180px),1fr))] gap-3">
      {data.frames.map((frame) => {
        const active = selected.includes(frame.idx);
        const time = formatDuration(frame.t_ms);
        return (
          <label key={frame.idx} className={`cursor-pointer rounded-lg border p-1.5 ${active
            ? "border-[var(--accent)] bg-[var(--accent-soft)]" : "border-[var(--border)]"}`}>
            <img src={`data:image/jpeg;base64,${frame.jpeg}`} alt={`Quadro em ${time}`} draggable={false}
              onLoad={loaded} onError={failed} className="aspect-video w-full rounded object-contain" />
            <span className="mt-1.5 flex items-center gap-2 text-xs">
              <input type="checkbox" aria-label={`Incluir quadro em ${time}`} checked={active}
                className="accent-[var(--accent)]" onChange={() => change(active
                  ? selected.filter((i) => i !== frame.idx) : [...selected, frame.idx].sort((a, b) => a - b))} />
              {time} · {active ? "Incluído" : "Retirado"}
            </span>
          </label>
        );
      })}
    </div>
  );
}

function PreviewContent({ data, send, memory }: {
  data: GenerationPreview; send: (choice?: ScreenSelection) => void; memory: Remembered;
}) {
  const [selected, setSelected] = useState(() => {
    const previous = memory.current;
    if (!previous) return data.frames.map((frame) => frame.idx);
    return previous.version === data.version ? previous.chapters : [];
  });
  function change(ids: number[]) {
    memory.current = { version: data.version, chapters: ids };
    setSelected(ids);
  }
  const [loaded, setLoaded] = useState(0);
  const [failed, setFailed] = useState(false);
  const total = data.frames.length;
  const supported = data.capable && Boolean(data.models.minutes);
  return (
    <>
      <div className="min-h-0 space-y-3 overflow-y-auto px-5 pb-3 text-sm">
        <div className="space-y-1 break-words rounded-lg bg-[var(--bg-layer)] p-3">
          <strong>{data.provider || "Sem provedor ativo"}</strong>
          {Object.entries(labels).map(([key, label]) => {
            const model = data.models[key as keyof typeof labels];
            return model && <p key={key}>{label} · {model}</p>;
          })}
        </div>
        {total > 0 ? <>
          <p>Desmarque os quadros que deseja retirar deste pedido. A gravação original será preservada.</p>
          {memory.current && memory.current.version !== data.version &&
            <p role="status">A prévia mudou. Selecione novamente os quadros que deseja enviar.</p>}
          <FramePicker data={data} selected={selected} change={change}
            loaded={() => setLoaded((n) => n + 1)} failed={() => setFailed(true)} />
          {failed && <InlineError message="Falha ao exibir os quadros. Atualize a prévia ou envie só texto." />}
        </> : <p>{!data.models.minutes ? "O resumo usará a ata existente ou já solicitada."
          : !supported ? "O modelo não aceita imagens." : "Nenhum quadro incluído neste pedido."}</p>}
      </div>
      <PreviewFooter data={data} send={send} selected={selected} ready={supported && !failed && loaded === total} />
    </>
  );
}

function PreviewFooter({ data, selected, ready, send }: {
  data: GenerationPreview; selected: number[]; ready: boolean; send: (choice?: ScreenSelection) => void;
}) {
  const total = data.frames.length;
  const cost = data.costs[selected.length];
  return (
    <div className="space-y-3 border-t border-[var(--border)] px-5 py-4">
      <div className="flex flex-wrap justify-between gap-2 text-sm" aria-live="polite">
        <strong>{selected.length ? `Texto e imagens · ${selected.length} de ${total} quadros` : "Somente texto"}</strong>
        <span data-testid="preview-cost">{cost == null ? "Estimativa indisponível" :
          `Estimativa${data.by_duration ? " pela duração" : ""} · ${currency.format(cost)}`}</span>
      </div>
      <div className="flex flex-wrap justify-end gap-2">
        <Button onClick={() => send()} disabled={!data.provider}>Enviar só texto</Button>
        {total > 0 && <Button variant="primary" data-testid="preview-send" onClick={() => send({ version: data.version, chapters: selected })}
          disabled={!ready || !selected.length}>
          Enviar com {plural(selected.length, "quadro", "quadros")}
        </Button>}
      </div>
    </div>
  );
}

function PreviewBody({ intent, species, send, memory }: { intent: Intent; species: Species; send: Send; memory: Remembered }) {
  const { data, error } = usePreviewData(intent.mid, species, Boolean(intent.opts.include_screen));
  if (error) return <div className="p-5"><InlineError message={error} /></div>;
  if (!data) return <div role="status" className="p-5">Preparando a prévia local…<Skeleton lines={3} /></div>;
  return <PreviewContent data={data} memory={memory} send={(selection) => send(species, selection)} />;
}

function PreviewDialog({ intent, cancel, send }: { intent: Intent; cancel: () => void; send: Send }) {
  const ref = useRef<HTMLDivElement>(null);
  const memory = useRef<ScreenSelection | undefined>(intent.opts.screen_selection);
  const [species, setSpecies] = useState(intent.species);
  const [refresh, setRefresh] = useState(0);
  useDialogA11y(ref, cancel);
  return createPortal(
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-[var(--scrim)] p-3">
      <div ref={ref} role="dialog" aria-modal="true" aria-labelledby="preview-title" tabIndex={-1} data-testid="generation-preview"
        className="flex max-h-full w-full max-w-3xl flex-col rounded-lg bg-[var(--bg-surface)] text-[var(--text)] shadow-[var(--shadow-float)]">
        <header className="flex flex-wrap items-center justify-between gap-2 px-5 py-4">
          <h2 id="preview-title" className="type-subtitle">Prévia do envio à IA · {species === "minutes" ? "Ata" : "Resumo"}</h2>
          <div className="flex flex-wrap gap-2">
            <Button size="sm" onClick={cancel}>Cancelar</Button>
            {intent.opts.previewOnly && <Button size="sm" onClick={() => setSpecies(species === "summary" ? "minutes" : "summary")}>
              {species === "summary" ? "Ver ata" : "Ver resumo"}
            </Button>}
            <Button size="sm" variant="ghost" onClick={() => setRefresh((n) => n + 1)}>Atualizar prévia</Button>
          </div>
        </header>
        <PreviewBody key={species + refresh} memory={memory} intent={intent} species={species} send={send} />
      </div>
    </div>, document.body,
  );
}

export function useGenerationPreview(mid: number, enabled: boolean, request: RequestGenFn) {
  const [intent, setIntent] = useState<Intent>();
  const allowed = useRef(false);
  useLayoutEffect(() => {
    allowed.current = enabled;
    setIntent(undefined);
    return () => { allowed.current = false; };
  }, [mid, enabled]);
  const generate: RequestGenFn = (species, opts = {}) => {
    if (opts.previewOnly || (enabled && opts.include_screen)) setIntent({ mid, species, opts: { ...opts, include_screen: enabled } });
    else request(species, { ...opts, include_screen: false });
  };
  const send: Send = (species, selection) => {
    if (!intent || mid !== intent.mid || (selection && !allowed.current)) return;
    setIntent(undefined);
    const opts = { ...intent.opts, include_screen: Boolean(selection), screen_selection: selection };
    request(species, { ...opts, reviewAgain: () => {
      if (!allowed.current) return false;
      setIntent({ mid, species, opts });
      return true;
    } });
  };
  const dialog = intent?.mid === mid && <PreviewDialog intent={intent} cancel={() => setIntent(undefined)} send={send} />;
  return { generate, dialog };
}
