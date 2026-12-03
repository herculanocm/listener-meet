import { useEffect, useRef, useState } from "react";
import { ArrowLeft, Flag, MessageSquare, Play, Send, Trash2 } from "lucide-react";
import type { ChatMessageRow, MarkerItem } from "../../api/types";
import { Badge, Button, EmptyState, InlineError, MarkdownView, Skeleton } from "../../components/Primitives";
import { formatStamp } from "../../lib/format";
import { playerTimeStore } from "./playerTimeStore";

function MeetingLoadingSkeleton() {
  return (
    <div className="flex h-full flex-col gap-4 p-5">
      <div className="rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-surface)] p-4">
        <Skeleton lines={2} />
      </div>
      <div className="grid flex-1 grid-cols-1 gap-4 md:grid-cols-2">
        <div className="rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-surface)] p-4"><Skeleton lines={6} /></div>
        <div className="rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-surface)] p-4"><Skeleton lines={6} /></div>
      </div>
    </div>
  );
}

// Telas de estado da reunião: skeleton inicial, erro recuperável e reunião apagada (F6.3, 1F.1, U-213, Contrato 17)
export function MeetingStateView({
  mode, errorMessage, onRetry, onBack,
}: {
  mode: "loading" | "error" | "deleted"; errorMessage?: string; onRetry: () => void; onBack: () => void;
}) {
  if (mode === "loading") return <MeetingLoadingSkeleton />;
  if (mode === "deleted") {
    return (
      <div className="flex h-full items-center justify-center p-6">
        <div className="w-full max-w-md">
          <EmptyState
            icon={<Trash2 className="h-5 w-5" />}
            title="Reunião apagada"
            description="Esta reunião foi excluída e não está mais disponível no banco local."
            action={<Button variant="secondary" onClick={onBack}><ArrowLeft className="h-4 w-4" /> Voltar para reuniões</Button>}
          />
        </div>
      </div>
    );
  }
  return (
    <div className="flex h-full items-center justify-center p-6">
      <div className="w-full max-w-lg space-y-4">
        <InlineError message={errorMessage || "Não foi possível carregar a reunião."} onRetry={onRetry} />
        <div className="flex justify-end">
          <Button variant="ghost" onClick={onBack}><ArrowLeft className="h-4 w-4" /> Voltar para reuniões</Button>
        </div>
      </div>
    </div>
  );
}

export function RightTabHeader({
  rightTab, markersCount, hasRevised, transcriptMode, onTabChange, onToggleMode,
}: {
  rightTab: "transcript" | "chat" | "markers"; markersCount: number; hasRevised: boolean;
  transcriptMode: "revised" | "original"; onTabChange: (tab: "transcript" | "chat" | "markers") => void; onToggleMode: () => void;
}) {
  const tabs = [
    { id: "transcript", label: "Transcrição", icon: Play },
    { id: "chat", label: "Chat", icon: MessageSquare },
    { id: "markers", label: `Marcadores (${markersCount})`, icon: Flag },
  ] as const;

  return (
    <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border)] px-4 py-2">
      <div className="flex flex-wrap gap-1">
        {tabs.map(({ id, label, icon: Icon }) => (
          <button
            key={id} type="button" onClick={() => onTabChange(id)}
            className={`flex h-8 items-center gap-1.5 rounded-[4px] px-2.5 text-xs leading-4 font-medium cursor-pointer ${
              rightTab === id ? "bg-[var(--bg-selected)] text-[var(--accent)]" : "text-[var(--text-secondary)] hover:bg-[var(--bg-hover)]"
            }`}
          >
            <Icon className="h-3.5 w-3.5" /> {label}
          </button>
        ))}
      </div>
      {rightTab === "transcript" && hasRevised && (
        <button type="button" onClick={onToggleMode} className="text-xs leading-4 font-medium text-[var(--accent)] hover:underline cursor-pointer">
          {transcriptMode === "revised" ? "Ver original" : "Ver revisada"}
        </button>
      )}
    </div>
  );
}

