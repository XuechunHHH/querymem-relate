"""Postgres -> DuckDB knowledge. Checked on PostgreSQL 16.2 (en_US.UTF-8) and DuckDB 2.0.1."""

from __future__ import annotations

from sqlglot import exp

from querymem_relate.knowledge.base import Gate, Pair, Rule, Test, Trap, _func

FLOAT_TYPES = {exp.DataType.Type.DOUBLE, exp.DataType.Type.FLOAT}
TEXT_TYPES = {exp.DataType.Type.TEXT, exp.DataType.Type.VARCHAR}


def _text(node: exp.Expression) -> bool:
    return node.type is not None and node.type.this in TEXT_TYPES


RULES = [
    Rule(
        "PG-R-ROUND-FLOAT",
        "Postgres round(double) rounds half to even. DuckDB round() rounds half away from zero. Use round_even(x, 0).",
        lambda n: isinstance(n, exp.Round) and n.args.get("decimals") is None
        and n.this.type is not None and n.this.type.this in FLOAT_TYPES,
        lambda n: exp.Anonymous(this="round_even", expressions=[n.this.copy(), exp.Literal.number(0)]),
        [
            Test("SELECT round(2.5::float8), round(-0.5::float8), round(3.5::float8)"),
            Test("SELECT round(x) FROM t", "CREATE TABLE t(x DOUBLE PRECISION); INSERT INTO t VALUES (0.5),(1.5),(2.5),(-2.5);"),
        ],
    ),
    Rule(
        "PG-R-JSONB-BUILD",
        "DuckDB has no jsonb_build_object() or json_build_object(). Use json_object().",
        lambda n: _func(n, "JSONB_BUILD_OBJECT") or _func(n, "JSON_BUILD_OBJECT"),
        lambda n: exp.Anonymous(this="json_object", expressions=[e.copy() for e in n.expressions]),
        [Test("SELECT jsonb_build_object('a', 1, 'b', 'x')->>'b', json_build_object('n', 2)->>'n'")],
    ),
]

TRAPS = [
    Trap(
        "PG-T-NUMERIC-SCALE",
        "Unbounded NUMERIC becomes DECIMAL(18,3) in DuckDB, so values round to 3 decimal places and NUMERIC / integer becomes a double.",
        lambda n: isinstance(n, exp.DataType) and n.this == exp.DataType.Type.DECIMAL and not n.expressions,
        [Test("SELECT CAST(123456789012345.6789 AS NUMERIC), 1::numeric / 3")],
    ),
    Trap(
        "PG-T-COLLATION",
        "Postgres sorts and compares text with the database collation (here en_US). DuckDB compares bytes, so 'a' < 'B' and ORDER BY on text differ.",
        lambda n: (isinstance(n, exp.Ordered) and _text(n.this))
        or (isinstance(n, (exp.LT, exp.LTE, exp.GT, exp.GTE)) and (_text(n.this) or _text(n.expression))),
        [
            Test("SELECT s FROM t ORDER BY s", "CREATE TABLE t(s TEXT); INSERT INTO t VALUES ('a'),('B'),('c'),('_x');", ordered=True),
            Test("SELECT 'a' < 'B'"),
        ],
    ),
    Trap(
        "PG-T-CHAR-PADDING",
        "sqlglot maps CHAR(n) to TEXT(n), so Postgres blank-padding semantics are lost in length() and comparisons.",
        lambda n: isinstance(n, exp.DataType) and n.this == exp.DataType.Type.CHAR,
        [Test("SELECT length('ab  '::char(5)), 'ab'::char(4) = 'ab  '")],
    ),
    Trap(
        "PG-T-UPPER-UNICODE",
        "Postgres upper('ß') keeps 'ß' under en_US. DuckDB returns 'ẞ'.",
        lambda n: isinstance(n, (exp.Upper, exp.Lower)),
        [Test("SELECT upper('straße')")],
    ),
]

GATES = [
    Gate(
        "PG-G-SERIAL",
        "sqlglot passes SERIAL through, and DuckDB has no SERIAL type.",
        "Create a SEQUENCE and use `id INTEGER DEFAULT nextval('seq')`.",
        "SERIAL",
        [Test("CREATE TABLE s(id SERIAL PRIMARY KEY, n TEXT); INSERT INTO s(n) VALUES ('x'); SELECT id, n FROM s")],
    ),
    Gate(
        "PG-G-IDENTITY",
        "DuckDB does not support GENERATED ... AS IDENTITY columns.",
        "Create a SEQUENCE and use `DEFAULT nextval('seq')`.",
        "AS IDENTITY",
        [Test("CREATE TABLE g(id INT GENERATED ALWAYS AS IDENTITY, n TEXT); INSERT INTO g(n) VALUES ('x'); SELECT id, n FROM g")],
    ),
    Gate(
        "PG-G-WIDTH-BUCKET",
        "DuckDB has no width_bucket().",
        "Compute the bucket with floor() and CASE for the out-of-range buckets.",
        "WIDTH_BUCKET",
        [Test("SELECT width_bucket(5, 0, 10, 4)")],
    ),
]

PAIR = Pair("postgres", "duckdb", RULES, TRAPS, GATES)
