"""Day-0 SQLite -> DuckDB knowledge: rewrite rules, semantic traps, and gates.

Nothing here is trusted as written. `querymem seed` runs every test on both engines and writes
the outcome to the graph. A rule is seeded only if its rewrite passes and the plain sqlglot
transpile does not (so the rule is both correct and necessary). A trap is seeded only if the
engines really disagree. A gate is seeded only if the plain transpile fails on DuckDB.

Classification (from QueryMem): a deterministic rewrite that is always correct is a rule. A
construct with no DuckDB equivalent is a gate. A difference that depends on the data is a trap.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from sqlglot import exp

INT_TYPES = {exp.DataType.Type.INT, exp.DataType.Type.BIGINT, exp.DataType.Type.SMALLINT, exp.DataType.Type.TINYINT}
FRACTIONAL_TYPES = {exp.DataType.Type.DOUBLE, exp.DataType.Type.FLOAT, exp.DataType.Type.DECIMAL}


def _is(node: exp.Expression, types: set) -> bool:
    return node.type is not None and node.type.this in types


def _func(node: exp.Expression, name: str) -> bool:
    return isinstance(node, exp.Anonymous) and node.name.upper() == name


@dataclass
class Test:
    sql: str
    setup: str = ""
    ordered: bool = False


@dataclass
class Rule:
    id: str
    summary: str
    match: Callable[[exp.Expression], bool]
    rewrite: Callable[[exp.Expression], exp.Expression]
    tests: list[Test]
    warns: list[str] = field(default_factory=list)  # trap ids that still apply after the rewrite


@dataclass
class Trap:
    id: str
    summary: str
    match: Callable[[exp.Expression], bool]
    tests: list[Test]


@dataclass
class Gate:
    id: str
    summary: str
    suggestion: str
    keyword: str  # upper-case token in the source SQL
    tests: list[Test]


RULES = [
    Rule(
        "R-INT-DIV",
        "SQLite truncates integer / integer. DuckDB `/` returns a fraction, and CAST rounds it. Use `//`.",
        lambda n: isinstance(n, exp.Div) and _is(n.left, INT_TYPES) and _is(n.right, INT_TYPES),
        lambda n: exp.IntDiv(this=n.left.copy(), expression=exp.Nullif(this=n.right.copy(), expression=exp.Literal.number(0))),
        [
            Test("SELECT 7/2, -7/2, 7/-2, 7/0"),
            Test("SELECT a/b FROM t", "CREATE TABLE t(a INTEGER, b INTEGER); INSERT INTO t VALUES (7,2),(-9,4),(1,0);"),
        ],
    ),
    Rule(
        "R-CAST-TRUNC",
        "SQLite CAST(real AS INTEGER) truncates. DuckDB rounds. Truncate first.",
        lambda n: isinstance(n, exp.Cast) and n.to.this in INT_TYPES and _is(n.this, FRACTIONAL_TYPES),
        lambda n: exp.Cast(this=exp.Anonymous(this="trunc", expressions=[n.this.copy()]), to=n.to.copy()),
        [
            Test("SELECT CAST(3.9 AS INTEGER), CAST(-3.9 AS INTEGER), CAST(2.5 AS INTEGER)"),
            Test("SELECT CAST(f AS INTEGER) FROM t", "CREATE TABLE t(f REAL); INSERT INTO t VALUES (3.9),(-0.5),(7.5);"),
        ],
    ),
    Rule(
        "R-LIKE-ILIKE",
        "SQLite LIKE ignores ASCII case. DuckDB LIKE is case-sensitive. Use ILIKE.",
        lambda n: isinstance(n, exp.Like),
        lambda n: exp.ILike(this=n.this.copy(), expression=n.expression.copy()),
        [
            Test("SELECT 'Abc' LIKE 'abc', 'a_c' LIKE 'A%'"),
            Test("SELECT name FROM t WHERE name LIKE 'al%'", "CREATE TABLE t(name TEXT); INSERT INTO t VALUES ('Alice'),('alan'),('Bob');"),
        ],
        warns=["T-ILIKE-UNICODE"],
    ),
    Rule(
        "R-JULIANDAY",
        "DuckDB has no julianday(). Compute it from the epoch.",
        lambda n: _func(n, "JULIANDAY") and len(n.expressions) == 1,
        # Parenthesized: julianday(a) - julianday(b) must not become `... - x + 2440587.5`.
        lambda n: exp.Paren(this=exp.Add(
            this=exp.Div(
                this=exp.Anonymous(this="epoch", expressions=[exp.Cast(this=n.expressions[0].copy(), to=exp.DataType.build("TIMESTAMP"))]),
                expression=exp.Literal.number("86400.0"),
            ),
            expression=exp.Literal.number("2440587.5"),
        )),
        [Test("SELECT julianday('2024-01-01'), julianday('2024-01-02 12:00:00') - julianday('2024-01-01')")],
    ),
    Rule(
        "R-TOTAL",
        "DuckDB has no total(). total() is a float SUM that returns 0.0 for no rows.",
        lambda n: _func(n, "TOTAL") and len(n.expressions) == 1,
        lambda n: exp.Cast(
            this=exp.Coalesce(this=exp.Sum(this=n.expressions[0].copy()), expressions=[exp.Literal.number(0)]),
            to=exp.DataType.build("DOUBLE"),
        ),
        [
            Test("SELECT total(x) FROM t", "CREATE TABLE t(x INTEGER); INSERT INTO t VALUES (2),(3);"),
            Test("SELECT total(x) FROM t", "CREATE TABLE t(x INTEGER);"),
        ],
    ),
]

TRAPS = [
    Trap(
        "T-ILIKE-UNICODE",
        "SQLite LIKE ignores case for ASCII only. DuckDB ILIKE also folds non-ASCII letters, so 'É' ILIKE 'é' differs.",
        lambda n: isinstance(n, exp.ILike),
        [Test("SELECT 'É' LIKE 'é'")],
    ),
    Trap(
        "T-UPPER-UNICODE",
        "SQLite upper()/lower() change ASCII letters only. DuckDB changes all letters, so upper('ß') differs.",
        lambda n: isinstance(n, (exp.Upper, exp.Lower)),
        [Test("SELECT upper('straße'), lower('ÄÖÜ')")],
    ),
    Trap(
        "T-TYPEOF-NAMES",
        "typeof() exists in both engines but returns different type names ('integer' vs 'INTEGER', 'real' vs 'DOUBLE').",
        lambda n: isinstance(n, exp.Typeof) or _func(n, "TYPEOF"),
        [Test("SELECT typeof(1), typeof(1.5), typeof('a')")],
    ),
]

GATES = [
    Gate(
        "G-AUTOINCREMENT",
        "sqlglot drops AUTOINCREMENT, so DuckDB rejects inserts that omit the id.",
        "Create a SEQUENCE and use `id INTEGER PRIMARY KEY DEFAULT nextval('seq')`.",
        "AUTOINCREMENT",
        [Test("CREATE TABLE a(id INTEGER PRIMARY KEY AUTOINCREMENT, n TEXT); INSERT INTO a(n) VALUES ('x'); SELECT id, n FROM a")],
    ),
    Gate(
        "G-RANDOMBLOB",
        "DuckDB has no randomblob() or zeroblob().",
        "Generate bytes in the application, or use `random()` if any value will do.",
        "RANDOMBLOB",
        [Test("SELECT length(randomblob(4))")],
    ),
]
