// Tipos locais do painel de revisão inline de vozes (F6.3, 1G, F6.14)
export type ReviewSubPanel = "picker" | "new" | "merge" | "edit" | null;

export interface NewPersonForm {
  name: string;
  nickname: string;
  role: string;
}

export interface EditPersonForm {
  name: string;
  nickname: string;
  role: string;
  company: string;
}
