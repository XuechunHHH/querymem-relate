"""Source and target engines, all without a separately installed server.

`ENGINES` maps each engine name to its sqlglot dialect and how to connect. sqlite and duckdb run
in-process with fresh in-memory databases per check. postgres comes from pgserver: one PostgreSQL
16 child process per Python process, deleted at exit. On macOS and Linux it listens on a Unix
socket only. On Windows pgserver uses a local 127.0.0.1 port with trust auth (see the README).
Set PG_DSN to use another Postgres.

User SQL is untrusted: it may come from an agent that copied it from anywhere. So every engine runs
it with the least privilege that still lets a check work, and every statement has a client-side
deadline that the SQL cannot turn off:
- postgres: a NOSUPERUSER role without CREATE on the database, in a schema the admin creates for
  the check and drops afterwards. A superuser could run shell commands with COPY ... TO PROGRAM.
- duckdb: external access off, memory and threads capped, and the configuration locked.
- sqlite: ATTACH denied, so no file writes.
"""

from __future__ import annotations

import atexit
import importlib.util
import itertools
import os
import re
import shutil
import signal
import sqlite3
import sys
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterator

import duckdb
import sqlglot
from sqlglot.tokens import TokenType

from querymem_relate.differential import JsonText, ResourceLimit, StatementTimeout  # noqa: F401 - re-exported

Executor = Callable[[str], list[tuple]]

# Limits for untrusted SQL. One check (setup plus query, on both engines) shares CHECK_TIMEOUT_S.
STATEMENT_TIMEOUT_S = 10.0
CHECK_TIMEOUT_S = 30.0
MAX_STATEMENTS = 1000
MAX_RESULT_ROWS = 100_000
MAX_RESULT_BYTES = 64 * 1024 * 1024
FETCH_BATCH = 1000

PG_LOCALE = "en_US.UTF-8"
PG_ROLE = "qm_runner"
DUCKDB_SETTINGS = {
    "enable_external_access": False,
    "memory_limit": "2GB",
    "threads": 4,
    "max_temp_directory_size": "1GB",
}
# A PG_DSN role that can reach any of these, directly or through membership, can run programs or
# touch server files.
PG_DANGEROUS_ROLES = ("pg_execute_server_program", "pg_read_server_files", "pg_write_server_files")
DISPLAY = {"sqlite": "SQLite", "postgres": "PostgreSQL", "duckdb": "DuckDB"}


class EngineError(Exception):
    """The engine could not start or connect. `fix` tells the user what to do."""

    def __init__(self, message: str, fix: str):
        super().__init__(message)
        self.fix = fix


class SetupError(Exception):
    """The --setup SQL failed. `side` is the engine it failed on."""

    def __init__(self, message: str, side: str):
        super().__init__(message)
        self.side = side


def sanitize(message: object) -> str:
    """First line of an engine error, with local paths replaced by placeholders."""
    text = str(message).strip()
    line = text.splitlines()[0] if text else ""
    line = re.sub(r"(host=)?/[^\s\"']*querymem-pg-[^\s\"']*", "<local socket>", line)
    for path, label in ((tempfile.gettempdir(), "<tmp>"), (str(Path.home()), "~")):
        line = line.replace(os.path.realpath(path), label).replace(path, label)
    return line


def split(sql: str, dialect: str) -> list[str]:
    """Split on statement-ending semicolons, using sqlglot's tokenizer so a ';' inside a string
    literal or a comment does not split."""
    tokens = sqlglot.Dialect.get_or_raise(dialect).tokenize(sql)
    parts, start = [], 0
    for tok in tokens:
        if tok.token_type == TokenType.SEMICOLON:
            parts.append(sql[start:tok.start])
            start = tok.end + 1
    parts.append(sql[start:])
    return [p.strip() for p in parts if p.strip()]


# ---- sqlite -------------------------------------------------------------------------------------


def _sqlite_connect():
    conn = sqlite3.connect(":memory:")
    conn.set_authorizer(lambda action, *_: sqlite3.SQLITE_DENY if action == sqlite3.SQLITE_ATTACH else sqlite3.SQLITE_OK)
    return conn


