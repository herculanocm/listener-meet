import { useState } from "react";
import { Download, Sparkles, UserPlus } from "lucide-react";
import type { MeetingItem, PersonItem } from "../api/types";
import { ContactsSyncModal } from "../components/ContactsSyncModal";
import { EnrollRangeModal } from "../components/EnrollRangeModal";
import { Button, InlineError } from "../components/Primitives";
import { RetroactiveVoiceModal } from "../components/RetroactiveVoiceModal";
import { SplitProfileModal } from "../components/SplitProfileModal";
import { DeletePersonCard, MergePersonCard, PersonFormCard } from "./people/PeopleForms";
import { PeopleList } from "./people/PeopleList";
import { UnknownVoicesList } from "./people/UnknownVoicesList";
import {
  EMPTY_PERSON_FORM,
  runAssignUnknownGroup,
  runDeletePerson,
  runMergePerson,
  submitPersonForm,
  usePeopleData,
} from "./people/usePeopleData";

interface PeopleHeaderProps {
  tab: "profiles" | "unknown";
  peopleCount: number;
  unknownCount: number;
  unknownLoaded: boolean;
  onSelectTab: (next: "profiles" | "unknown") => void;
  onSyncContacts: () => void;
  onRetroactive: () => void;
  onNewPerson: () => void;
}

function PeopleHeader({ tab, peopleCount, unknownCount, unknownLoaded, onSelectTab, onSyncContacts, onRetroactive, onNewPerson }: PeopleHeaderProps) {
  const tabCls = (active: boolean) =>
    `rounded-[4px] px-3 py-1 font-medium cursor-pointer ${active ? "bg-[var(--bg-selected)] text-[var(--accent)]" : "text-[var(--text-secondary)]"}`;
  return (
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div>
        <h1 className="type-title text-[var(--text)]">Pessoas &amp; Vozes</h1>
        <p className="type-caption text-[var(--text-muted)]">
          Cadastre participantes, ouça amostras de voz e identifique vozes desconhecidas.
        </p>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <div className="flex rounded-[4px] border border-[var(--border)] bg-[var(--bg-surface)] p-0.5 text-xs">
          <button type="button" onClick={() => onSelectTab("profiles")} className={tabCls(tab === "profiles")}>
            Perfis ({peopleCount})
          </button>
          <button type="button" onClick={() => onSelectTab("unknown")} className={tabCls(tab === "unknown")}>
            {unknownLoaded ? `Vozes desconhecidas (${unknownCount})` : "Vozes desconhecidas"}
          </button>
        </div>
        <Button variant="secondary" data-testid="contacts-sync-open-btn" onClick={onSyncContacts}>
          <Download className="h-4 w-4" /> Importar / Sincronizar
        </Button>
        <Button variant="secondary" data-testid="retroactive-open-btn" onClick={onRetroactive}>
          <Sparkles className="h-4 w-4" /> Reaplicar vozes
        </Button>
        <Button variant="primary" onClick={onNewPerson}>
          <UserPlus className="h-4 w-4" /> Nova pessoa
        </Button>
      </div>
    </div>
  );
}

function PeopleInlineForms({ st }: { st: ReturnType<typeof usePeopleData> }) {
  return (
    <>
      {st.actionError && <InlineError message={st.actionError} />}
      {st.notice && <div className="rounded-[8px] bg-[var(--info-bg)] px-3 py-2 text-xs text-[var(--info)]">{st.notice}</div>}
      {st.deleteTarget && (
        <DeletePersonCard
          person={st.deleteTarget}
          onCancel={() => st.setDeleteTarget(null)}
          onConfirm={(keep) =>
            void runDeletePerson(st.deleteTarget!, keep, (msg) => {
              st.setDeleteTarget(null); st.setNotice(msg); st.notifyMutation();
            }, st.setActionError)
          }
        />
      )}
      {(st.adding || st.editing) && (
        <PersonFormCard
          editing={st.editing}
          form={st.form}
          onChange={st.setForm}
          onCancel={() => { st.setAdding(false); st.setEditing(null); }}
          onSave={() =>
            void submitPersonForm(st.form, st.editing, () => {
              st.setAdding(false); st.setEditing(null);
              st.setForm(EMPTY_PERSON_FORM); st.notifyMutation();
            }, st.setActionError)
          }
        />
      )}
    </>
  );
}

function PeopleMergeBanner({ st }: { st: ReturnType<typeof usePeopleData> }) {
  if (!st.mergeSource) return null;
  return (
    <MergePersonCard
      source={st.mergeSource}
      people={st.people}
      targetId={st.mergeTargetId}
      onTargetChange={st.setMergeTargetId}
      onCancel={() => st.setMergeSource(null)}
      onConfirm={() =>
        void runMergePerson(st.mergeSource!, st.mergeTargetId, (msg) => {
          st.setMergeSource(null); st.setMergeTargetId("");
          st.setNotice(msg); st.notifyMutation();
        }, st.setActionError)
      }
    />
  );
}

