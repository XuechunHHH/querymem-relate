"""Column types and primary keys from setup DDL, for type annotation. Pure sqlglot, so the converter
imports no engine (the browser playground runs it in Pyodide)."""

from __future__ import annotations

import sqlglot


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
