"""SQLite -> DuckDB knowledge. Checked on SQLite 3.53.1 and DuckDB 2.0.1."""

from __future__ import annotations

from sqlglot import exp

from querymem_relate.knowledge.base import (
    bare_group_rule,
    FRACTIONAL_TYPES,
    INT_TYPES,
    Gate,
    Pair,
    Rule,
    Test,
    Trap,
    is_func,
    is_type,
)

RULES = [
    Rule(
        "R-INT-DIV",
        "SQLite truncates integer / integer. DuckDB `/` returns a fraction, and CAST rounds it. Use `//`.",
        lambda n: isinstance(n, exp.Div) and is_type(n.left, INT_TYPES) and is_type(n.right, INT_TYPES),
        lambda n: exp.IntDiv(this=n.left.copy(), expression=exp.Nullif(this=n.right.copy(), expression=exp.Literal.number(0))),
        [
            Test("SELECT 7/2, -7/2, 7/-2, 7/0"),
            Test("SELECT a/b FROM t", "CREATE TABLE t(a INTEGER, b INTEGER); INSERT INTO t VALUES (7,2),(-9,4),(1,0);"),
        ],
    ),
    Rule(
        "R-CAST-TRUNC",
        "SQLite CAST(real AS INTEGER) truncates. DuckDB rounds. Truncate first.",
        lambda n: isinstance(n, exp.Cast) and n.to.this in INT_TYPES and is_type(n.this, FRACTIONAL_TYPES),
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
        # sqlglot keeps NOT LIKE as Like(negate=True), so the negation must be carried over.
        lambda n: exp.ILike(this=n.this.copy(), expression=n.expression.copy(), negate=n.args.get("negate")),
        [
            Test("SELECT 'Abc' LIKE 'abc', 'a_c' LIKE 'A%', 'Abc' NOT LIKE 'abc', 'Abc' NOT LIKE 'x%'"),
            Test("SELECT name FROM t WHERE name LIKE 'al%'", "CREATE TABLE t(name TEXT); INSERT INTO t VALUES ('Alice'),('alan'),('Bob');"),
        ],
        warns=["T-ILIKE-UNICODE"],
    ),
    Rule(
        "R-JULIANDAY",
        "DuckDB has no julianday(). Compute it from the epoch.",
        lambda n: is_func(n, "JULIANDAY") and len(n.expressions) == 1,
        # A DOUBLE cast keeps it typed for later rules (sqlglot cannot type epoch()), and keeps
        # julianday(a) - julianday(b) from becoming `... - x + 2440587.5`.
        lambda n: exp.Cast(to=exp.DataType.build("DOUBLE"), this=exp.Add(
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
        lambda n: is_func(n, "TOTAL") and len(n.expressions) == 1,
        lambda n: exp.Cast(
            this=exp.Coalesce(this=exp.Sum(this=n.expressions[0].copy()), expressions=[exp.Literal.number(0)]),
            to=exp.DataType.build("DOUBLE"),
        ),
        [
            Test("SELECT total(x) FROM t", "CREATE TABLE t(x INTEGER); INSERT INTO t VALUES (2),(3);"),
            Test("SELECT total(x) FROM t", "CREATE TABLE t(x INTEGER);"),
        ],
    ),
    bare_group_rule(
        "R-GROUP-BY-PK",
        "SQLite",
        [Test(
            "SELECT c.id, c.first || ' ' || c.last AS name, SUM(o.amt) AS total FROM c JOIN o ON o.cid = c.id GROUP BY c.id ORDER BY total DESC, c.last",
            "CREATE TABLE c(id INTEGER NOT NULL, first TEXT, last TEXT, PRIMARY KEY (id)); CREATE TABLE o(cid INT, amt INT);"
            " INSERT INTO c VALUES (1,'Ann','Lee'),(2,'Bo','Kim'); INSERT INTO o VALUES (1,5),(1,7),(2,3);",
        )],
        [
            # every column is grouped or aggregated: already valid in DuckDB
            Test("SELECT c.id, c.last, COUNT(*) FROM c GROUP BY c.id, c.last ORDER BY c.id",
                 "CREATE TABLE c(id INTEGER PRIMARY KEY, last TEXT); INSERT INTO c VALUES (1,'Lee'),(2,'Kim');"),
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
        lambda n: isinstance(n, exp.Typeof) or is_func(n, "TYPEOF"),
        [Test("SELECT typeof(1), typeof(1.5), typeof('a')")],
    ),
]

GATES = [
    Gate(
        "G-AUTOINCREMENT",
        "sqlglot drops AUTOINCREMENT, so DuckDB rejects inserts that omit the id.",
        "Create a SEQUENCE and use `id INTEGER PRIMARY KEY DEFAULT nextval('seq')`.",
        lambda n: isinstance(n, exp.AutoIncrementColumnConstraint),
        [Test("CREATE TABLE a(id INTEGER PRIMARY KEY AUTOINCREMENT, n TEXT); INSERT INTO a(n) VALUES ('x'); SELECT id, n FROM a")],
    ),
    Gate(
        "G-RANDOMBLOB",
        "DuckDB has no randomblob() or zeroblob().",
        "Generate bytes in the application, or use `random()` if any value will do.",
        lambda n: is_func(n, "RANDOMBLOB", "ZEROBLOB"),
        [Test("SELECT length(randomblob(4))"), Test("SELECT zeroblob(2)")],
    ),
]


PAIR = Pair("sqlite", "duckdb", RULES, TRAPS, GATES)
