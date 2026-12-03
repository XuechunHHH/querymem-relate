"""Source and target engines, all without a separately installed server.

`ENGINES` maps each engine name to its sqlglot dialect and how to connect. sqlite and duckdb run
in-process with fresh in-memory databases per check. postgres comes from pgserver: one PostgreSQL
16 child process per Python process, deleted at exit. On macOS and Linux it listens on a Unix
socket only. On Windows pgserver uses a local 127.0.0.1 port. Set PG_DSN to use another Postgres.

User SQL is untrusted: it may come from an agent that copied it from anywhere. So every engine runs
it with the least privilege that still lets a check work:
- postgres: a NOSUPERUSER role with a statement timeout, in its own schema, dropped after the check.
  A superuser could run shell commands with COPY ... TO PROGRAM.
- duckdb: external access off and the configuration locked, so no file or network reads.
- sqlite: ATTACH denied, so no file writes.
"""

from __future__ import annotations

import importlib.util
import json
import itertools
import os
import re
import signal
import sqlite3
import sys
import tempfile
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Callable, Iterator

import duckdb
import sqlglot
from sqlglot.tokens import TokenType

Executor = Callable[[str], list[tuple]]

PG_LOCALE = "en_US.UTF-8"
PG_ROLE = "qm_runner"
PG_STATEMENT_TIMEOUT = "10s"


class EngineError(Exception):
    """The engine could not start or connect. `fix` tells the user what to do."""

    def __init__(self, message: str, fix: str):
        super().__init__(message)
        self.fix = fix


class SetupError(Exception):
    """The --setup SQL failed on one engine."""


def sanitize(message: str) -> str:
    """First line of an engine error, with local socket and temp paths removed."""
    line = str(message).strip().splitlines()[0] if str(message).strip() else ""
    return re.sub(r"(host=)?/[^\s\"']*querymem-pg-[^\s\"']*", "<local socket>", line)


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


# ---- duckdb -------------------------------------------------------------------------------------


def _duckdb_connect():
    return duckdb.connect(config={"enable_external_access": False, "lock_configuration": True})


# ---- postgres -----------------------------------------------------------------------------------

_pg_server = None
_pg_dsn_cache: str | None = None
_pg_checks = itertools.count()


def _pg_available() -> bool:
    if os.environ.get("PG_DSN"):
        return importlib.util.find_spec("psycopg") is not None
    return importlib.util.find_spec("pgserver") is not None and importlib.util.find_spec("psycopg") is not None


def _pg_install_hint() -> str:
    if sys.version_info >= (3, 13):
        return "pgserver needs Python 3.12 or earlier. Use the pinned 3.12 (`uv python pin 3.12`), or set PG_DSN."
    return "Run `uv sync --extra postgres`, or set PG_DSN."


def _stop_on_signal() -> None:
    """pgserver deletes its server in an atexit hook, and atexit does not run on SIGTERM.
    Turn SIGTERM into a normal exit so the server and its temp directory are removed."""
    if signal.getsignal(signal.SIGTERM) is signal.SIG_DFL:
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))


