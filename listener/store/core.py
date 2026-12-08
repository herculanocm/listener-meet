"""Núcleo do Store (F1.2 M-01, M-02, M-18, M-19; F2): caminhos, conexão SQLite por thread, arquivos mensais anexados sob
demanda (áudio e tela, F5.27), migrações delegadas a `store/migrations.py`, `transaction()` e papéis (`StoreRole`: APP
migra e escreve; WORKER escreve main sem migrar e lê áudio em mmap; READONLY abre tudo em `mode=ro`). F5.18 (PF-26):
main com `cache_size` 32 MB e `mmap_size` 256 MB. O `listener-audio.db` legado nunca é apagado nem renomeado (CP3)."""
from __future__ import annotations

import dataclasses
import sqlite3
import threading
from collections import OrderedDict
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from datetime import date, datetime
from enum import Enum
from pathlib import Path
from typing import Any

import numpy as np

from ..log import get_logger
from ..model import StoreRole
from . import migrations as _mig
from .attached import AttachedFiles
from .migrations import AUDIO_PY_MIGRATIONS, MAIN_PY_MIGRATIONS, PyMigration, _add_columns  # noqa: F401
from .schema import (  # noqa: F401
    AUDIO_MIGRATIONS, AUDIO_PAGE_SIZE, AUDIO_SCHEMA_VERSION, MAIN_MIGRATIONS, MAIN_SCHEMA_VERSION,
    MAIN_V6_COLUMNS, MAIN_V7_COLUMNS, fts5_error,
)
from .screen_file import screen_files

log = get_logger("store")

MAIN_FILE = "listener.db"
LEGACY_AUDIO_FILE = "listener-audio.db"
AUDIO_FILE_PREFIX = "listener-audio-"
WAL_AUTOCHECKPOINT = 4000        # páginas de 4 KB (~16 MB); no SQLite vale para a conexão inteira
WAL_AUTOCHECKPOINT_32K = 500     # F5.28: ~16 MB em bancos de 32 KB (audio_* e screen_*)
WAL_32K_BYTES = WAL_AUTOCHECKPOINT_32K * AUDIO_PAGE_SIZE
MAX_ATTACHED = 8                 # anexos simultâneos por conexão (áudio e, F5.27, tela); os menos usados são desanexados
VACUUM_MAX_BYTES = 100_000_000   # só arquivos legados pequenos recebem VACUUM para mudar o page_size
BUSY_TIMEOUT_S = 5.0
AUDIO_MMAP_BYTES = 256 * 1024 * 1024   # worker da F2: horas de FLAC lidas por mmap, sem cópia para o cache de páginas
# F5.18 (PF-26, M-09): o main do app e dos workers com 32 MB de cache de páginas e 256 MB de mapa (carga das assinaturas -21 %,
# 200 vetores por id -22 %, FTS onipresente -13 %); o SQLite só gasta o que o arquivo ocupa (o main é pequeno)
MAIN_CACHE_KIB = 32768
MAIN_MMAP_BYTES = 256 * 1024 * 1024


def _now() -> str:
    """Hora local com offset (ISO 8601), por exemplo 2026-10-24T18:03:12.345-03:00 (F1.1 A5)."""
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def with_offset(value: str | None) -> str | None:
    """Reescreve uma data ISO sem fuso como hora local com offset; datas já com offset ou vazias voltam iguais."""
    if not value:
        return value
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return value
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return dt.isoformat(timespec="milliseconds")


def json_default(o: object) -> Any:
    """Serializa numpy, datas, dataclasses (`asdict`), enumerações e conjuntos (lista ordenada) em `events.data`,
    `config_json` e `llm_calls`; o resto levanta `TypeError` em vez de virar texto (M-14, F3 item 16)."""
    if isinstance(o, np.integer):
        return int(o)
    if isinstance(o, np.floating):
        return float(o)
    if isinstance(o, np.ndarray):
        return o.tolist()
    if isinstance(o, datetime | date):
        return o.isoformat()
    if isinstance(o, Enum):
        return o.value
    if dataclasses.is_dataclass(o) and not isinstance(o, type):
        return dataclasses.asdict(o)
    if isinstance(o, frozenset | set):
        return sorted(o, key=lambda v: (str(type(v)), str(v)))
    if isinstance(o, bytes | bytearray | memoryview):
        return f"<{len(o)} bytes>"
    raise TypeError(f"não sei serializar {type(o).__name__} em JSON")


def audio_file_for(started_at: str) -> str:
    """Nome do arquivo de áudio do mês de uma data ISO: 2026-10-24T... -> listener-audio-2026-10.db."""
    month = datetime.fromisoformat(started_at).strftime("%Y-%m")
    return f"{AUDIO_FILE_PREFIX}{month}.db"


