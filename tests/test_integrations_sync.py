"""F6.18: testes de sincronização de contatos, parser .ics, importação local, DPAPI e privacidade nas configurações."""
from __future__ import annotations

import logging
import sys
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from listener.integrations import MAX_IMPORT_BYTES, ExternalContact
from listener.integrations.contacts_sync import apply_contacts_sync, preview_contacts_sync
from listener.integrations.ics import fetch_ics_events, parse_ics_events, validate_ics_url
from listener.integrations.import_local import (
    POWER_AUTOMATE_TEMPLATE,
    load_local_json,
    parse_contacts_csv,
    parse_contacts_file,
    parse_contacts_vcard,
)
from listener.model import Attribution, SegmentSource
from listener.platform.win32 import dpapi
from listener.store import Store
from listener.store.segments import SegmentInsert


def test_contacts_sync_matches_email_preserves_nickname_and_role_at_time(store: Store) -> None:
    ana_id = store.people.create_person("Ana", email="ana@empresa.com", role="Analista", company="Antiga", nickname="Aninha")
    store.people.update_person(ana_id, "Ana", email="ana@empresa.com", role="Analista", company="Antiga", nickname="Aninha")
    store.core.execute("UPDATE people SET notes = 'nota pessoal' WHERE id = ?", (ana_id,))
    mid = store.create_meeting(title="Reunião antiga", platform="ms-teams.exe", preset_id=None, expected_participants=None)
    jid = store.jobs.enqueue(mid)
    store.segments.insert_segments([
        SegmentInsert(
            meeting_id=mid, job_id=jid, channel="R", t_start_ms=0, t_end_ms=1000, text="oi",
            attribution=Attribution.USER, source=SegmentSource.FINAL, cluster="SPK_0",
            person_id=ana_id, role_at_time="Analista", confidence=0.9,
        )
    ])
    # Homônimo sem e-mail no banco deve ir para skipped_ambiguous
    store.people.create_person("Carlos Lima")
    store.people.create_person("Carlos Lima")

    contacts = [
        ExternalContact("Ana Souza", "ANA@empresa.com", "Gerente de Produto", "Empresa SA", "m365"),
        ExternalContact("Carlos Lima", "", "Diretor", "Empresa SA", "m365"),
        ExternalContact("Bruno Silva", "bruno@empresa.com", "Arquiteto", "Empresa SA", "m365"),
        ExternalContact("Fora da Reunião", "fora@empresa.com", "Dev", "Empresa SA", "m365"),
    ]
    preview = preview_contacts_sync(
        store, contacts, mode="existing_and_meetings", meeting_emails={"bruno@empresa.com"}, source="m365"
    )
    assert len(preview.to_update) == 1 and preview.to_update[0].person_id == ana_id
    assert len(preview.to_create) == 1 and preview.to_create[0].email == "bruno@empresa.com"
    assert len(preview.skipped_ambiguous) == 1 and preview.skipped_mode == 1

    res = apply_contacts_sync(store, preview)
    assert res == {"created": 1, "updated": 1, "unchanged": 0, "skipped_ambiguous": 1, "skipped_mode": 1}

    ana = store.people.find_by_email("ana@empresa.com")
    assert ana is not None and ana["name"] == "Ana Souza" and ana["role"] == "Gerente de Produto"
    assert ana["nickname"] == "Aninha" and ana["notes"] == "nota pessoal"
    segs = store.segments.list_segments(mid, job_id=jid)
    assert segs[0]["role_at_time"] == "Analista"  # D-016 congelado

    revs = store.core.q("SELECT field, before, after, author FROM revisions WHERE entity = 'person' AND entity_id = ?", (ana_id,))
    assert {(r["field"], r["before"], r["after"], r["author"]) for r in revs} == {
        ("name", "Ana", "Ana Souza", "integracao"),
        ("role", "Analista", "Gerente de Produto", "integracao"),
        ("company", "Antiga", "Empresa SA", "integracao"),
    }

    # Segunda execução idempotente
    preview2 = preview_contacts_sync(store, contacts[:1], mode="all", source="m365")
    assert preview2.to_update == [] and preview2.to_create == [] and preview2.unchanged == 1


def test_contacts_sync_mode_all_creates_all_unknowns(store: Store) -> None:
    contacts = [ExternalContact("Daniela", "daniela@empresa.com", "PM", "ACME")]
    preview = preview_contacts_sync(store, contacts, mode="all", source="csv")
    assert len(preview.to_create) == 1
    assert apply_contacts_sync(store, preview)["created"] == 1
    assert store.people.find_by_email("DANIELA@EMPRESA.COM") is not None


