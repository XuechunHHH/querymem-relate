"""Conversion for one dialect pair: sqlglot transpile plus the pair's rules, traps, and gates."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp
from sqlglot.optimizer.annotate_types import annotate_types
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import traverse_scope

from querymem_relate.schema import primary_keys_from_setup, schema_from_setup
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
    from_setup: list[str] = field(default_factory=list)  # trap and gate ids the setup DDL matched


def naive(sql: str, pair: Pair) -> str:
    return ";\n".join(sqlglot.transpile(sql, read=pair.source, write=pair.target))


def parse(sql: str, dialect: str) -> list[exp.Expression]:
    """Parsed statements, without the None that sqlglot returns for an empty statement (`;;`)."""
    return [s for s in sqlglot.parse(sql, read=dialect) if s is not None] if sql.strip() else []


def _mark_declared_types(stmt: exp.Expression, schema: dict, keys: dict | None = None, field: str = "declared_type") -> None:
    """Record the setup-declared type (in `meta[field]`) on each column that reads a base table, and mark a column
    that is its table's whole primary key (`pk`). sqlglot's annotated type also covers subquery and
    CTE columns, which it types by its own rules, not the engine's."""
    try:
        scopes = traverse_scope(stmt)
    except Exception:  # noqa: BLE001 - no scope information just means no declared types
        return
    # qualify() lowercases identifiers; SQLite and unquoted Postgres names are case-insensitive.
    types = {table.lower(): {c.lower(): ty for c, ty in cols.items()} for table, cols in schema.items()}
    keys = {table.lower(): tuple(c.lower() for c in cols) for table, cols in (keys or {}).items()}
    for scope in scopes:
        for col in scope.columns:
            source = scope.sources.get(col.table)
            if isinstance(source, exp.Table) and source.name.lower() in types:
                declared = types[source.name.lower()].get(col.name.lower())
                if declared:
                    col.meta[field] = declared
                if keys.get(source.name.lower()) == (col.name.lower(),):
                    col.meta["pk"] = True


def _mark_strings(stmt: exp.Expression, schema: dict) -> None:
    """Mark a double-quoted name that names no column (`meta["string"]`). SQLite reads it as a
    string literal. A name is a column if any table in the schema has it, or the query defines it
    (an alias or a CTE column), so this only marks names that cannot be columns."""
    ctes = {c.alias.lower() for c in stmt.find_all(exp.CTE)}
    if any(t.name.lower() not in ctes and t.name.lower() not in {k.lower() for k in schema} for t in stmt.find_all(exp.Table)):
        return  # a table we have no columns for could have this name as a column
    known = {c.lower() for cols in schema.values() for c in cols}
    known |= {a.alias.lower() for a in stmt.find_all(exp.Alias)}
    known |= {c.name.lower() for t in stmt.find_all(exp.TableAlias) for c in t.columns}
    for col in stmt.find_all(exp.Column):
        ident = col.this
        if col.table or not isinstance(ident, exp.Identifier) or not ident.quoted or ident.name.lower() in known:
            continue
        select = col.find_ancestor(exp.Select)
        if schema or (select is not None and not select.args.get("from")):
            col.meta["string"] = True


def _typed(stmt: exp.Expression, schema: dict, dialect: str, keys: dict | None = None, target_schema: dict | None = None) -> exp.Expression:
    """Annotate types in the source dialect. Column types need qualified columns, which need the schema."""
    for col in stmt.find_all(exp.Column):  # qualify() lowercases names, but a string keeps its case
        col.meta["raw"] = col.name
    if schema:
        try:
            # Unknown columns stay unqualified instead of failing, so _mark_strings can see them.
            stmt = qualify(stmt, schema=schema, dialect=dialect, quote_identifiers=False, expand_stars=False,
                           validate_qualify_columns=False)
            _mark_declared_types(stmt, schema, keys)
            if target_schema:  # a workload that ships its own target schema: the type the target column has
                _mark_declared_types(stmt, target_schema, field="target_type")
        except Exception:  # noqa: BLE001 - an unknown table just means columns stay untyped
            pass
    _mark_strings(stmt, schema)
    return annotate_types(stmt, schema=schema or None, dialect=dialect)