# ---- postgres -----------------------------------------------------------------------------------

_pg_server = None
_pg_admin_dsn: str | None = None  # pgserver only: the superuser, used to create and drop check schemas
_pg_dsn_cache: str | None = None  # the DSN checked SQL runs as
_pg_checks = itertools.count()


def _pg_available() -> bool:
    if os.environ.get("PG_DSN"):
        return importlib.util.find_spec("psycopg") is not None
    return importlib.util.find_spec("pgserver") is not None and importlib.util.find_spec("psycopg") is not None


def _pg_install_hint() -> str:
    if os.environ.get("PG_DSN"):
        return "PG_DSN needs the Postgres driver. Run `uv sync --extra postgres`."
    if sys.platform == "linux" and os.uname().machine == "aarch64":
        return "pgserver has no Linux aarch64 build. Set PG_DSN to a disposable Postgres."
    if sys.version_info >= (3, 13):
        return "pgserver needs Python 3.12 or earlier. Use the pinned 3.12 (`uv python pin 3.12`), or set PG_DSN."
    return "Run `uv sync --extra postgres`, or set PG_DSN."


def install_signal_handlers() -> None:
    """atexit cleanup (pgserver's server, DuckDB spill directories) does not run when SIGTERM or
    SIGHUP kills the process. Turn both into a normal exit so it does."""
    for sig, code in ((getattr(signal, "SIGTERM", None), 143), (getattr(signal, "SIGHUP", None), 129)):
        if sig is not None and signal.getsignal(sig) is signal.SIG_DFL:
            signal.signal(sig, lambda *_, code=code: sys.exit(code))


def _check_dsn_role(conn) -> None:
    """Refuse a role that is, or can SET ROLE to, a superuser, a CREATEROLE or BYPASSRLS role, or a
    role that runs programs or touches server files. Checked SQL can run SET ROLE itself."""
    held = [r[0] for r in conn.execute(
        "SELECT r.rolname FROM pg_roles r "
        "WHERE (r.rolsuper OR r.rolcreaterole OR r.rolbypassrls OR r.rolname = ANY(%s)) "
        "AND pg_has_role(current_user, r.oid, 'MEMBER') ORDER BY 1",
        (list(PG_DANGEROUS_ROLES),),
    ).fetchall()]
    if held:
        raise EngineError(
            f"PG_DSN's role can act as {', '.join(held)}, which lets checked SQL run programs or reach server files.",
            "Point PG_DSN at a disposable database with a plain role that has only CONNECT and CREATE on it.",
        )


def _pg_dsn() -> str:
    """DSN that checked SQL runs as.

    With pgserver: initdb takes its locale from the machine (en_US on a laptop, C on a CI runner),
    so checks use a database created with a fixed locale, as a NOSUPERUSER role.
    """
    global _pg_server, _pg_admin_dsn, _pg_dsn_cache
    if _pg_dsn_cache is not None:
        return _pg_dsn_cache
    import psycopg
    from psycopg.conninfo import make_conninfo

    if os.environ.get("PG_DSN"):
        dsn = os.environ["PG_DSN"]
        try:
            with psycopg.connect(dsn, autocommit=True) as c:
                _check_dsn_role(c)
        except psycopg.Error as e:
            raise EngineError(f"Cannot connect with PG_DSN: {sanitize(e)}", "Check PG_DSN.") from None
        _pg_dsn_cache = dsn
        return dsn

    if hasattr(os, "geteuid") and os.geteuid() == 0:
        raise EngineError(
            "pgserver changes the host when run as root (it adds a system user and opens directory permissions).",
            "Run as a normal user, or set PG_DSN.",
        )
    import pgserver

    install_signal_handlers()
    try:
        _pg_server = pgserver.get_server(tempfile.mkdtemp(prefix="querymem-pg-"), cleanup_mode="delete")
        admin_uri = _pg_server.get_uri()
        with psycopg.connect(admin_uri, autocommit=True) as admin:
            admin.execute(f"CREATE DATABASE querymem TEMPLATE template0 LOCALE '{PG_LOCALE}'")
            admin.execute(f"CREATE ROLE {PG_ROLE} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE")
            admin.execute(f"GRANT CONNECT ON DATABASE querymem TO {PG_ROLE}")
        _pg_admin_dsn = make_conninfo(admin_uri, dbname="querymem")
        with psycopg.connect(_pg_admin_dsn, autocommit=True) as admin:
            admin.execute("REVOKE ALL ON SCHEMA public FROM PUBLIC")
    except psycopg.errors.WrongObjectType as e:
        raise EngineError(
            f"Postgres could not create a database with locale {PG_LOCALE}: {sanitize(e)}",
            f"Install the {PG_LOCALE} locale (for example `locale-gen {PG_LOCALE}`), or set PG_DSN.",
        ) from None
    except Exception as e:  # noqa: BLE001 - any start failure becomes an engine error
        raise EngineError(f"Postgres did not start: {sanitize(e)}", "Set PG_DSN to a disposable Postgres.") from None
    _pg_dsn_cache = make_conninfo(admin_uri, dbname="querymem", user=PG_ROLE)
    return _pg_dsn_cache