def schema_for(file_name: str) -> str:
    """Nome do schema anexado: legado -> `audio`; listener-audio-2026-10.db -> `audio_2026_10`."""
    if file_name == LEGACY_AUDIO_FILE:
        return "audio"
    stem = file_name.removeprefix(AUDIO_FILE_PREFIX).removesuffix(".db").replace("-", "_")
    if not stem.replace("_", "").isdigit():
        raise ValueError(f"nome de arquivo de áudio inesperado: {file_name}")
    return f"audio_{stem}"


class _Local(threading.local):
    def __init__(self) -> None:
        self.conn: sqlite3.Connection | None = None
        self.attached: OrderedDict[str, str] = OrderedDict()   # schema -> arquivo, do menos ao mais recente
        self.in_tx = False
        self.wal_bytes: dict[str, int] = {}                    # F5.28: bytes gravados por anexo de 32 KB desde o último checkpoint


class Core:
    """Conexões, anexos e migrações. Os repositórios (`settings`, `meetings`, `audio`) só conhecem isto."""

    def __init__(self, base_dir: str | Path, role: StoreRole = StoreRole.APP):
        self.base_dir = Path(base_dir)
        self.role = role
        self.main_path = self.base_dir / MAIN_FILE
        self._local = _Local()
        self._conns: list[sqlite3.Connection] = []
        self._lock = threading.Lock()
        self._ready_files: set[str] = set()          # arquivos de áudio já migrados ou verificados neste processo
        self._meeting_files: dict[int, str] = {}
        self.files = AttachedFiles()                  # F5.6 (R-02): os anexos de áudio deste processo, por arquivo
        self._closed = False
        self._local_writes = 0                        # F5.28: contador monotônico de escritas desta instância (PRAGMA data_version)
        self.main_version = 0
        if role == StoreRole.APP:
            self.base_dir.mkdir(parents=True, exist_ok=True)
        elif not self.main_path.exists():
            raise FileNotFoundError(f"não existe banco em {self.base_dir}")
        conn = self.conn()
        if role == StoreRole.APP:
            self._migrate_main(conn)
            self.main_version = self._version(conn, "main")
        else:
            self.main_version = self._version(conn, "main") if self._has_table(conn, "main", "schema_migrations") else 0
            if self.main_version > MAIN_SCHEMA_VERSION:
                raise RuntimeError(f"o banco está na versão {self.main_version} e este app conhece até a "
                                   f"{MAIN_SCHEMA_VERSION}: atualize o app")
            if role == StoreRole.WORKER and self.main_version < MAIN_SCHEMA_VERSION:
                raise RuntimeError(f"o banco está na versão {self.main_version} e o worker precisa da {MAIN_SCHEMA_VERSION}: "
                                   "abra o app uma vez para migrar")
        current = self.current_audio_file()
        if role == StoreRole.APP or (self.base_dir / current).exists():
            self.attach(current)                     # o legado, o `Store` anexa (F5.6: só sem o VACUUM pendente, R-02)

    @property
    def readonly(self) -> bool:
        return self.role == StoreRole.READONLY

    # ---------------------------------------------------------------- conexões
    def conn(self) -> sqlite3.Connection:
        """Conexão desta thread, criada sob demanda com os mesmos pragmas e o arquivo de áudio do mês anexado."""
        c = self._local.conn
        if c is not None:
            return c
        if self._closed:
            raise RuntimeError("Store fechado")
        c = self._connect()
        self._local.conn = c
        self._local.attached = OrderedDict()
        self._local.wal_bytes = {}
        with self._lock:
            self._conns.append(c)
        return c

    def _connect(self) -> sqlite3.Connection:
        # `uri=True` sempre: o ATTACH do áudio em `file:...?mode=ro` só é interpretado como URI quando a conexão foi aberta
        # com SQLITE_OPEN_URI (a sqlite3.dll do Windows não tem SQLITE_USE_URI); caminho simples continua aceito (R2-02)
        if self.readonly:
            c = sqlite3.connect(f"{self.main_path.as_uri()}?mode=ro", uri=True, autocommit=True, timeout=BUSY_TIMEOUT_S,
                                check_same_thread=False)
        else:
            c = sqlite3.connect(str(self.main_path), uri=True, autocommit=True, timeout=BUSY_TIMEOUT_S, check_same_thread=False)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys = ON")
        if not self.readonly:
            c.execute("PRAGMA journal_mode = WAL")
            c.execute("PRAGMA synchronous = NORMAL")
            c.execute(f"PRAGMA wal_autocheckpoint = {WAL_AUTOCHECKPOINT}")
            # F5.18 (PF-26): com o nome do schema, para que o limite não vire o padrão da conexão e alcance os arquivos de áudio
            # anexados depois: no app, um mapa deles impediria o encolhimento (F5.6 R-01); o worker os mapeia por conta própria em
            # `attach`. Conferido: `PRAGMA mmap_size = N` sem schema vale para todo ATTACH seguinte; `main.mmap_size`, só para o main.
            c.execute(f"PRAGMA main.cache_size = -{MAIN_CACHE_KIB}")
            c.execute(f"PRAGMA main.mmap_size = {MAIN_MMAP_BYTES}")
        return c

    def close_thread(self) -> None:
        """Fecha a conexão da thread atual (a thread de trabalho chama ao terminar)."""
        c = self._local.conn
        if c is None:
            return
        self._local.conn = None
        self.files.detached(self._local.attached.values())
        self._local.attached = OrderedDict()
        self._local.wal_bytes = {}
        with self._lock, suppress(ValueError):
            self._conns.remove(c)
        with suppress(sqlite3.Error):
            c.close()

    def close(self) -> None:
        """Fecha todas as conexões; checkpoint PASSIVE antes (não espera leitores de outro processo)."""
        if self._closed:
            return
        self._closed = True
        with self._lock:
            conns, self._conns = list(self._conns), []
        for i, c in enumerate(conns):
            if i == 0 and not self.readonly:
                with suppress(sqlite3.Error):
                    c.execute("PRAGMA wal_checkpoint(PASSIVE)")
            with suppress(sqlite3.Error):
                c.close()
        self.files.clear()
        self._local.conn = None
        self._local.attached = OrderedDict()
        self._local.wal_bytes = {}

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """`BEGIN IMMEDIATE` ... `COMMIT` (ou `ROLLBACK`) na conexão desta thread; reentrante dentro da mesma thread."""
        c = self.conn()
        if self._local.in_tx:
            yield c
            return
        c.execute("BEGIN IMMEDIATE")
        self._local.in_tx = True
        try:
            yield c
        except BaseException:
            with suppress(sqlite3.Error):
                c.execute("ROLLBACK")
            raise
        else:
            c.execute("COMMIT")
            self._local_writes += 1
        finally:
            self._local.in_tx = False

    @contextmanager
    def snapshot(self) -> Iterator[sqlite3.Connection]:
        """Leitura consistente (`BEGIN` adiado ... `COMMIT`): todas as consultas dentro veem o mesmo estado do banco, mesmo
        com outro processo gravando no meio (WAL); não trava quem grava. Só leitura (nada de `ATTACH` nem escrita dentro).
        Reentrante: dentro de uma transação já aberta nesta thread, só a reaproveita (F5 R5-03: o cache das assinaturas lê a
        versão, as assinaturas e o `mu` do mesmo instante)."""
        c = self.conn()
        if self._local.in_tx:
            yield c
            return
        c.execute("BEGIN")
        self._local.in_tx = True
        try:
            yield c
        finally:
            self._local.in_tx = False
            with suppress(sqlite3.Error):
                c.execute("COMMIT")

    # ---------------------------------------------------------------- linhas
    def q(self, sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
        return self.conn().execute(sql, params).fetchall()

    def insert(self, sql: str, params: tuple[Any, ...] = ()) -> int:
        cur = self.conn().execute(sql, params)
        self._local_writes += 1
        return int(cur.lastrowid or 0)

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> int:
        n = int(self.conn().execute(sql, params).rowcount)
        self._local_writes += 1
        return n

    def main_stamp(self) -> tuple[int, int]:
        """F5.28: `(PRAGMA main.data_version, escritas locais)`: muda com commit de outra conexão ou desta instância."""
        dv = int(self.conn().execute("PRAGMA main.data_version").fetchone()[0])
        return dv, self._local_writes

    def maybe_checkpoint_32k(self, schema: str, written_bytes: int) -> bool:
        """F5.28: no SQLite, `PRAGMA <schema>.wal_autocheckpoint` altera a conexão inteira (inclusive `main` de 4 KB).
        Para limitar o WAL dos anexos de 32 KB a ~500 páginas (~16 MB) mantendo `main` em 4000, fazemos checkpoint PASSIVE
        só nesse schema ao atingir `WAL_32K_BYTES`."""
        if self.readonly or written_bytes <= 0:
            return False
        c = self.conn()
        total = self._local.wal_bytes.get(schema, 0) + int(written_bytes)
        if total < WAL_32K_BYTES or self._local.in_tx or c.in_transaction:
            self._local.wal_bytes[schema] = total
            return False
        self._local.wal_bytes[schema] = 0
        try:
            c.execute(f"PRAGMA {schema}.wal_checkpoint(PASSIVE)")
        except sqlite3.Error as e:
            log.debug("checkpoint 32k em %s adiado: %s", schema, e)
            return False
        return True

    # ---------------------------------------------------------------- migrações (delegadas a `store/migrations.py`)
    _has_table = staticmethod(_mig.has_table)
    _version = staticmethod(_mig.version)
    _apply = _mig.apply
    _migrate_main = _mig.migrate_main
    _prepare_audio = _mig.prepare_audio
    _check_audio = staticmethod(_mig.check_audio)
    _maybe_vacuum = staticmethod(_mig.maybe_vacuum)

    # ---------------------------------------------------------------- arquivos de áudio
    def current_audio_file(self) -> str:
        return audio_file_for(_now())

    def audio_files(self) -> list[str]:
        """Arquivos de áudio presentes na pasta: o legado primeiro, depois os mensais em ordem."""
        out = [LEGACY_AUDIO_FILE] if (self.base_dir / LEGACY_AUDIO_FILE).exists() else []
        out += sorted(p.name for p in self.base_dir.glob(f"{AUDIO_FILE_PREFIX}????-??.db"))
        return out

    def attach(self, file_name: str) -> str:
        """Garante o arquivo anexado na conexão desta thread (migrado uma vez por processo); devolve o schema."""
        c = self.conn()
        schema = schema_for(file_name)
        attached = self._local.attached
        if schema in attached:
            attached.move_to_end(schema)
            return schema
        path = self.base_dir / file_name
        new_file = not path.exists() or path.stat().st_size == 0
        audio_ro = self.role != StoreRole.APP          # worker e --check nunca escrevem no áudio
        if audio_ro and new_file:
            raise FileNotFoundError(f"arquivo de áudio ausente: {path}")
        self.release_audio(MAX_ATTACHED - 1)
        self.files.attaching(file_name)               # F5.6 (R-02): conta e interrompe o VACUUM inteiro deste arquivo
        if audio_ro:
            c.execute(f"ATTACH DATABASE ? AS {schema}", (f"{path.as_uri()}?mode=ro",))
        else:
            c.execute(f"ATTACH DATABASE ? AS {schema}", (str(path),))
        attached[schema] = file_name
        with self._lock:
            ready = file_name in self._ready_files
        if not ready:
            self._prepare_audio(c, schema, path, new_file)
            with self._lock:
                self._ready_files.add(file_name)
        if self.role == StoreRole.APP:
            c.execute(f"PRAGMA {schema}.synchronous = NORMAL")
        elif self.role == StoreRole.WORKER:
            c.execute(f"PRAGMA {schema}.mmap_size = {AUDIO_MMAP_BYTES}")
        return schema

    def release_audio(self, keep: int = 0) -> None:
        """Desanexa desta conexão os arquivos (de áudio e, F5.27, da tela) menos usados até sobrarem `keep` (nunca no meio de uma
        transação). F5.6: o worker ocioso solta os mapas, que impedem o arquivo de encolher (R-01), e um arquivo sem anexo
        pode receber o VACUUM inteiro (R-02)."""
        c, attached = self._local.conn, self._local.attached
        while c is not None and len(attached) > keep and not self._local.in_tx:
            schema, file_name = attached.popitem(last=False)
            self._local.wal_bytes.pop(schema, None)
            c.execute(f"DETACH DATABASE {schema}")
            self.files.detached([file_name])

    def audio_schema_for_meeting(self, meeting_id: int) -> str | None:
        """Schema do arquivo de áudio da reunião, anexando se preciso; None quando a reunião não tem arquivo."""
        file = self._meeting_files.get(meeting_id)
        if file is None:
            if self.main_version >= 3:
                row = self.conn().execute("SELECT audio_file FROM meetings WHERE id = ?", (meeting_id,)).fetchone()
                if row is None:
                    return None
                file = row[0]
            if file is None and (self.base_dir / LEGACY_AUDIO_FILE).exists():
                file = LEGACY_AUDIO_FILE
            if file is None:
                return None
            self._meeting_files[meeting_id] = file
        return self.attach(file)

    def forget_meeting(self, meeting_id: int) -> None:
        self._meeting_files.pop(meeting_id, None)

    def db_sizes(self) -> dict[str, Any]:
        def size(p: Path) -> int:
            return sum(f.stat().st_size for s in ("", "-wal", "-shm") if (f := Path(str(p) + s)).exists())
        files = {name: size(self.base_dir / name) for name in self.audio_files()}
        screen = {name: size(self.base_dir / name) for name in screen_files(self.base_dir)}      # F5.27
        return {"main": size(self.main_path), "audio": sum(files.values()), "audio_files": files, "screen": sum(screen.values()),
                "screen_files": screen}