def _apply_rules(stmt: exp.Expression, rules: list[Rule], dialect: str, used: list[str]) -> exp.Expression:
    """Apply rules bottom-up, so a rule sees its operands already rewritten and typed (for example
    CAST(julianday(a) - julianday(b) AS INTEGER) sees the julianday rewrite's DOUBLE). A rewritten
    node is not visited again, so a template whose output matches its own pattern cannot loop."""
    for node in reversed(list(stmt.walk())):
        if node.type is None:  # an ancestor of a rewrite: type it again from its new operands
            annotate_types(node, dialect=dialect, overwrite_types=False)
        new = node
        for rule in rules:
            if rule.match(new):
                if rule.id not in used:
                    used.append(rule.id)
                new = annotate_types(rule.rewrite(new), dialect=dialect, overwrite_types=False)
        if new is not node:
            a = node.parent
            while a is not None:
                a.type = None
                a = a.parent
            if node is stmt:
                stmt = new
            else:
                node.replace(new)
    return stmt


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


def tie_probe(sql: str, dialect: str) -> tuple[str, int, list[int], bool] | None:
    """For a query with a top-level ORDER BY: the same query without LIMIT and with its sort keys
    as extra output columns, its output width, the indexes of the sort keys, and whether it is DISTINCT. differential.only_ties
    uses it to tell rows that tie on the sort keys from rows that really differ. With DISTINCT the
    probe keeps DISTINCT, so it has one row per output row and sort key; the caller must check that
    each output row has one sort key (workload._ties). None when the query has no ORDER BY, or has OFFSET."""
    parsed = parse(sql, dialect)
    stmt = parsed[-1].copy() if parsed else None
    if not isinstance(stmt, exp.Select) or not stmt.args.get("order") or stmt.args.get("offset"):
        return None
    if len(parsed) > 1 or any(isinstance(p, exp.Star) for p in stmt.expressions):
        return None
    names = [p.alias_or_name for p in stmt.expressions]
    width, keys = len(names), []
    for o in stmt.args["order"].expressions:
        k = o.this
        if isinstance(k, exp.Literal) and k.is_int and 1 <= int(k.this) <= width:
            keys.append(int(k.this) - 1)
        elif isinstance(k, exp.Column) and not k.table and k.name in names:
            keys.append(names.index(k.name))
        else:
            keys.append(len(stmt.expressions))
            stmt.append("expressions", exp.alias_(k.copy(), f"_qm_key{len(keys)}"))
    stmt.set("limit", None)
    return stmt.sql(dialect=dialect), width, keys, bool(stmt.args.get("distinct"))


def convert(sql: str, pair: Pair, setup: str = "", rules: list[Rule] | None = None, traps: list | None = None,
            target_setup: str | None = None) -> Conversion:
    """Convert `sql`. `rules` restricts which rewrites apply (seed uses this to test one rule).
    `traps` adds learned traps from the graph to the pair's code traps. `target_setup` is the
    target's own DDL, when the workload ships one, so matchers can read the target column types."""
    rules = pair.rules if rules is None else rules
    all_traps = [*pair.traps, *(traps or [])]
    schema = schema_from_setup(setup, pair.source)
    keys = primary_keys_from_setup(setup, pair.source)
    target_schema = schema_from_setup(target_setup, pair.target) if target_setup else None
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
    out.from_setup = [*out.gates, *out.traps]

    statements = []
    for stmt in parsed:
        # Gates see the typed statement, so a matcher can read declared types and keys.
        stmt = _typed(stmt, schema, pair.source, keys, target_schema)
        for gate in pair.gates:
            if gate.id not in out.gates and any(gate.match(n) for n in stmt.walk()):
                out.gates.append(gate.id)
        stmt = _apply_rules(stmt, rules, pair.source, out.rules)
        for trap in all_traps:
            if trap.id not in out.traps and any(trap.match(n) for n in stmt.walk()):
                out.traps.append(trap.id)
        statements.append(stmt.sql(dialect=pair.target))
    out.target_sql = ";\n".join(statements)
    return out
