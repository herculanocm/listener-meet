// Tipos locais do painel de revisão inline de vozes (F6.3, 1G)
export type ReviewSubPanel = "picker" | "new" | "merge" | "edit" | null;

export interface EditPersonForm {
  name: string;
  role: string;
  company: string;
}
