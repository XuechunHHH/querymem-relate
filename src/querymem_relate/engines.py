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

import importlib.util
import itertools
import json
import os
import re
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

Executor = Callable[[str], list[tuple]]

STATEMENT_TIMEOUT_S = 10.0
PG_LOCALE = "en_US.UTF-8"
PG_ROLE = "qm_runner"
DUCKDB_CONFIG = {
    "enable_external_access": False,
    "memory_limit": "2GB",
    "threads": 4,
    "lock_configuration": True,
}
# A PG_DSN role holding any of these can run programs or touch server files.
PG_DANGEROUS_ROLES = ("pg_execute_server_program", "pg_read_server_files", "pg_write_server_files")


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


class StatementTimeout(Exception):
    pass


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
    if sys.version_info >= (3, 13):
        return "pgserver needs Python 3.12 or earlier. Use the pinned 3.12 (`uv python pin 3.12`), or set PG_DSN."
    return "Run `uv sync --extra postgres`, or set PG_DSN."


def _exit_cleanly_on_signals() -> None:
    """pgserver deletes its server in an atexit hook, and atexit does not run when SIGTERM or
    SIGHUP kills the process. Turn both into a normal exit so the server and its directory go."""
    for sig, code in ((getattr(signal, "SIGTERM", None), 143), (getattr(signal, "SIGHUP", None), 129)):
        if sig is not None and signal.getsignal(sig) is signal.SIG_DFL:
            signal.signal(sig, lambda *_, code=code: sys.exit(code))


def _check_dsn_role(conn) -> None:
    row = conn.execute(
        "SELECT rolsuper, rolcreaterole, rolbypassrls, "
        + ", ".join(f"pg_has_role(current_user, '{r}', 'MEMBER')" for r in PG_DANGEROUS_ROLES)
        + " FROM pg_roles WHERE rolname = current_user"
    ).fetchone()
    names = ["superuser", "CREATEROLE", "BYPASSRLS", *PG_DANGEROUS_ROLES]
    held = [n for n, v in zip(names, row, strict=True) if v]
    if held:
        raise EngineError(
            f"PG_DSN connects as a role with {', '.join(held)}, which lets checked SQL run programs or reach server files.",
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

    _exit_cleanly_on_signals()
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


ENGINES: dict[str, Engine] = {
    "sqlite": Engine(
        "sqlite", lambda: True, lambda: _closing(_sqlite_connect), lambda _c: f"sqlite {sqlite3.sqlite_version}",
    ),
    "duckdb": Engine(
        "duckdb", lambda: True, lambda: _closing(lambda: duckdb.connect(config=DUCKDB_CONFIG)),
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


def _execute(conn, stmt: str, dialect: str):
    """Run one statement with a deadline the SQL cannot change. sqlite checks it from a progress
    handler. duckdb and postgres are cancelled from a timer thread."""
    timed_out = threading.Event()
    if dialect == "sqlite":
        deadline = time.monotonic() + STATEMENT_TIMEOUT_S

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

        timer = threading.Timer(STATEMENT_TIMEOUT_S, fire)
        timer.daemon = True
        timer.start()
    try:
        cur = conn.execute(stmt)
        return cur, (cur.fetchall() if cur.description else [])
    except Exception:
        if timed_out.is_set():
            raise StatementTimeout(f"statement timed out after {STATEMENT_TIMEOUT_S:g} s") from None
        raise
    finally:
        if timer:
            timer.cancel()
        if dialect == "sqlite":
            conn.set_progress_handler(None, 0)


def _run(conn, sql: str, dialect: str) -> list[tuple]:
    """Run each statement and return the rows of the last one. DuckDB JSON comes back as text,
    so it is parsed here to match psycopg, which returns json and jsonb as Python objects."""
    rows: list[tuple] = []
    for stmt in split(sql, dialect):
        cur, rows = _execute(conn, stmt, dialect)
        if dialect == "duckdb" and cur.description:
            json_cols = {i for i, d in enumerate(cur.description) if str(d[1]) == "JSON"}
            if json_cols:
                rows = [tuple(json.loads(v) if i in json_cols and isinstance(v, str) else v for i, v in enumerate(r)) for r in rows]
    return rows


@contextmanager
def executors(source: str, target: str, setup: str = "") -> Iterator[tuple[Executor, Executor]]:
    """Yield (source_exec, target_exec), each with `setup` already run. Connections close and the
    Postgres schema is dropped when the block exits.

    `setup` is in the source dialect. The target gets the sqlglot transpile of it.
    Raises EngineError if an engine cannot start, and SetupError if setup fails.
    """
    src_engine, tgt_engine = ENGINES[source], ENGINES[target]
    with src_engine.session() as s, tgt_engine.session() as t:
        if setup.strip():
            try:
                _run(s, setup, source)
            except Exception as e:  # noqa: BLE001
                raise SetupError(f"setup failed on {source}: {sanitize(e)}", source) from None
            try:
                for stmt in sqlglot.transpile(setup, read=source, write=target):
                    _execute(t, stmt, target)
            except Exception as e:  # noqa: BLE001
                raise SetupError(f"setup failed on {target} after transpile: {sanitize(e)}", target) from None
        yield (lambda sql: _run(s, sql, source)), (lambda sql: _run(t, sql, target))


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
        if isinstance(stmt, sqlglot.exp.Create) and isinstance(stmt.this, sqlglot.exp.Schema):
            schema[stmt.this.this.name] = {
                c.name: (c.args["kind"].sql(dialect=dialect) if c.args.get("kind") else "TEXT")
                for c in stmt.this.expressions
                if isinstance(c, sqlglot.exp.ColumnDef)
            }
    return schema
