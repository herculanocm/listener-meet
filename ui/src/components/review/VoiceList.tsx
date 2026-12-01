import type { ReviewVoiceItem } from "../../api/types";
import { Badge, ListRow } from "../Primitives";

// Lista de vozes do painel de revisão em linhas com divisórias (F6.3, 1G, U-207)
export function VoiceList({
  items,
  selectedIdx,
  onSelect,
}: {
  items: ReviewVoiceItem[];
  selectedIdx: number;
  onSelect: (idx: number) => void;
}) {
  return (
    <div className="max-h-60 overflow-y-auto rounded-[8px] border border-[var(--stroke-card)] bg-[var(--bg-surface)] lg:col-span-5">
      {items.map((item, idx) => (
        <ListRow
          key={item.cluster_id}
          selected={idx === selectedIdx}
          onClick={() => onSelect(idx)}
          className="last:border-b-0"
          title={
            <span className="flex items-center gap-2">
              <span className="truncate font-semibold text-[var(--text)]">{item.display_name}</span>
              <span className="shrink-0 text-xs font-normal text-[var(--text-muted)] tabular-nums">{item.minutes_text}</span>
            </span>
          }
          subtitle={item.summary}
          trailing={
            <Badge tone={item.pending ? "warning" : item.status === "ignorado" ? "neutral" : "success"}>
              {item.pending ? "Pendente" : item.status}
            </Badge>
          }
        />
      ))}
    </div>
  );
}