function PeopleTabContent({
  st,
  hasMeetings,
  onOpenMeeting,
}: {
  st: ReturnType<typeof usePeopleData>;
  hasMeetings: boolean;
  onOpenMeeting: (id: number) => void;
}) {
  if (st.tab === "unknown") {
    return (
      <UnknownVoicesList
        groups={st.unknownGroups}
        people={st.people}
        loading={st.unknownLoading}
        error={st.unknownError}
        onRetry={st.reloadUnknown}
        onPlay={st.playClip}
        onOpenMeeting={onOpenMeeting}
        onAssign={(grp, pid) =>
          void runAssignUnknownGroup(grp, pid, (msg) => {
            st.setNotice(msg); st.notifyMutation();
          }, st.setActionError)
        }
      />
    );
  }
  return (
    <PeopleList
      people={st.people}
      healthCounts={st.healthCounts}
      query={st.query}
      onQueryChange={st.setQuery}
      loading={st.peopleLoading}
      error={st.peopleError}
      onRetry={st.reloadPeople}
      hasMeetings={hasMeetings}
      onPlay={st.playClip}
      onEnroll={st.setEnrollTarget}
      onSplit={st.setSplitTarget}
      onEdit={(p) => {
        st.setEditing(p); st.setAdding(false);
        st.setForm({ name: p.name, nickname: p.nickname || "", role: p.role, company: p.company, email: p.email });
      }}
      onMerge={st.setMergeSource}
      onDelete={st.setDeleteTarget}
    />
  );
}

function PeopleModals({
  st,
  meetings,
  syncOpen,
  onCloseSync,
  onOpenMeeting,
}: {
  st: ReturnType<typeof usePeopleData>;
  meetings?: MeetingItem[];
  syncOpen: boolean;
  onCloseSync: () => void;
  onOpenMeeting: (id: number) => void;
}) {
  return (
    <>
      {syncOpen && (
        <ContactsSyncModal
          open={syncOpen}
          onClose={onCloseSync}
          onDone={(msg) => { onCloseSync(); st.setNotice(msg); st.notifyMutation(); }}
        />
      )}
      {st.retroOpen && (
        <RetroactiveVoiceModal
          onOpenMeeting={onOpenMeeting}
          onClose={() => st.setRetroOpen(false)}
          onDone={(msg) => { st.setRetroOpen(false); st.setNotice(msg); st.notifyMutation(); }}
        />
      )}
      {st.splitTarget && (
        <SplitProfileModal
          person={st.splitTarget}
          people={st.people}
          onClose={() => st.setSplitTarget(null)}
          onDone={(msg) => { st.setSplitTarget(null); st.setNotice(msg); st.notifyMutation(); }}
        />
      )}
      {st.enrollTarget && (
        <EnrollRangeModal
          people={st.people}
          meetings={meetings || []}
          fixedPerson={st.enrollTarget}
          onClose={() => st.setEnrollTarget(null)}
          onEnqueued={(msg) => { st.setEnrollTarget(null); st.setNotice(msg); st.notifyMutation(); }}
        />
      )}
    </>
  );
}

// Fachada fina de Pessoas & Vozes mantendo props originais (F6.3, 1J.1, 1J.2, U-207, U-213, U-214, F6.12 U-222/U-223)
export function PeoplePage({
  people,
  meetings,
  onChanged,
  onOpenMeeting,
}: {
  people: PersonItem[];
  meetings?: MeetingItem[];
  onChanged: () => void;
  onOpenMeeting: (meetingId: number) => void;
}) {
  const st = usePeopleData(people, onChanged);
  const [syncOpen, setSyncOpen] = useState(false);

  return (
    <div className="mx-auto w-full max-w-[1200px] space-y-4 p-4">
      <PeopleHeader
        tab={st.tab}
        peopleCount={st.people.length}
        unknownCount={st.unknownGroups.length}
        unknownLoaded={st.unknownLoaded}
        onSelectTab={st.setTab}
        onSyncContacts={() => setSyncOpen(true)}
        onRetroactive={() => st.setRetroOpen(true)}
        onNewPerson={() => {
          st.setEditing(null);
          st.setForm(EMPTY_PERSON_FORM);
          st.setAdding((v) => !v);
        }}
      />
      <PeopleInlineForms st={st} />
      <PeopleMergeBanner st={st} />
      <PeopleTabContent st={st} hasMeetings={(meetings || []).length > 0} onOpenMeeting={onOpenMeeting} />
      <details className="rounded-[8px] border border-[var(--border)] bg-[var(--bg-surface)] px-3 py-2 text-xs text-[var(--text-muted)]">
        <summary className="cursor-pointer font-medium text-[var(--text-secondary)]">Avançado</summary>
        <p className="mt-1.5 mb-0 leading-4">
          Os perfis de voz usam embeddings locais do motor pyannote (CP5), armazenados apenas no SQLite do aplicativo e refinados a cada confirmação.
        </p>
      </details>
      <PeopleModals st={st} meetings={meetings} syncOpen={syncOpen} onCloseSync={() => setSyncOpen(false)} onOpenMeeting={onOpenMeeting} />
    </div>
  );
}