@contextmanager
def _pg_session() -> Iterator:
    import psycopg

    dsn = _pg_dsn()
    # A random suffix, so a reused pid on a shared PG_DSN database never collides.
    schema = f"qm_{uuid.uuid4().hex[:12]}_{next(_pg_checks)}"
    try:
        if _pg_admin_dsn:  # pgserver: the admin owns schema creation, so the role needs no CREATE
            with psycopg.connect(_pg_admin_dsn, autocommit=True) as admin:
                admin.execute(f"CREATE SCHEMA {schema} AUTHORIZATION {PG_ROLE}")
        conn = psycopg.connect(dsn, autocommit=True)
        _load_json_as_text(conn)
        _load_intervals_like_duckdb(conn)
        if not _pg_admin_dsn:
            conn.execute(f"CREATE SCHEMA {schema}")
        conn.execute(f"SET search_path TO {schema}")
    except psycopg.Error as e:
        raise EngineError(
            f"Cannot open a Postgres check session: {sanitize(e)}",
            "With PG_DSN, grant the role CONNECT and CREATE on the database.",
        ) from None
    try:
        yield conn
    finally:
        _pg_cleanup(conn, schema)


def _load_json_as_text(conn) -> None:
    from psycopg.types.string import TextLoader

    class _JsonLoader(TextLoader):
        def load(self, data):
            return JsonText(super().load(data))

    for name in ("json", "jsonb"):
        conn.adapters.register_loader(name, _JsonLoader)


_PG_INTERVAL_PART = re.compile(r"([+-]?\d+) (year|mon|day)s?")
_PG_INTERVAL_TIME = re.compile(r"([+-])?(\d+):(\d+):(\d+(?:\.\d+)?)$")


def _load_intervals_like_duckdb(conn) -> None:
    """psycopg turns '63 years 10 mons' into days with 365.25-day years, while DuckDB's driver uses
    30-day months. Load Postgres intervals the DuckDB way, so equal intervals compare equal. The
    month and day parts still fold together, as they do in DuckDB's timedelta.

    It parses Postgres's default output style ('63 years 10 mons 11 days -04:05:06.5') and leaves
    the session's intervalstyle alone, so interval::text in checked SQL is unchanged."""
    import datetime

    from psycopg.types.string import TextLoader

    class _IntervalLoader(TextLoader):
        def load(self, data):
            text = super().load(data)
            days = 0
            for n, unit in _PG_INTERVAL_PART.findall(text):
                days += int(n) * {"year": 360, "mon": 30, "day": 1}[unit]
            td = datetime.timedelta(days=days)
            if m := _PG_INTERVAL_TIME.search(text):
                sign, h, mi, sec = m.groups()
                t = datetime.timedelta(hours=int(h), minutes=int(mi), seconds=float(sec))
                td += -t if sign == "-" else t
            return td

    conn.adapters.register_loader("interval", _IntervalLoader)


