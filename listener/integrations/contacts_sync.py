"""Sincronização idempotente e não-destrutiva de contatos externos para `people` (F6.18, D-016)."""
from __future__ import annotations

import unicodedata
from collections.abc import Sequence

from ..store import Store
from ..store.core import _now
from ..store.people import PersonRow
from .models import SYNC_MODES, ContactDiff, ContactsSyncPreview, ExternalContact


def _norm_key(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    ascii_like = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    return " ".join(ascii_like.split()).strip().lower()


def _dedupe_contacts(contacts: Sequence[ExternalContact]) -> list[ExternalContact]:
    by_key: dict[str, ExternalContact] = {}
    order: list[str] = []
    for item in contacts:
        name = " ".join(item.name.split()).strip()
        email = item.email.strip()
        if not name and not email:
            continue
        display_name = name or email.split("@", 1)[0]
        key = f"e:{email.lower()}" if email else f"n:{_norm_key(display_name)}"
        prev = by_key.get(key)
        if prev is None:
            by_key[key] = ExternalContact(
                name=display_name,
                email=email,
                role=item.role.strip(),
                company=item.company.strip(),
                source=item.source,
            )
            order.append(key)
        else:
            by_key[key] = ExternalContact(
                name=prev.name or display_name,
                email=prev.email or email,
                role=prev.role or item.role.strip(),
                company=prev.company or item.company.strip(),
                source=prev.source or item.source,
            )
    return [by_key[k] for k in order]


def _compute_changes(row: PersonRow, contact: ExternalContact) -> dict[str, tuple[str, str]]:
    changes: dict[str, tuple[str, str]] = {}
    pairs = (
        ("name", str(row.get("name") or ""), contact.name),
        ("email", str(row.get("email") or ""), contact.email),
        ("role", str(row.get("role") or ""), contact.role),
        ("company", str(row.get("company") or ""), contact.company),
    )
    for field, before, new_val in pairs:
        clean_new = new_val.strip()
        if not clean_new:
            continue
        changed = clean_new.lower() != before.strip().lower() if field == "email" else clean_new != before
        if changed:
            changes[field] = (before, clean_new)
    return changes


def _match_person(store: Store, contact: ExternalContact) -> tuple[PersonRow | None, str]:
    if contact.email:
        by_mail = store.people.find_by_email(contact.email)
        if by_mail is not None:
            return by_mail, ""
    matches = store.people.find_all_by_name(contact.name)
    if len(matches) == 1:
        return matches[0], ""
    if len(matches) > 1:
        return None, "homônimo sem e-mail"
    return None, ""


def preview_contacts_sync(
    store: Store,
    contacts: Sequence[ExternalContact],
    *,
    mode: str = "existing_and_meetings",
    meeting_emails: set[str] | None = None,
    meeting_names: set[str] | None = None,
    source: str = "",
) -> ContactsSyncPreview:
    """Calcula a prévia das alterações em `people` sem gravar no banco."""
    if mode not in SYNC_MODES:
        raise ValueError(f"modo de sincronização inválido: {mode}")
    deduped = _dedupe_contacts(contacts)
    m_emails = {e.strip().lower() for e in (meeting_emails or set()) if e.strip()}
    m_names = {_norm_key(n) for n in (meeting_names or set()) if n.strip()}
    to_create: list[ContactDiff] = []
    to_update: list[ContactDiff] = []
    skipped_ambiguous: list[ContactDiff] = []
    unchanged = 0
    skipped_mode = 0

    for c in deduped:
        matched, reason = _match_person(store, c)
        if reason:
            skipped_ambiguous.append(ContactDiff("skipped_ambiguous", None, c.name, c.email, c.role, c.company, {}, reason))
            continue
        if matched is not None:
            changes = _compute_changes(matched, c)
            if not changes:
                unchanged += 1
            else:
                to_update.append(ContactDiff("update", int(matched["id"]), c.name, c.email, c.role, c.company, changes))
            continue
        in_meeting = (c.email.lower() in m_emails) or (_norm_key(c.name) in m_names)
        if mode == "all" or in_meeting:
            changes = {k: ("", v) for k, v in (("name", c.name), ("email", c.email), ("role", c.role), ("company", c.company)) if v}
            to_create.append(ContactDiff("create", None, c.name, c.email, c.role, c.company, changes))
        else:
            skipped_mode += 1

    return ContactsSyncPreview(
        source=source,
        mode=mode,
        total_input=len(deduped),
        to_create=to_create,
        to_update=to_update,
        unchanged=unchanged,
        skipped_ambiguous=skipped_ambiguous,
        skipped_mode=skipped_mode,
    )


def apply_contacts_sync(store: Store, preview: ContactsSyncPreview) -> dict[str, int]:
    """Aplica a prévia aprovada em uma única transação preservando `nickname`, `notes`, `is_me` e `voice_profiles`."""
    created = 0
    updated = 0
    now = _now()
    with store.core.transaction():
        for item in preview.to_create:
            store.people.create_person(item.name, email=item.email, role=item.role, company=item.company)
            created += 1
        for item in preview.to_update:
            if item.person_id is None:
                continue
            current = store.people.get_person(item.person_id)
            if current is None:
                continue
            next_name = item.changes["name"][1] if "name" in item.changes else str(current.get("name") or "")
            next_email = item.changes["email"][1] if "email" in item.changes else str(current.get("email") or "")
            next_role = item.changes["role"][1] if "role" in item.changes else str(current.get("role") or "")
            next_company = item.changes["company"][1] if "company" in item.changes else str(current.get("company") or "")
            store.people.update_person(
                item.person_id,
                next_name,
                email=next_email,
                role=next_role,
                company=next_company,
                nickname=None,
            )
            for field, (before, after) in item.changes.items():
                store.core.insert(
                    "INSERT INTO revisions(entity, entity_id, field, before, after, author, created_at) "
                    "VALUES ('person', ?, ?, ?, ?, 'integracao', ?)",
                    (item.person_id, field, before, after, now),
                )
            updated += 1
    return {
        "created": created,
        "updated": updated,
        "unchanged": preview.unchanged,
        "skipped_ambiguous": len(preview.skipped_ambiguous),
        "skipped_mode": preview.skipped_mode,
    }
