"""Conversion for one dialect pair: sqlglot transpile plus the pair's rules, traps, and gates."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp
from sqlglot.optimizer.annotate_types import annotate_types
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import traverse_scope

from querymem_relate.engines import schema_from_setup
from querymem_relate.knowledge import Pair, Rule

# sqlglot logs a warning when it drops an unsupported construct. The gates report those instead.
logging.getLogger("sqlglot").setLevel(logging.ERROR)

DML = (exp.Insert, exp.Update, exp.Delete, exp.Merge)


@dataclass
class Conversion:
    target_sql: str
    naive_sql: str
    rules: list[str] = field(default_factory=list)
    traps: list[str] = field(default_factory=list)
    gates: list[str] = field(default_factory=list)
    # Result columns of the last statement's top-level ORDER BY. None: no ORDER BY, so rows compare
    # as a multiset. []: the sort columns are unknown, so whole rows compare in sequence.
    order_keys: list[int] | None = None
    # The last statement is INSERT, UPDATE, DELETE, or MERGE without RETURNING. DuckDB returns a row
    # count for it and the other engines return no rows, so there are no results to compare.
    dml: bool = False


def naive(sql: str, pair: Pair) -> str:
    return ";\n".join(sqlglot.transpile(sql, read=pair.source, write=pair.target))


def parse(sql: str, dialect: str) -> list[exp.Expression]:
    """Parsed statements, without the None that sqlglot returns for an empty statement (`;;`)."""
    return [s for s in sqlglot.parse(sql, read=dialect) if s is not None] if sql.strip() else []


def _mark_declared_types(stmt: exp.Expression, schema: dict) -> None:
    """Record the setup-declared type on each column that reads a base table. sqlglot's annotated
    type also covers subquery and CTE columns, which it types by its own rules, not the engine's."""
    try:
        scopes = traverse_scope(stmt)
    except Exception:  # noqa: BLE001 - no scope information just means no declared types
        return
    for scope in scopes:
        for col in scope.columns:
            source = scope.sources.get(col.table)
            if isinstance(source, exp.Table) and source.name in schema:
                declared = schema[source.name].get(col.name)
                if declared:
                    col.meta["declared_type"] = declared


def _typed(stmt: exp.Expression, schema: dict, dialect: str) -> exp.Expression:
    """Annotate types. Column types need qualified columns, which need the schema."""
    if schema:
        try:
            stmt = qualify(stmt, schema=schema, dialect=dialect, quote_identifiers=False, expand_stars=False)
            _mark_declared_types(stmt, schema)
        except Exception:  # noqa: BLE001 - an unknown table just means columns stay untyped
            pass
    return annotate_types(stmt, schema=schema or None)


def order_keys(stmt: exp.Expression, schema: dict | None = None, dialect: str | None = None) -> list[int] | None:
    """Indexes of the result columns a top-level ORDER BY sorts on. [] when they cannot be found,
    which makes the comparison check whole rows in sequence."""
    order = stmt.args.get("order")
    if not order:
        return None
    if isinstance(stmt, exp.Select) and any(isinstance(p, exp.Star) for p in stmt.expressions) and schema:
        try:  # SELECT * ORDER BY s: expand the star from the setup schema to find s
            stmt = qualify(stmt.copy(), schema=schema, dialect=dialect, quote_identifiers=False, expand_stars=True)
            order = stmt.args.get("order")
        except Exception:  # noqa: BLE001
            return []
    if not isinstance(stmt, exp.Select) or any(isinstance(p, exp.Star) for p in stmt.expressions):
        return []
    names = [p.alias_or_name for p in stmt.expressions]
    inner = [p.this if isinstance(p, exp.Alias) else p for p in stmt.expressions]
    sqls = [e.sql() for e in inner]
    # With exactly one table in FROM, an unqualified output column `name` is that table's column.
    from_ = stmt.args.get("from_") or stmt.args.get("from")  # the key is "from_" in sqlglot 30
    only = from_.this.alias_or_name if from_ and isinstance(from_.this, exp.Table) and not stmt.args.get("joins") else None

    def same_column(k: exp.Column, e: exp.Expression) -> bool:
        return isinstance(e, exp.Column) and e.name == k.name and (e.table == k.table or (not e.table and k.table == only))

    keys = []
    for o in order.expressions:
        k = o.this
        if isinstance(k, exp.Literal) and k.is_int and 1 <= int(k.this) <= len(names):
            keys.append(int(k.this) - 1)
        elif isinstance(k, exp.Column) and not k.table and k.name in names:
            keys.append(names.index(k.name))  # an unqualified name can be an output column
        elif isinstance(k, exp.Column) and k.table and any(same_column(k, e) for e in inner):
            # A qualified key (b.name) is an input column. It matches only an output that is the
            # same column, never one that merely shares its name (a.name, or b.k AS name).
            keys.append(next(i for i, e in enumerate(inner) if same_column(k, e)))
        elif k.sql() in sqls:
            keys.append(sqls.index(k.sql()))
        else:
            return []
    return keys


def convert(sql: str, pair: Pair, setup: str = "", rules: list[Rule] | None = None, traps: list | None = None) -> Conversion:
    """Convert `sql`. `rules` restricts which rewrites apply (seed uses this to test one rule).
    `traps` adds learned traps from the graph to the pair's code traps."""
    rules = pair.rules if rules is None else rules
    all_traps = [*pair.traps, *(traps or [])]
    schema = schema_from_setup(setup, pair.source)
    out = Conversion(target_sql="", naive_sql=naive(sql, pair))
    parsed = parse(sql, pair.source)
    out.order_keys = order_keys(parsed[-1], schema, pair.source) if parsed else None
    out.dml = bool(parsed) and isinstance(parsed[-1], DML) and not parsed[-1].args.get("returning")

    # The schema usually comes from --setup, so gates and column-type traps check it too.
    ddl_nodes = [n for s in parse(setup, pair.source) for n in s.walk()]
    for gate in pair.gates:
        if any(gate.match(n) for n in ddl_nodes):
            out.gates.append(gate.id)
    for trap in all_traps:
        if trap.ddl and any(trap.match(n) for n in ddl_nodes):
            out.traps.append(trap.id)

    statements = []
    for stmt in parsed:
        for gate in pair.gates:
            if gate.id not in out.gates and any(gate.match(n) for n in stmt.walk()):
                out.gates.append(gate.id)
        stmt = _typed(stmt, schema, pair.source)
        for rule in rules:
            def apply(node, rule=rule):
                if rule.match(node):
                    if rule.id not in out.rules:
                        out.rules.append(rule.id)
                    return rule.rewrite(node)
                return node

            stmt = stmt.transform(apply)
        for trap in all_traps:
            if trap.id not in out.traps and any(trap.match(n) for n in stmt.walk()):
                out.traps.append(trap.id)
        statements.append(stmt.sql(dialect=pair.target))
    out.target_sql = ";\n".join(statements)
    return out
