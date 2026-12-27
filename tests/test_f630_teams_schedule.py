"""F6.30. Casamento de janela, compromisso e fuso sem depender da agenda real."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest


def test_teams_title_matches_pid_and_only_safe_calendar_occurrences() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node ausente para testar TypeScript")
    mod = (Path(__file__).resolve().parents[1] / "ui/src/pages/preflight/teamsSchedule.ts").as_uri()
    script = """
        import assert from 'node:assert/strict';
        const { teamsSource, scheduledTitle, matchingEvent, nextBoundary } = await import(process.argv[1]);
        const apps = [1, 2].map(pid => ({ pid, exe: 'chrome.exe', suggested_title: 'Sala ' + pid }));
        assert.equal(teamsSource(apps, 'app', 2, 'Chrome.exe').subject, 'Sala 2');
        assert.equal(teamsSource(apps, 'app', 3, 'chrome.exe').teams, false);
        assert.equal(teamsSource([], 'system', null, 'ms-teams.exe').teams, true);
        const now = Date.parse('2026-12-27T01:37:00Z');
        const a = { title: 'Revisão diária', start_at: '2026-12-27T01:30:00Z', end_at: '2026-12-27T02:00:00Z' };
        const b = { ...a, start_at: '2026-12-27T01:35:00Z' };
        const later = { ...a, start_at: '2026-12-27T04:00:00Z', end_at: '2026-12-27T04:20:00Z' };
        const invalid = { ...a, start_at: 'invalido' };
        const key = '  REVISAO  diaria  ';
        assert.equal(matchingEvent(key, [a, later], later, now), a);
        assert.equal(matchingEvent(key, [a, b], null, now), null);
        assert.equal(matchingEvent(key, [a, b], b, now), b);
        assert.equal(matchingEvent('Outro', [a], a, now), null);
        assert.equal(matchingEvent(key, [invalid], null, now), null);
        assert.equal(matchingEvent(key, [], null, now), null);
        assert.equal(matchingEvent('', [a], a, now), a);
        const expiry = nextBoundary([a], now);
        assert.equal(expiry, Date.parse(a.end_at) + 1);
        assert.equal(matchingEvent(key, [a], a, expiry), null);
        assert.equal(scheduledTitle(invalid), a.title);
        assert.equal(scheduledTitle(a), 'Revisão diária — 26/12/2026 22:30');
        assert.equal(scheduledTitle({ ...a, title: scheduledTitle(a) }), scheduledTitle(a));
    """
    proc = subprocess.run(  # noqa: S603
        [node, "--input-type=module", "-e", script, mod], capture_output=True, text=True,
        env={**os.environ, "TZ": "America/Sao_Paulo"}, check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout
