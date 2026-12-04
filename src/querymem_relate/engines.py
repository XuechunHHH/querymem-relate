"""Source and target engines, all without a separately installed server.

`ENGINES` maps each engine name to its sqlglot dialect and how to connect. sqlite and duckdb run
in-process with fresh in-memory databases per check. postgres comes from pgserver: one PostgreSQL
16 child process per Python process, deleted at exit. It listens on a Unix socket only. Windows is
refused, because pgserver uses a 127.0.0.1 port with trust auth there.

User SQL is untrusted: it may come from an agent that copied it from anywhere. So every engine runs
it with the least privilege that still lets a check work, and every statement has a client-side
deadline that the SQL cannot turn off:
- postgres: a fresh NOSUPERUSER role per check, without CREATE on the database, in a schema the
  admin creates for it. Both are dropped afterwards. A superuser could run shell commands with
  COPY ... TO PROGRAM.
- duckdb: external access off, memory and threads capped, its directories private, and the
  configuration locked.
- sqlite: ATTACH denied, so no file writes, and strings and blobs capped in size.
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
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterator

import duckdb
import sqlglot
from sqlglot.tokens import TokenType

from querymem_relate.differential import JsonText, ResourceLimit, RowLimit, StatementTimeout  # noqa: F401 - re-exported

Executor = Callable[[str], list[tuple]]

# Limits for untrusted SQL. One check (setup plus query, on both engines) shares CHECK_TIMEOUT_S.
STATEMENT_TIMEOUT_S = 10.0
CHECK_TIMEOUT_S = 30.0
MAX_STATEMENTS = 1000
MAX_RESULT_ROWS = 100_000
MAX_RESULT_BYTES = 64 * 1024 * 1024

PG_LOCALE = "en_US.UTF-8"
DUCKDB_SETTINGS = {
    "enable_external_access": False,
    "memory_limit": "2GB",
    "threads": 4,
    "max_temp_directory_size": "1GB",
}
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
    conn.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MAX_RESULT_BYTES)  # one string or blob, at creation
    conn.set_authorizer(lambda action, *_: sqlite3.SQLITE_DENY if action == sqlite3.SQLITE_ATTACH else sqlite3.SQLITE_OK)
    return conn


# ---- postgres -----------------------------------------------------------------------------------

_pg_server = None
_pg_admin_dsn: str | None = None  # pgserver's superuser on the check database
_pg_checks = itertools.count()


def _pg_available() -> bool:
    return importlib.util.find_spec("pgserver") is not None and importlib.util.find_spec("psycopg") is not None


def _pg_install_hint() -> str:
    if sys.platform == "linux" and os.uname().machine == "aarch64":
        return "pgserver has no Linux aarch64 build. Run the Postgres pair on macOS or Linux x86_64."
    if sys.version_info >= (3, 13):
        return "pgserver needs Python 3.12 or earlier. Use the pinned 3.12 (`uv python pin 3.12`)."
    return "Run `uv sync --extra postgres`."


_interrupted = threading.Event()
_interrupt_running: Callable[[], None] | None = None  # stops the DuckDB statement that is running


def _on_sigint(_signum, _frame) -> None:
    """Ctrl-C. DuckDB runs this handler in the middle of a query and then drops the
    KeyboardInterrupt, and SQLite turns it into an "interrupted" error, so a check would report an
    engine error. Record it and stop the statement, so `_execute` raises KeyboardInterrupt."""
    _interrupted.set()
    if _interrupt_running is not None:
        _interrupt_running()
    raise KeyboardInterrupt


def install_signal_handlers() -> None:
    """atexit cleanup (pgserver's server, DuckDB directories) does not run when SIGTERM or SIGHUP
    kills the process. Turn both into a normal exit so it does. Ctrl-C also stops the running
    statement."""
    if threading.current_thread() is not threading.main_thread():
        return
    for sig, code in ((getattr(signal, "SIGTERM", None), 143), (getattr(signal, "SIGHUP", None), 129)):
        if sig is not None and signal.getsignal(sig) is signal.SIG_DFL:
            signal.signal(sig, lambda *_, code=code: sys.exit(code))
    if signal.getsignal(signal.SIGINT) is signal.default_int_handler:
        signal.signal(signal.SIGINT, _on_sigint)


def _pg_admin() -> str:
    """Start pgserver once per process and return the superuser DSN for the check database.

    initdb takes its locale from the machine (en_US on a laptop, C on a CI runner), so checks use a
    database created with a fixed locale. Checked SQL never runs as this user.
    """
    global _pg_server, _pg_admin_dsn
    if _pg_admin_dsn is not None:
        return _pg_admin_dsn
    if sys.platform == "win32":
        raise EngineError(
            "pgserver on Windows listens on 127.0.0.1 with trust auth, so any local process could connect as its superuser.",
            "Run the Postgres pair on macOS or Linux, for example in WSL.",
        )
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        raise EngineError(
            "pgserver changes the host when run as root (it adds a system user and opens directory permissions).",
            "Run as a normal user.",
        )
    import pgserver
    import psycopg
    from psycopg.conninfo import make_conninfo

    install_signal_handlers()
    try:
        _pg_server = pgserver.get_server(tempfile.mkdtemp(prefix="querymem-pg-"), cleanup_mode="delete")
        admin_uri = _pg_server.get_uri()
        with psycopg.connect(admin_uri, autocommit=True) as admin:
            admin.execute(f"CREATE DATABASE querymem TEMPLATE template0 LOCALE '{PG_LOCALE}'")
        dsn = make_conninfo(admin_uri, dbname="querymem")
        with psycopg.connect(dsn, autocommit=True) as admin:
            admin.execute("REVOKE ALL ON SCHEMA public FROM PUBLIC")
    except psycopg.errors.WrongObjectType as e:
        raise EngineError(
            f"Postgres could not create a database with locale {PG_LOCALE}: {sanitize(e)}",
            f"Install the {PG_LOCALE} locale (for example `locale-gen {PG_LOCALE}`).",
        ) from None
    except Exception as e:  # noqa: BLE001 - any start failure becomes an engine error
        raise EngineError(
            f"Postgres did not start: {sanitize(e)}",
            "Check that the temp directory is writable, then reinstall the extra with `uv sync --reinstall --extra postgres`.",
        ) from None
    _pg_admin_dsn = dsn
    return dsn


@contextmanager
def _pg_session() -> Iterator:
    """A fresh role and schema per check. A role setting (ALTER ROLE ... SET), a password, or a
    large object that checked SQL creates is dropped with the role, and no other check, even one
    running at the same time, can read this schema."""
    admin_dsn = _pg_admin()
    import psycopg
    from psycopg.conninfo import make_conninfo

    name = f"qm_{uuid.uuid4().hex[:12]}_{next(_pg_checks)}"
    conn = None
    try:
        with psycopg.connect(admin_dsn, autocommit=True) as admin:
            admin.execute(f"CREATE ROLE {name} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE")
            admin.execute(f"CREATE SCHEMA {name} AUTHORIZATION {name}")
        conn = psycopg.connect(make_conninfo(admin_dsn, user=name), autocommit=True)
        _load_json_as_text(conn)
        _load_intervals_like_duckdb(conn)
        conn.execute(f"SET search_path TO {name}")
    except psycopg.Error as e:
        _pg_cleanup(conn, name)
        raise EngineError(f"Cannot open a Postgres check session: {sanitize(e)}", "Run the command again.") from None
    try:
        yield conn
    finally:
        _pg_cleanup(conn, name)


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


def _pg_cleanup(conn, name: str) -> None:
    """Drop the check's schema and role. Checked SQL may leave a transaction open or aborted, so
    roll it back first."""
    import psycopg

    if conn is not None:
        try:
            # autocommit connection: an explicit BEGIN in checked SQL is only visible to the server,
            # so issue ROLLBACK directly. Outside a transaction it is a harmless warning.
            conn.execute("ROLLBACK")
        except psycopg.Error:
            pass
        conn.close()
    try:
        with psycopg.connect(_pg_admin_dsn, autocommit=True) as admin:
            admin.execute(f"DROP SCHEMA IF EXISTS {name} CASCADE")
            admin.execute(f"DROP OWNED BY {name}")  # large objects, and anything else it owns
            admin.execute(f"DROP ROLE {name}")
    except psycopg.Error:
        pass  # ponytail: a schema or role that cannot be dropped stays until the server exits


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


_duckdb_dirs: set[str] = set()


@atexit.register
def _remove_duckdb_dirs() -> None:
    for path in list(_duckdb_dirs):
        shutil.rmtree(path, ignore_errors=True)


@contextmanager
def _duckdb_session() -> Iterator:
    """DuckDB writes spill files to `temp_directory` (default `.tmp` in the caller's directory),
    persistent secrets to `secret_directory`, and extensions to `extension_directory` (both under
    ~/.duckdb by default). Point all three into one private directory per connection, with spill
    size capped, removed on close and at exit."""
    path = tempfile.mkdtemp(prefix="querymem-duckdb-")
    _duckdb_dirs.add(path)
    config = {
        **DUCKDB_SETTINGS,
        "temp_directory": path,
        "secret_directory": os.path.join(path, "secrets"),
        "extension_directory": os.path.join(path, "extensions"),
        "lock_configuration": True,
    }
    conn = duckdb.connect(config=config)
    try:
        yield conn
    finally:
        conn.close()
        shutil.rmtree(path, ignore_errors=True)
        _duckdb_dirs.discard(path)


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


def _cell_size(c: object) -> int:
    if isinstance(c, (str, bytes)):
        return len(c)
    if isinstance(c, (list, tuple)):
        return 16 + sum(_cell_size(x) for x in c)
    if isinstance(c, dict):
        return 16 + sum(_cell_size(k) + _cell_size(v) for k, v in c.items())
    return 16


def _rows(conn, stmt: str, dialect: str) -> Iterator[tuple]:
    """The statement's rows, one at a time, so the caps fire before a large result is held. JSON
    values come back as JsonText on both DuckDB and Postgres, so they compare as JSON and stay
    distinct from NULL and text."""
    if dialect == "postgres":
        import psycopg

        cur = conn.cursor()
        try:
            # Single-row mode. A plain execute() reads the whole result into memory first.
            yield from cur.stream(stmt)
        except psycopg.ProgrammingError as e:
            if "didn't produce a result" not in str(e):  # raised for a statement without rows
                raise
        return
    cur = conn.execute(stmt)
    if not cur.description:
        return
    json_cols = {i for i, d in enumerate(cur.description) if str(d[1]) == "JSON"} if dialect == "duckdb" else set()
    while (row := cur.fetchone()) is not None:
        if json_cols:
            row = tuple(JsonText(v) if i in json_cols and isinstance(v, str) else v for i, v in enumerate(row))
        yield row


def _fetch_capped(rows: Iterator[tuple], last: bool) -> list[tuple]:
    """Stop at the row and byte caps, checked after every row. Going over the row cap on the last
    statement raises RowLimit, which a comparison can still use: the row counts differ."""
    out: list[tuple] = []
    size = 0
    for row in rows:
        out.append(row)
        size += sum(_cell_size(c) for c in row)
        if len(out) > MAX_RESULT_ROWS:
            raise (RowLimit if last else ResourceLimit)(f"result larger than {MAX_RESULT_ROWS} rows")
        if size > MAX_RESULT_BYTES:
            raise ResourceLimit(f"result larger than {MAX_RESULT_BYTES // 2**20} MB")
    return out


def _execute(conn, stmt: str, dialect: str, budget: Budget, last: bool = False) -> list[tuple]:
    """Run one statement with a deadline the SQL cannot change. sqlite checks it from a progress
    handler. duckdb and postgres are cancelled from a timer thread."""
    global _interrupt_running
    limit = budget.next_timeout()
    timed_out = threading.Event()
    if dialect == "sqlite":
        deadline = time.monotonic() + limit

        def over() -> int:
            if _interrupted.is_set():
                return 1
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
        if dialect == "duckdb":
            _interrupt_running = conn.interrupt
    try:
        with closing(_rows(conn, stmt, dialect)) as rows:
            return _fetch_capped(rows, last)
    except ResourceLimit:
        raise
    except Exception:
        if _interrupted.is_set():
            raise KeyboardInterrupt from None
        if timed_out.is_set():
            raise StatementTimeout(f"statement timed out after {limit:g} s") from None
        raise
    finally:
        _interrupt_running = None
        if timer:
            timer.cancel()
        if dialect == "sqlite":
            conn.set_progress_handler(None, 0)


def _run(conn, sql: str, dialect: str, budget: Budget) -> list[tuple]:
    """Run each statement and return the rows of the last one."""
    statements = split(sql, dialect)
    rows: list[tuple] = []
    for i, stmt in enumerate(statements):
        rows = _execute(conn, stmt, dialect, budget, last=i == len(statements) - 1)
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
    _interrupted.clear()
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


def primary_keys_from_setup(setup: str, dialect: str) -> dict[str, tuple[str, ...]]:
    """Primary key columns per table, from CREATE TABLE and ALTER TABLE ... ADD PRIMARY KEY."""
    keys: dict[str, tuple[str, ...]] = {}
    for stmt in sqlglot.parse(setup, read=dialect) if setup.strip() else []:
        if not isinstance(stmt, (sqlglot.exp.Create, sqlglot.exp.Alter)):
            continue
        table = stmt.find(sqlglot.exp.Table)
        if table is None:
            continue
        for pk in stmt.find_all(sqlglot.exp.PrimaryKey):
            keys[table.name] = tuple(c.name for c in pk.expressions)
        for c in stmt.find_all(sqlglot.exp.ColumnDef):
            if c.find(sqlglot.exp.PrimaryKeyColumnConstraint):
                keys[table.name] = (c.name,)
    return keys
