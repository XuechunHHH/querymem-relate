"""Embedded source and target engines. Each check gets fresh in-memory databases."""

from __future__ import annotations

import sqlite3

import duckdb
import sqlglot

SOURCE = "sqlite"
TARGET = "duckdb"


def split(sql: str) -> list[str]:
    # ponytail: naive split on ';'. Breaks on a ';' inside a string literal; use sqlglot's tokenizer if that matters.
    return [p.strip() for p in sql.split(";") if p.strip()]


def engine_versions() -> str:
    return f"sqlite {sqlite3.sqlite_version} / duckdb {duckdb.__version__} / sqlglot {sqlglot.__version__}"


def executors(setup: str = ""):
    """Return (sqlite_exec, duckdb_exec), each with `setup` already run.

    `setup` is SQLite SQL. DuckDB gets the sqlglot transpile of it, so both sides hold the
    same tables and rows.
    """
    s = sqlite3.connect(":memory:")
    d = duckdb.connect()
    if setup.strip():
        s.executescript(setup)
        for stmt in sqlglot.transpile(setup, read=SOURCE, write=TARGET):
            d.execute(stmt)

    def run(conn, sql: str) -> list[tuple]:
        """Run each statement and return the rows of the last one."""
        rows: list[tuple] = []
        for stmt in split(sql):
            rows = conn.execute(stmt).fetchall()
        return rows

    return (lambda sql: run(s, sql)), (lambda sql: run(d, sql))



def schema_from_setup(setup: str) -> dict:
    """Column types from CREATE TABLE statements, for sqlglot type annotation."""
    schema: dict[str, dict[str, str]] = {}
    for stmt in sqlglot.parse(setup, read=SOURCE) if setup.strip() else []:
        if isinstance(stmt, sqlglot.exp.Create) and isinstance(stmt.this, sqlglot.exp.Schema):
            table = stmt.this.this.name
            cols = {
                c.name: (c.args["kind"].sql(dialect=SOURCE) if c.args.get("kind") else "TEXT")
                for c in stmt.this.expressions
                if isinstance(c, sqlglot.exp.ColumnDef)
            }
            schema[table] = cols
    return schema
