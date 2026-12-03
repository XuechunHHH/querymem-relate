"""SQLite -> DuckDB conversion: sqlglot transpile plus the rules, traps, and gates in knowledge.py."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp
from sqlglot.optimizer.annotate_types import annotate_types
from sqlglot.optimizer.qualify import qualify

from querymem_relate.engines import SOURCE, TARGET, schema_from_setup
from querymem_relate.knowledge import GATES, RULES, TRAPS, Rule

# sqlglot logs a warning when it drops an unsupported construct. The gates report those instead.
logging.getLogger("sqlglot").setLevel(logging.ERROR)


@dataclass
class Conversion:
    target_sql: str
    naive_sql: str
    rules: list[str] = field(default_factory=list)
    traps: list[str] = field(default_factory=list)
    gates: list[str] = field(default_factory=list)


def naive(sql: str) -> str:
    return ";\n".join(sqlglot.transpile(sql, read=SOURCE, write=TARGET))


def _typed(stmt: exp.Expression, schema: dict) -> exp.Expression:
    """Annotate types. Column types need qualified columns, which need the schema."""
    if schema:
        try:
            stmt = qualify(stmt, schema=schema, dialect=SOURCE, quote_identifiers=False, expand_stars=False)
        except Exception:  # noqa: BLE001 - an unknown table just means columns stay untyped
            pass
    return annotate_types(stmt, schema=schema or None)


def convert(sql: str, setup: str = "", rules: list[Rule] | None = None) -> Conversion:
    """Convert `sql`. `rules` restricts which rewrites apply (seed uses this to test one rule)."""
    rules = RULES if rules is None else rules
    schema = schema_from_setup(setup)
    upper = sql.upper()
    out = Conversion(target_sql="", naive_sql=naive(sql))
    out.gates = [g.id for g in GATES if g.keyword in upper]

    statements = []
    for stmt in sqlglot.parse(sql, read=SOURCE):
        stmt = _typed(stmt, schema)
        for rule in rules:
            def apply(node, rule=rule):
                if rule.match(node):
                    if rule.id not in out.rules:
                        out.rules.append(rule.id)
                    return rule.rewrite(node)
                return node

            stmt = stmt.transform(apply)
        for trap in TRAPS:
            if trap.id not in out.traps and any(trap.match(n) for n in stmt.walk()):
                out.traps.append(trap.id)
        statements.append(stmt.sql(dialect=TARGET))
    out.target_sql = ";\n".join(statements)
    return out