def test_parse_ics_events_handles_utc_windows_tzid_rrule_and_exdate() -> None:
    tz = ZoneInfo("America/Sao_Paulo")
    ics_text = (
        "BEGIN:VCALENDAR\r\n"
        "BEGIN:VEVENT\r\n"
        "SUMMARY:Daily Engenharia\r\n"
        "DTSTART;TZID=E. South America Standard Time:20261201T093000\r\n"
        "DTEND;TZID=E. South America Standard Time:20261201T094500\r\n"
        "RRULE:FREQ=WEEKLY;BYDAY=MO,TH\r\n"
        "ATTENDEE;CN=\"Ana Souza\":mailto:ana@empresa.com\r\n"
        "BEGIN:VALARM\r\nTRIGGER:-PT15M\r\nEND:VALARM\r\n"
        "END:VEVENT\r\n"
        "BEGIN:VEVENT\r\n"
        "SUMMARY:Sync UTC\r\n"
        "DTSTART:20261210T180000Z\r\n"
        "DURATION:PT45M\r\n"
        "LOCATION:https://teams.microsoft.com/l/meetup-join/123\r\n"
        "END:VEVENT\r\n"
        "BEGIN:VEVENT\r\n"
        "SUMMARY:Reunião Cancelada\r\n"
        "STATUS:CANCELLED\r\n"
        "DTSTART:20261210T140000Z\r\n"
        "END:VEVENT\r\n"
        "END:VCALENDAR\r\n"
    )
    events = parse_ics_events(ics_text, date(2026, 12, 10), tz)
    assert [e.title for e in events] == ["Daily Engenharia", "Sync UTC"]
    assert events[0].attendees[0].email == "ana@empresa.com"
    assert datetime.fromisoformat(events[0].start_at).hour == 9
    assert datetime.fromisoformat(events[1].start_at).hour == 15  # 18:00Z -> 15:00 -03:00
    assert events[1].is_online is True


def test_ics_validation_and_size_limit(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        validate_ics_url("http://exemplo.com/cal.ics")
    assert validate_ics_url("https://outlook.office365.com/owa/calendar/segredo/reachcalendar.ics").startswith("https://")
    big_file = tmp_path / "huge.ics"
    big_file.write_bytes(b"X" * (MAX_IMPORT_BYTES + 1))
    with pytest.raises(ValueError, match="5 MB"):
        fetch_ics_events(str(big_file), date(2026, 12, 10), ZoneInfo("UTC"))


def test_import_local_csv_vcard_and_power_automate_json(tmp_path: Path) -> None:
    csv_semicolon = "Nome;E-mail;Cargo;Empresa\nJoão Silva;joao@acme.com;Tech Lead;ACME\n".encode("latin-1")
    contacts_csv = parse_contacts_csv(csv_semicolon)
    assert contacts_csv == [ExternalContact("João Silva", "joao@acme.com", "Tech Lead", "ACME", "csv")]

    csv_outlook = b"Display Name,Email Address,Job Title,Company\nBruno Novo,bruno@acme.com,Arquiteto,ACME\n"
    assert parse_contacts_csv(csv_outlook) == [ExternalContact("Bruno Novo", "bruno@acme.com", "Arquiteto", "ACME", "csv")]

    vcf_bytes = (
        b"BEGIN:VCARD\r\nFN:Maria Clara\r\nEMAIL;TYPE=WORK:maria@acme.com\r\nTITLE:Head de Dados\r\nORG:ACME;BI\r\nEND:VCARD\r\n"
    )
    contacts_vcf = parse_contacts_vcard(vcf_bytes)
    assert contacts_vcf == [ExternalContact("Maria Clara", "maria@acme.com", "Head de Dados", "ACME", "vcf")]

    json_path = tmp_path / "pa.json"
    json_path.write_text(POWER_AUTOMATE_TEMPLATE, encoding="utf-8")
    contacts_json, events_json = load_local_json(str(json_path), date(2026, 12, 10), ZoneInfo("America/Sao_Paulo"))
    assert len(contacts_json) == 1 and contacts_json[0].role == "Gerente de Produto"
    assert len(events_json) == 1 and events_json[0].title == "Alinhamento semanal"

    with pytest.raises(ValueError, match="5 MB"):
        parse_contacts_file("grande.csv", b"a" * (MAX_IMPORT_BYTES + 1))


@pytest.mark.skipif(sys.platform != "win32", reason="DPAPI só existe no Windows")
def test_dpapi_round_trip_and_invalid_token_rejection() -> None:
    assert dpapi.dpapi_available() is True
    raw_value = "refresh-token-corporativo-abc123"
    protected = dpapi.protect_text(raw_value)
    assert protected.startswith("dpapi:") and raw_value not in protected
    assert dpapi.unprotect_text(protected) == raw_value
    assert dpapi.unprotect_text("") == ""
    with pytest.raises(ValueError):
        dpapi.unprotect_text("plain-sem-prefixo")


def test_settings_log_masks_m365_secrets_and_urls(store: Store, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG, logger="listener.store"):
        store.set_setting("m365.ics_url", "https://outlook.office365.com/owa/calendar/segredo-token/reach.ics")
        store.set_setting("m365.local_json_path", r"C:\Users\Joao\Documents\pa.json")
        store.set_setting("m365.refresh_token", "dpapi:AAAA")
    assert "segredo-token" not in caplog.text
    assert "Joao" not in caplog.text
    assert "AAAA" not in caplog.text
