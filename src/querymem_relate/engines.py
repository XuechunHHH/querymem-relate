"""Source and target engines, all without a separately installed server.

sqlite and duckdb run in-process with fresh in-memory databases per check. postgres comes from
pgserver: one PostgreSQL 16 child process per Python process, Unix socket only, deleted at exit,
with a fresh schema per check. Set PG_DSN to use any other Postgres instead.
"""

from __future__ import annotations

import importlib.util
import itertools
import os
import sqlite3
import tempfile
from typing import Callable

import duckdb
import sqlglot

Executor = Callable[[str], list[tuple]]

INSTALL = {"postgres": "uv sync --extra postgres"}


def split(sql: str) -> list[str]:
    # ponytail: naive split on ';'. Breaks on a ';' inside a string literal; use sqlglot's tokenizer if that matters.
    return [p.strip() for p in sql.split(";") if p.strip()]


def available(engine: str) -> bool:
    if engine == "postgres":
        return bool(os.environ.get("PG_DSN")) or (
            importlib.util.find_spec("pgserver") is not None and importlib.util.find_spec("psycopg") is not None
        )
    return engine in ("sqlite", "duckdb")


def _run(conn, sql: str) -> list[tuple]:
    """Run each statement and return the rows of the last one."""
    rows: list[tuple] = []
    for stmt in split(sql):
        cur = conn.execute(stmt)
        rows = cur.fetchall() if cur.description else []
    return rows


_pg_server = None
_pg_dsn_cache: str | None = None
_pg_schemas = itertools.count()
PG_LOCALE = "en_US.UTF-8"


def _pg_dsn() -> str:
    """DSN of the database checks run in.

    initdb takes its locale from the machine, so pgserver's default database sorts text
    differently on a laptop and on a CI runner. Checks use a database created with a fixed
    locale instead, so collation knowledge seeds the same everywhere that locale exists.
    """
    global _pg_server, _pg_dsn_cache
    if os.environ.get("PG_DSN"):
        return os.environ["PG_DSN"]
    if _pg_dsn_cache is None:
        import pgserver
        import psycopg
        from psycopg.conninfo import make_conninfo

        _pg_server = pgserver.get_server(tempfile.mkdtemp(prefix="querymem-pg-"), cleanup_mode="delete")
        uri = _pg_server.get_uri()
        with psycopg.connect(uri, autocommit=True) as admin:
            admin.execute(f"CREATE DATABASE querymem TEMPLATE template0 LOCALE '{PG_LOCALE}'")
        _pg_dsn_cache = make_conninfo(uri, dbname="querymem")
    return _pg_dsn_cache


def _connect(engine: str):
    if engine == "sqlite":
        return sqlite3.connect(":memory:")
    if engine == "duckdb":
        return duckdb.connect()
    if engine == "postgres":
        import psycopg

        conn = psycopg.connect(_pg_dsn(), autocommit=True)
        schema = f"qm_{os.getpid()}_{next(_pg_schemas)}"
        conn.execute(f"CREATE SCHEMA {schema}")
        conn.execute(f"SET search_path TO {schema}")
        return conn
    raise ValueError(f"unknown engine {engine}")


def executors(source: str, target: str, setup: str = "") -> tuple[Executor, Executor]:
    """Return (source_exec, target_exec), each with `setup` already run.

    `setup` is in the source dialect. The target gets the sqlglot transpile of it, so both sides
    hold the same tables and rows.
    """
    s, t = _connect(source), _connect(target)
    if setup.strip():
        _run(s, setup)
        for stmt in sqlglot.transpile(setup, read=source, write=target):
            t.execute(stmt)
    return (lambda sql: _run(s, sql)), (lambda sql: _run(t, sql))


def engine_versions(source: str, target: str) -> str:
    versions = {
        "sqlite": lambda: f"sqlite {sqlite3.sqlite_version}",
        "duckdb": lambda: f"duckdb {duckdb.__version__}",
        "postgres": lambda: "postgres {} ({})".format(*_run(
            _connect("postgres"),
            "SELECT current_setting('server_version'), datcollate FROM pg_database WHERE datname = current_database()",
        )[0]),
    }
    return " / ".join([versions[source](), versions[target](), f"sqlglot {sqlglot.__version__}"])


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
