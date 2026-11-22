"""Ponteiro para a pasta do banco: o único arquivo que o app mantém fora do SQLite.

Sem ele o app não sabe onde o banco está (o usuário escolhe a pasta na primeira inicialização, D-026/D-029).
"""
from __future__ import annotations

import json
import os
import tempfile
from contextlib import suppress
from pathlib import Path

POINTER_NAME = "db-location.json"


def pointer_path(config_dir: Path) -> Path:
    return Path(config_dir) / POINTER_NAME


def read_db_dir(config_dir: Path) -> Path | None:
    p = pointer_path(config_dir)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        d = data.get("db_dir")
        return Path(d) if d else None
    except (FileNotFoundError, ValueError, OSError):
        return None


def write_db_dir(config_dir: Path, db_dir: Path) -> Path:
    """Grava o ponteiro da pasta do banco de forma atômica (arquivo temporário na mesma pasta + `os.replace`)."""
    p = pointer_path(config_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"db_dir": str(db_dir)}, ensure_ascii=False, indent=2)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=p.parent, prefix=f".{POINTER_NAME}.", suffix=".tmp",
                                         delete=False) as fh:
            tmp_path = Path(fh.name)
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        tmp_path.replace(p)
        tmp_path = None
    finally:
        if tmp_path is not None:
            with suppress(OSError):
                tmp_path.unlink()
    return p