def _pg_cleanup(conn, schema: str) -> None:
    """Checked SQL may leave a transaction open or aborted, so roll it back before dropping."""
    import psycopg

    try:
        # autocommit connection: an explicit BEGIN in checked SQL is only visible to the server, so
        # issue ROLLBACK directly. Outside a transaction it is a harmless warning.
        conn.execute("ROLLBACK")
    except psycopg.Error:
        pass
    try:
        if _pg_admin_dsn:
            conn.close()
            with psycopg.connect(_pg_admin_dsn, autocommit=True) as admin:
                admin.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
        else:
            conn.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
    except psycopg.Error:
        pass  # ponytail: a schema that cannot be dropped stays until the server exits
    finally:
        conn.close()


# ---- registry -----------------------------------------------------------------------------------


@dataclass
class Engine:
    dialect: str
    available: Callable[[], bool]
    session: Callable[[], object]  # a context manager that yields a connection
    version: Callable[[object], str]
    cancel: Callable[[object], None] | None = None  # interrupts a running statement from another thread
    install: str = ""


@contextmanager
def _closing(factory) -> Iterator:
    conn = factory()
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def _duckdb_session() -> Iterator:
    """DuckDB spills to `temp_directory`, which defaults to `.tmp` in the caller's directory. Give
    each connection a private, size-capped one, removed on close and at exit."""
    spill = tempfile.mkdtemp(prefix="querymem-duckdb-")
    atexit.register(shutil.rmtree, spill, True)
    conn = duckdb.connect(config={**DUCKDB_SETTINGS, "temp_directory": spill, "lock_configuration": True})
    try:
        yield conn
    finally:
        conn.close()
        shutil.rmtree(spill, ignore_errors=True)


ENGINES: dict[str, Engine] = {
    "sqlite": Engine(
        "sqlite", lambda: True, lambda: _closing(_sqlite_connect), lambda _c: f"sqlite {sqlite3.sqlite_version}",
    ),
    "duckdb": Engine(
        "duckdb", lambda: True, _duckdb_session,
        lambda _c: f"duckdb {duckdb.__version__}", cancel=lambda c: c.interrupt(),
    ),
    "postgres": Engine(
        "postgres",
        _pg_available,
        _pg_session,
        lambda c: "postgres {} ({})".format(*c.execute(
            "SELECT current_setting('server_version'), datcollate FROM pg_database WHERE datname = current_database()"
        ).fetchone()),
        cancel=lambda c: c.cancel_safe(),
        install="uv sync --extra postgres",
    ),
}


def available(engine: str) -> bool:
    return engine in ENGINES and ENGINES[engine].available()


def install_hint(engine: str) -> str:
    return _pg_install_hint() if engine == "postgres" else f"Run `{ENGINES[engine].install or 'uv sync'}`."


@dataclass
class Budget:
    """Shared by every statement of one check, so N statements cannot take N times the limit."""

    deadline: float
    statements: int = 0

    @classmethod
    def new(cls, seconds: float | None = None) -> "Budget":
        return cls(time.monotonic() + (CHECK_TIMEOUT_S if seconds is None else seconds))

    def next_timeout(self) -> float:
        self.statements += 1
        if self.statements > MAX_STATEMENTS:
            raise ResourceLimit(f"more than {MAX_STATEMENTS} statements in one check")
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise StatementTimeout(f"check timed out after {CHECK_TIMEOUT_S:g} s")
        return min(STATEMENT_TIMEOUT_S, remaining)


def _size(row: tuple) -> int:
    return sum(len(c) if isinstance(c, (str, bytes)) else 16 for c in row)


def _fetch_capped(cur) -> list[tuple]:
    """Fetch in batches and stop at the row and byte caps. psycopg buffers a whole result on the
    client before the first fetch, so for Postgres this bounds what is kept and compared, not what
    the driver received."""
    rows: list[tuple] = []
    size = 0
    while batch := cur.fetchmany(FETCH_BATCH):
        rows.extend(batch)
        size += sum(_size(r) for r in batch)
        if len(rows) > MAX_RESULT_ROWS or size > MAX_RESULT_BYTES:
            raise ResourceLimit(f"result larger than {MAX_RESULT_ROWS} rows or {MAX_RESULT_BYTES // 2**20} MB")
    return rows