def _pg_dsn() -> str:
    """DSN of the restricted role in the check database.

    initdb takes its locale from the machine (en_US on a laptop, C on a CI runner), so checks use
    a database created with a fixed locale. User SQL runs as a NOSUPERUSER role.
    """
    global _pg_server, _pg_dsn_cache
    if _pg_dsn_cache is not None:
        return _pg_dsn_cache
    import psycopg
    from psycopg.conninfo import make_conninfo

    if os.environ.get("PG_DSN"):
        dsn = os.environ["PG_DSN"]
        try:
            with psycopg.connect(dsn, autocommit=True) as c:
                superuser = c.execute("SELECT rolsuper FROM pg_roles WHERE rolname = current_user").fetchone()[0]
        except psycopg.Error as e:
            raise EngineError(f"Cannot connect with PG_DSN: {sanitize(e)}", "Check PG_DSN.") from None
        if superuser:
            raise EngineError(
                "PG_DSN connects as a superuser, which lets checked SQL run shell commands.",
                "Point PG_DSN at a disposable database with a non-superuser role.",
            )
        _pg_dsn_cache = dsn
        return dsn

    import pgserver

    _stop_on_signal()
    try:
        _pg_server = pgserver.get_server(tempfile.mkdtemp(prefix="querymem-pg-"), cleanup_mode="delete")
        admin_uri = _pg_server.get_uri()
        with psycopg.connect(admin_uri, autocommit=True) as admin:
            admin.execute(f"CREATE DATABASE querymem TEMPLATE template0 LOCALE '{PG_LOCALE}'")
            admin.execute(f"CREATE ROLE {PG_ROLE} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE")
            admin.execute(f"ALTER ROLE {PG_ROLE} SET statement_timeout = '{PG_STATEMENT_TIMEOUT}'")
            admin.execute(f"GRANT CONNECT, CREATE ON DATABASE querymem TO {PG_ROLE}")
        with psycopg.connect(make_conninfo(admin_uri, dbname="querymem"), autocommit=True) as admin:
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
    try:
        conn = psycopg.connect(dsn, autocommit=True)
    except psycopg.Error as e:
        raise EngineError(f"Cannot connect to Postgres: {sanitize(e)}", "Check PG_DSN, or unset it to use pgserver.") from None
    # A random suffix, so a reused pid on a shared PG_DSN database never collides.
    schema = f"qm_{uuid.uuid4().hex[:12]}_{next(_pg_checks)}"
    try:
        conn.execute(f"CREATE SCHEMA {schema}")
        conn.execute(f"SET search_path TO {schema}")
        yield conn
    finally:
        try:
            conn.execute("RESET search_path")
            conn.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
        finally:
            conn.close()


# ---- registry -----------------------------------------------------------------------------------


@dataclass
class Engine:
    dialect: str
    available: Callable[[], bool]
    session: Callable[[], object]  # a context manager that yields a connection
    version: Callable[[object], str]
    install: str = ""


@contextmanager
def _closing(factory) -> Iterator:
    conn = factory()
    try:
        yield conn
    finally:
        conn.close()


ENGINES: dict[str, Engine] = {
    "sqlite": Engine("sqlite", lambda: True, lambda: _closing(_sqlite_connect), lambda _c: f"sqlite {sqlite3.sqlite_version}"),
    "duckdb": Engine("duckdb", lambda: True, lambda: _closing(_duckdb_connect), lambda _c: f"duckdb {duckdb.__version__}"),
    "postgres": Engine(
        "postgres",
        _pg_available,
        _pg_session,
        lambda c: "postgres {} ({})".format(*c.execute(
            "SELECT current_setting('server_version'), datcollate FROM pg_database WHERE datname = current_database()"
        ).fetchone()),
        install="uv sync --extra postgres",
    ),
}


def available(engine: str) -> bool:
    return engine in ENGINES and ENGINES[engine].available()


def install_hint(engine: str) -> str:
    return _pg_install_hint() if engine == "postgres" else f"Run `{ENGINES[engine].install or 'uv sync'}`."


def _run(conn, sql: str, dialect: str) -> list[tuple]:
    """Run each statement and return the rows of the last one. DuckDB JSON comes back as text,
    so it is parsed here to match psycopg, which returns json and jsonb as Python objects."""
    rows: list[tuple] = []
    for stmt in split(sql, dialect):
        cur = conn.execute(stmt)
        if not cur.description:
            rows = []
            continue
        rows = cur.fetchall()
        if dialect == "duckdb":
            json_cols = [i for i, d in enumerate(cur.description) if str(d[1]) == "JSON"]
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
                raise SetupError(f"setup failed on {source}: {sanitize(e)}") from None
            try:
                for stmt in sqlglot.transpile(setup, read=source, write=target):
                    t.execute(stmt)
            except Exception as e:  # noqa: BLE001
                raise SetupError(f"setup failed on {target} after transpile: {sanitize(e)}") from None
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

