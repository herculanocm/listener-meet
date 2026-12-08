import { GitMerge } from "lucide-react";
import type { PersonItem } from "../../api/types";
import { Button, Card } from "../../components/Primitives";
import type { PersonFormState } from "./usePeopleData";

const INPUT_CLS = "h-8 min-w-0 rounded-[4px] border border-[var(--stroke-control)] bg-[var(--bg-app)] px-3 text-sm text-[var(--text)]";

// Cartões de criação/edição, remoção e mescla de pessoas sem jargão técnico (F6.3, U-214)
export function DeletePersonCard({
  person,
  onCancel,
  onConfirm,
}: {
  person: PersonItem;
  onCancel: () => void;
  onConfirm: (keepNames: boolean) => void;
}) {
  return (
    <Card
      title={`Apagar ${person.name}?`}
      subtitle="Escolha se deseja manter o nome nas reuniões anteriores ou remover tudo."
    >
      <div className="flex flex-wrap items-center justify-end gap-2">
        <Button variant="ghost" onClick={onCancel}>
          Cancelar
        </Button>
        <Button variant="secondary" onClick={() => onConfirm(true)}>
          Manter nome nas reuniões (apagar só a voz)
        </Button>
        <Button variant="danger" onClick={() => onConfirm(false)}>
          Apagar tudo das reuniões
        </Button>
      </div>
    </Card>
  );
}

export function PersonFormCard({
  editing,
  form,
  onChange,
  onCancel,
  onSave,
}: {
  editing: PersonItem | null;
  form: PersonFormState;
  onChange: (next: PersonFormState) => void;
  onCancel: () => void;
  onSave: () => void;
}) {
  return (
    <Card title={editing ? `Editar ${editing.name}` : "Cadastrar pessoa"}>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-5">
        <input value={form.name} onChange={(e) => onChange({ ...form, name: e.target.value })} placeholder="Nome *" className={`w-full ${INPUT_CLS}`} />
        <input
          value={form.nickname}
          onChange={(e) => onChange({ ...form, nickname: e.target.value })}
          placeholder="Como chamar / Apelido (opcional)"
          aria-label="Como chamar ou apelido"
          className={`w-full ${INPUT_CLS}`}
        />
        <input value={form.role} onChange={(e) => onChange({ ...form, role: e.target.value })} placeholder="Cargo" className={`w-full ${INPUT_CLS}`} />
        <input value={form.company} onChange={(e) => onChange({ ...form, company: e.target.value })} placeholder="Empresa" className={`w-full ${INPUT_CLS}`} />
        <input value={form.email} onChange={(e) => onChange({ ...form, email: e.target.value })} placeholder="E-mail (local)" className={`w-full ${INPUT_CLS}`} />
      </div>
      <div className="mt-3 flex justify-end gap-2">
        <Button variant="ghost" onClick={onCancel}>
          Cancelar
        </Button>
        <Button variant="primary" onClick={onSave}>
          Salvar
        </Button>
      </div>
    </Card>
  );
}

export function MergePersonCard({
  source,
  people,
  targetId,
  onTargetChange,
  onCancel,
  onConfirm,
}: {
  source: PersonItem;
  people: PersonItem[];
  targetId: string;
  onTargetChange: (id: string) => void;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  return (
    <Card title={`Mesclar “${source.name}” em outro perfil`}>
      <div className="flex flex-wrap items-center gap-3">
        <select value={targetId} onChange={(e) => onTargetChange(e.target.value)} className={`${INPUT_CLS} flex-1`}>
          <option value="">Escolha a pessoa de destino…</option>
          {people
            .filter((p) => p.id !== source.id)
            .map((p) => (
              <option key={p.id} value={String(p.id)}>
                {p.name} {p.role ? `— ${p.role}` : ""}
              </option>
            ))}
        </select>
        <Button variant="ghost" onClick={onCancel}>
          Cancelar
        </Button>
        <Button variant="primary" disabled={!targetId} onClick={onConfirm}>
          <GitMerge className="h-4 w-4" /> Confirmar mescla
        </Button>
      </div>
    </Card>
  );
}
