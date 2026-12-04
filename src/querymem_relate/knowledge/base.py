"""Types and helpers shared by every dialect pair's knowledge.

Nothing in a knowledge module is trusted as written. `querymem seed` runs every test on both
engines and writes the outcome to the graph. A rule is trusted only if its rewrite passes and the
converter without it fails at least one test. A trap is confirmed only if the engines really
disagree. A gate is confirmed only if the plain transpile fails on the target.

Classification (from QueryMem): a deterministic rewrite that is always correct is a rule. A
construct with no target equivalent is a gate. A difference that depends on the data is a trap.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from sqlglot import exp

INT_TYPES = {exp.DataType.Type.INT, exp.DataType.Type.BIGINT, exp.DataType.Type.SMALLINT, exp.DataType.Type.TINYINT}
FRACTIONAL_TYPES = {exp.DataType.Type.DOUBLE, exp.DataType.Type.FLOAT, exp.DataType.Type.DECIMAL}


def is_type(node: exp.Expression, types: set) -> bool:
    return isinstance(node, exp.Expression) and node.type is not None and node.type.this in types


def is_func(node: exp.Expression, *names: str) -> bool:
    """A function sqlglot does not model, by name."""
    return isinstance(node, exp.Anonymous) and node.name.upper() in names


@dataclass
class Test:
    __test__ = False  # not a pytest test class
    sql: str
    setup: str = ""


@dataclass
class Rule:
    id: str
    summary: str
    match: Callable[[exp.Expression], bool]
    rewrite: Callable[[exp.Expression], exp.Expression]
    tests: list[Test]
    warns: list[str] = field(default_factory=list)  # trap ids that still apply after the rewrite
    # Tests the rule must not fire on, because the input is already correct. Seed rejects a rule
    # that fires on any of them or whose untouched conversion fails there.
    ignores: list[Test] = field(default_factory=list)


@dataclass
class Trap:
    id: str
    summary: str
    match: Callable[[exp.Expression], bool]
    tests: list[Test]
    ddl: bool = False  # also matched against --setup DDL, for column types the query reads


@dataclass
class Gate:
    id: str
    summary: str
    suggestion: str
    match: Callable[[exp.Expression], bool]  # matched on the parsed AST, never on raw text
    tests: list[Test]


@dataclass
class Pair:
    source: str
    target: str
    rules: list[Rule]
    traps: list[Trap]
    gates: list[Gate]
    # Both engines have real bool, date, timestamp, and bytes types, so results compare them strictly.
    strict_types: bool = False

    @property
    def name(self) -> str:
        return f"{self.source}->{self.target}"


def _bare_columns(select: exp.Expression) -> list[exp.Column]:
    """Columns a grouped SELECT reads outside any aggregate and outside its GROUP BY, where each one's
    table is grouped by its whole primary key, so the column has one value per group. The source
    engines accept these. DuckDB rejects them."""
    group = select.args.get("group") if isinstance(select, exp.Select) else None
    if not group:
        return []
    keys = [e for e in group.expressions if isinstance(e, exp.Column)]
    by_pk = {k.table for k in keys if k.meta.get("pk") and k.table}
    grouped = {(k.table, k.name) for k in keys}
    aliases = {e.alias for e in select.expressions if isinstance(e, exp.Alias)}
    parts = [*select.expressions, select.args.get("having"), select.args.get("order")]
    out = []
    for part in filter(None, parts):
        for col in part.find_all(exp.Column):
            if col.find_ancestor(exp.Select) is not select:
                continue  # a subquery's column
            agg = col.find_ancestor(exp.AggFunc)
            if agg is not None and agg.find_ancestor(exp.Select) is select:
                continue
            if (col.table, col.name) in grouped or (not col.table and col.name in aliases):
                continue
            if col.table not in by_pk:
                return []  # a column not determined by the groups: leave the query alone
            out.append(col)
    return out


def bare_group_rule(rule_id: str, source: str, tests: list[Test], ignores: list[Test]) -> Rule:
    def rewrite(select: exp.Expression) -> exp.Expression:
        new = select.copy()
        for col in _bare_columns(new):
            wrapped = exp.AnyValue(this=col.copy())
            if isinstance(col.parent, exp.Select):  # a bare select item keeps its output name
                wrapped = exp.alias_(wrapped, col.name)
            col.replace(wrapped)
        return new

    return Rule(
        rule_id,
        f"{source} accepts a column that is not grouped when its table is grouped by its primary key. "
        "DuckDB rejects it. Wrap the column in any_value(), which has one value per group here.",
        lambda n: bool(_bare_columns(n)),
        rewrite,
        tests,
        ignores=ignores,
    )
