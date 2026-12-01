import { useState, type KeyboardEvent } from "react";
import { Keyboard, X } from "lucide-react";

const MOD_KEYS = new Set(["Control", "Alt", "Shift", "Meta", "OS"]);
const NAMED: Record<string, string> = {
  " ": "space", Spacebar: "space", Tab: "tab", Enter: "enter", Backspace: "backspace",
  Delete: "delete", Insert: "insert", Home: "home", End: "end", PageUp: "pageup",
  PageDown: "pagedown", ArrowLeft: "left", ArrowUp: "up", ArrowRight: "right",
  ArrowDown: "down", Pause: "pause", PrintScreen: "printscreen", ScrollLock: "scrolllock", NumLock: "numlock",
};

function keyToken(e: KeyboardEvent<HTMLButtonElement>): string | null {
  if (MOD_KEYS.has(e.key)) return null;
  if (e.key === "Escape") return "ESC_CANCEL";
  const mapped = NAMED[e.key];
  const base =
    mapped ||
    (e.key.length === 1 && /^[a-z0-9]$/i.test(e.key)
      ? e.key.toLowerCase()
      : /^F([1-9]|1\d|2[0-4])$/i.test(e.key) ? e.key.toLowerCase() : null);
  if (!base) return null;
  const mods: string[] = [];
  if (e.ctrlKey) mods.push("ctrl");
  if (e.altKey) mods.push("alt");
  if (e.shiftKey) mods.push("shift");
  if (e.metaKey) mods.push("win");
  if (mods.length === 0 && !base.startsWith("f")) return null;
  return [...mods, base].join("+");
}

function processShortcutKey(
  e: KeyboardEvent<HTMLButtonElement>,
  onCapture: (combo: string) => void,
  onCancel: () => void,
  onHint: (msg: string) => void,
): void {
  e.preventDefault();
  e.stopPropagation();
  const combo = keyToken(e);
  if (combo === "ESC_CANCEL") { onCancel(); return; }
  if (!combo) {
    if (!MOD_KEYS.has(e.key)) onHint("Use Ctrl/Alt/Shift + tecla (ou F1–F24)");
    return;
  }
  onCapture(combo);
}

// Campo de captura de atalho global (F6.3, 1K.2, escala Fluent)
export function HotkeyInput({ value, onChange, error }: { value: string; onChange: (next: string) => void; error?: string }) {
  const [capturing, setCapturing] = useState(false);
  const [hint, setHint] = useState("");

  const handleKeyDown = (e: KeyboardEvent<HTMLButtonElement>) => {
    if (!capturing) return;
    processShortcutKey(
      e,
      (combo) => { setHint(""); setCapturing(false); onChange(combo); },
      () => { setCapturing(false); setHint(""); },
      setHint,
    );
  };

  return (
    <div className="w-full space-y-1 sm:w-56">
      <div className="flex items-center gap-1.5">
        <button
          type="button"
          onClick={() => { setHint(""); setCapturing((v) => !v); }}
          onBlur={() => setCapturing(false)}
          onKeyDown={handleKeyDown}
          className={`flex h-8 flex-1 items-center justify-between rounded-[4px] border px-2.5 font-mono text-xs leading-4 transition-colors cursor-pointer ${
            capturing
              ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]"
              : "border-[var(--stroke-control)] bg-[var(--bg-app)] text-[var(--text)] hover:border-[var(--accent)]"
          }`}
        >
          <span className="truncate">{capturing ? "Pressione o atalho… (Esc cancela)" : value || "Sem atalho"}</span>
          <Keyboard className="ml-1.5 h-3.5 w-3.5 shrink-0 opacity-70" />
        </button>
        {value && (
          <button
            type="button"
            title="Limpar atalho"
            onClick={() => onChange("")}
            className="flex h-8 w-8 shrink-0 items-center justify-center rounded-[4px] border border-[var(--stroke-control)] text-[var(--text-muted)] hover:bg-[var(--bg-hover)] hover:text-[var(--text)] cursor-pointer"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        )}
      </div>
      {(hint || error) && <div className="text-xs leading-4 text-[var(--danger-text)]">{error || hint}</div>}
    </div>
  );
}
