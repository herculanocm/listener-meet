// Tipos de Séries / Projetos para agrupar reuniões recorrentes (F6.11, U-225)
export interface SeriesItem {
  id: number;
  name: string;
  description: string | null;
  glossary: string | null;
  default_participants: string | null;
  minutes_template: string | null;
  created_at: string;
  updated_at: string;
  meetings_count: number;
}
