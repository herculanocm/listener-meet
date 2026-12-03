"""F5.11 L4: teste do token do Hugging Face (A-29): mensagens de classificação, prazo em código nativo e CLI `--hf-check`."""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from listener.pipeline import hf_check
from listener.pipeline.hf_check import Status

ROOT = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------- A-29: as mensagens e o filho
def test_the_check_messages_are_the_download_ones_and_the_fake_answers_by_the_token(monkeypatch, forget_models):
    from listener.pipeline import models

    gated = RuntimeError("403 Client Error: gated repo")
    assert hf_check.classify(gated, hf_check.EMBEDDING_REPO) == (Status.GATED, hf_check.gated_text(hf_check.EMBEDDING_REPO))
    assert str(models.classify_error(gated, "r")) == hf_check.gated_text("r")             # models.py usa as mesmas
    invalid = type("HfHubHTTPError", (Exception,), {})("401 Client Error: Unauthorized")
    assert hf_check.classify(invalid) == (Status.INVALID, hf_check.INVALID_TEXT)
    assert hf_check.classify(OSError("Max retries exceeded"))[0] == Status.NETWORK
    assert hf_check.classify(ValueError("outra coisa")) is None
    monkeypatch.setenv(hf_check.FAKE_ENV, "fake")
    for token, status in (("hf_x_ok", Status.OK), ("hf_x_gated", Status.GATED), ("hf_x_net", Status.NETWORK),
                          ("hf_token", Status.INVALID), ("", Status.INVALID)):
        out = io.BytesIO()
        code = hf_check.serve(io.BytesIO(f"{token}\n".encode()), out)
        found = json.loads(out.getvalue())
        assert found["status"] == status and code == (0 if status == Status.OK else 1)
    assert hf_check.describe(hf_check.check("hf_x_gated")) == hf_check.gated_text("wespeaker-voxceleb-resnet34-LM")   # sem dono


def test_only_a_real_401_marks_the_token_invalid():
    http = type("HfHubHTTPError", (Exception,), {})
    assert hf_check.classify(http("401 Client Error: Unauthorized for url")) == (Status.INVALID, hf_check.INVALID_TEXT)
    assert hf_check.classify(http("Invalid response from the server")) is None         # conta tentativa no worker


def test_a_check_stuck_in_native_code_becomes_no_answer_within_the_deadline(monkeypatch):
    gate = threading.Event()
    monkeypatch.setattr(hf_check, "check", lambda _token: gate.wait(5.0) and {})
    found = hf_check.within("hf_x", 0.05)
    gate.set()
    assert found["status"] == Status.TIMEOUT and found["message"] == hf_check.TIMEOUT_TEXT


@pytest.mark.xdist_group("subprocesso")
@pytest.mark.lento
def test_the_cli_reads_the_token_from_stdin_and_answers_one_json_line(tmp_path):
    env = {**os.environ, "LISTENER_HF": "fake"}
    done = subprocess.run([sys.executable, "-m", "listener", "--hf-check"], input=b"hf_x_gated\n", capture_output=True,
                          timeout=120, cwd=ROOT, env=env, check=False)
    found = json.loads(done.stdout.decode("utf-8").strip().splitlines()[-1])
    assert done.returncode == 1 and found["status"] == Status.GATED and found["repo"] == hf_check.EMBEDDING_REPO