def _execute(conn, stmt: str, dialect: str, budget: Budget):
    """Run one statement with a deadline the SQL cannot change. sqlite checks it from a progress
    handler. duckdb and postgres are cancelled from a timer thread."""
    limit = budget.next_timeout()
    timed_out = threading.Event()
    if dialect == "sqlite":
        deadline = time.monotonic() + limit

        def over() -> int:
            if time.monotonic() > deadline:
                timed_out.set()
                return 1
            return 0

        conn.set_progress_handler(over, 10_000)
        timer = None
    else:
        cancel = ENGINES[dialect].cancel

        def fire() -> None:
            timed_out.set()
            cancel(conn)

        timer = threading.Timer(limit, fire)
        timer.daemon = True
        timer.start()
    try:
        cur = conn.execute(stmt)
        return cur, (_fetch_capped(cur) if cur.description else [])
    except ResourceLimit:
        raise
    except Exception:
        if timed_out.is_set():
            raise StatementTimeout(f"statement timed out after {limit:g} s") from None
        raise
    finally:
        if timer:
            timer.cancel()
        if dialect == "sqlite":
            conn.set_progress_handler(None, 0)


def _run(conn, sql: str, dialect: str, budget: Budget) -> list[tuple]:
    """Run each statement and return the rows of the last one. JSON values come back as JsonText
    on both DuckDB and Postgres, so they compare as JSON and stay distinct from NULL and text."""
    rows: list[tuple] = []
    for stmt in split(sql, dialect):
        cur, rows = _execute(conn, stmt, dialect, budget)
        if dialect == "duckdb" and cur.description:
            json_cols = {i for i, d in enumerate(cur.description) if str(d[1]) == "JSON"}
            if json_cols:
                rows = [tuple(JsonText(v) if i in json_cols and isinstance(v, str) else v for i, v in enumerate(r)) for r in rows]
    return rows


@contextmanager
def executors(source: str, target: str, setup: str = "", check_timeout: float | None = None) -> Iterator[tuple[Executor, Executor]]:
    """Yield (source_exec, target_exec), each with `setup` already run. Connections close and the
    Postgres schema is dropped when the block exits.

    `setup` is in the source dialect. The target gets the sqlglot transpile of it.
    Raises EngineError if an engine cannot start, and SetupError if setup fails.
    """
    src_engine, tgt_engine = ENGINES[source], ENGINES[target]
    budget = Budget.new(check_timeout)  # an eval session passes a budget sized for all its queries
    with src_engine.session() as s, tgt_engine.session() as t:
        if setup.strip():
            try:
                _run(s, setup, source, budget)
            except Exception as e:  # noqa: BLE001
                raise SetupError(f"setup failed on {source}: {sanitize(e)}", source) from None
            try:
                for stmt in sqlglot.transpile(setup, read=source, write=target):
                    if stmt.strip():  # `;;` transpiles to an empty statement
                        _execute(t, stmt, target, budget)
            except Exception as e:  # noqa: BLE001
                raise SetupError(f"setup failed on {target} after transpile: {sanitize(e)}", target) from None
        yield (lambda sql: _run(s, sql, source, budget)), (lambda sql: _run(t, sql, target, budget))


def engine_versions(source: str, target: str) -> str:
    parts = []
    for name in (source, target):
        with ENGINES[name].session() as c:
            parts.append(ENGINES[name].version(c))
    return " / ".join([*parts, f"sqlglot {sqlglot.__version__}"])


def schema_from_setup(setup: str, dialect: str) -> dict:
    """Column types from CREATE TABLE statements, for sqlglot type annotation."""
    schema: dict[str, dict[str, str]] = {}
    for stmt in sqlglot.parse(setup, read=dialect) if setup.strip() else []:
        if stmt is not None and isinstance(stmt, sqlglot.exp.Create) and isinstance(stmt.this, sqlglot.exp.Schema):
            schema[stmt.this.this.name] = {
                c.name: (c.args["kind"].sql(dialect=dialect) if c.args.get("kind") else "TEXT")
                for c in stmt.this.expressions
                if isinstance(c, sqlglot.exp.ColumnDef)
            }
    return schema
