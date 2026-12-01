import {
  Cpu,
  Database,
  FileText,
  Heart,
  KeyRound,
  Keyboard,
  Mic,
  Palette,
  Sparkles,
} from "lucide-react";

export const SETTINGS_CATEGORIES = [
  { id: "keys", label: "Chaves & Provedores", icon: KeyRound },
  { id: "appearance", label: "Aparência & Idioma", icon: Palette },
  { id: "capture", label: "Captura & Tela", icon: Mic },
  { id: "hotkeys", label: "Atalhos globais", icon: Keyboard },
  { id: "processing", label: "Processamento", icon: Cpu },
  { id: "llm", label: "Inteligência (IA)", icon: Sparkles },
  { id: "prompts", label: "Prompts", icon: FileText },
  { id: "live", label: "Ao vivo & Sugestões", icon: Sparkles },
  { id: "search", label: "Busca & Banco", icon: Database },
  { id: "about", label: "Sobre & Apoiar", icon: Heart },
] as const;

const PROVIDER_LABELS: Record<string, string> = {
  gemini: "Gemini",
  openai: "OpenAI",
  anthropic: "Claude",
  claude: "Claude",
  local: "Embeddings locais (e5-small)",
};

export function providerDisplayName(id: string): string {
  const key = id.trim().toLowerCase();
  if (PROVIDER_LABELS[key]) return PROVIDER_LABELS[key];
  return id ? id.charAt(0).toUpperCase() + id.slice(1) : id;
}
