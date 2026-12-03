"""Conversion for one dialect pair: sqlglot transpile plus the pair's rules, traps, and gates."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp
from sqlglot.optimizer.annotate_types import annotate_types
from sqlglot.optimizer.qualify import qualify

from querymem_relate.engines import schema_from_setup
from querymem_relate.knowledge import Pair, Rule

# sqlglot logs a warning when it drops an unsupported construct. The gates report those instead.
logging.getLogger("sqlglot").setLevel(logging.ERROR)


@dataclass
class Conversion:
    target_sql: str
    naive_sql: str
    rules: list[str] = field(default_factory=list)
    traps: list[str] = field(default_factory=list)
    gates: list[str] = field(default_factory=list)
    ordered: bool = False  # the last statement has a top-level ORDER BY, so row order is part of the result


def naive(sql: str, pair: Pair) -> str:
    return ";\n".join(sqlglot.transpile(sql, read=pair.source, write=pair.target))


def _typed(stmt: exp.Expression, schema: dict, dialect: str) -> exp.Expression:
    """Annotate types. Column types need qualified columns, which need the schema."""
    if schema:
        try:
            stmt = qualify(stmt, schema=schema, dialect=dialect, quote_identifiers=False, expand_stars=False)
        except Exception:  # noqa: BLE001 - an unknown table just means columns stay untyped
            pass
    return annotate_types(stmt, schema=schema or None)


def convert(sql: str, pair: Pair, setup: str = "", rules: list[Rule] | None = None) -> Conversion:
    """Convert `sql`. `rules` restricts which rewrites apply (seed uses this to test one rule)."""
    rules = pair.rules if rules is None else rules
    schema = schema_from_setup(setup, pair.source)
    upper = sql.upper()
    out = Conversion(target_sql="", naive_sql=naive(sql, pair))
    out.gates = [g.id for g in pair.gates if re.search(rf"\b{re.escape(g.keyword)}\b", upper)]

    statements = []
    for stmt in sqlglot.parse(sql, read=pair.source):
        stmt = _typed(stmt, schema, pair.source)
        for rule in rules:
            def apply(node, rule=rule):
                if rule.match(node):
                    if rule.id not in out.rules:
                        out.rules.append(rule.id)
                    return rule.rewrite(node)
                return node

            stmt = stmt.transform(apply)
        for trap in pair.traps:
            if trap.id not in out.traps and any(trap.match(n) for n in stmt.walk()):
                out.traps.append(trap.id)
        statements.append(stmt.sql(dialect=pair.target))
    out.target_sql = ";\n".join(statements)
    out.ordered = bool(stmt.args.get("order")) if statements else False
    return out