function ChatBubble({ message, onSeek }: { message: ChatMessageRow; onSeek: (tMs: number) => void }) {
  return (
    <div
      className={`max-w-[72ch] rounded-[8px] px-3.5 py-2.5 text-sm leading-5 ${
        message.role === "user"
          ? "ml-auto bg-[var(--accent)] text-[var(--on-accent)]"
          : "border border-[var(--stroke-card)] bg-[var(--bg-surface)]"
      }`}
    >
      {message.role === "user" ? message.text : <MarkdownView text={message.text} onSeek={onSeek} />}
    </div>
  );
}

export function MeetingChatTab({
  chat, chatBusy, onSendChat, onSeek,
}: {
  chat: ChatMessageRow[]; chatBusy: boolean; onSendChat: (question: string) => Promise<boolean>; onSeek: (tMs: number) => void;
}) {
  const [input, setInput] = useState("");
  const submit = async () => {
    const clean = input.trim();
    if (!clean || chatBusy) return;
    if (await onSendChat(clean)) setInput("");
  };

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="min-h-0 flex-1 overflow-y-auto p-4 space-y-3">
        {chat.length === 0 ? (
          <EmptyState
            icon={<MessageSquare className="h-5 w-5" />} title="Converse com esta reunião"
            description="Pergunte decisões, objeções ou detalhes citados — as respostas trazem links [mm:ss] clicáveis."
          />
        ) : (
          chat.map((m) => <ChatBubble key={m.id} message={m} onSeek={onSeek} />)
        )}
      </div>
      <div className="flex gap-2 border-t border-[var(--border)] p-3">
        <input
          value={input} onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter") void submit(); }}
          placeholder="Pergunte sobre esta reunião…"
          className="h-8 flex-1 rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-surface)] px-3 text-sm leading-5 text-[var(--text)]"
        />
        <Button variant="primary" disabled={chatBusy || !input.trim()} onClick={() => void submit()}>
          <Send className="h-4 w-4" />
        </Button>
      </div>
    </div>
  );
}

function useMarkerPlaceholder(inputRef: React.RefObject<HTMLInputElement | null>): void {
  useEffect(() => {
    const sync = () => {
      if (inputRef.current) inputRef.current.placeholder = `Novo marcador em [${formatStamp(playerTimeStore.get().currentMs)}]…`;
    };
    sync();
    return playerTimeStore.subscribe(sync);
  }, [inputRef]);
}

export function MeetingMarkersTab({
  markers, onAddMarker, onSeek,
}: {
  markers: MarkerItem[]; onAddMarker: (tMs: number, note: string) => Promise<boolean>; onSeek: (tMs: number) => void;
}) {
  const [note, setNote] = useState("");
  const inputRef = useRef<HTMLInputElement | null>(null);
  useMarkerPlaceholder(inputRef);

  const submit = async () => {
    const clean = note.trim();
    if (!clean) return;
    if (await onAddMarker(playerTimeStore.get().currentMs, clean)) setNote("");
  };

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="min-h-0 flex-1 overflow-y-auto p-4 space-y-2">
        {markers.length === 0 ? (
          <EmptyState
            icon={<Flag className="h-5 w-5" />} title="Sem marcadores"
            description="Crie marcadores durante a gravação ou abaixo no instante atual do player."
          />
        ) : (
          markers.map((mk) => (
            <button
              key={mk.id} type="button" onClick={() => onSeek(Math.max(0, mk.t_ms - 150))}
              className="flex w-full items-center justify-between gap-2 rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-surface)] px-3.5 py-2.5 text-left hover:border-[var(--accent)] cursor-pointer"
            >
              <span className="text-sm leading-5 text-[var(--text)]">{mk.note || "(sem nota)"}</span>
              <Badge tone="warning" className="font-mono tabular-nums">[{formatStamp(mk.t_ms)}]</Badge>
            </button>
          ))
        )}
      </div>
      <div className="flex gap-2 border-t border-[var(--border)] p-3">
        <input
          ref={inputRef} value={note} onChange={(e) => setNote(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter") void submit(); }}
          placeholder={`Novo marcador em [${formatStamp(playerTimeStore.get().currentMs)}]…`}
          className="h-8 flex-1 rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-surface)] px-3 text-sm leading-5 text-[var(--text)]"
        />
        <Button variant="primary" disabled={!note.trim()} onClick={() => void submit()}>
          <Flag className="h-3.5 w-3.5" /> Marcar
        </Button>
      </div>
    </div>
  );
}
