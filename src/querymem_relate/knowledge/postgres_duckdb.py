"""Postgres -> DuckDB knowledge. Checked on PostgreSQL 16.2 (en_US.UTF-8) and DuckDB 2.0.1."""

from __future__ import annotations

from sqlglot import exp

from querymem_relate.knowledge.base import Gate, Pair, Rule, Test, Trap, is_func, is_type

FLOAT_TYPES = {exp.DataType.Type.DOUBLE, exp.DataType.Type.FLOAT}
TEXT_TYPES = {exp.DataType.Type.TEXT, exp.DataType.Type.VARCHAR}
SERIAL_TYPES = {exp.DataType.Type.SERIAL, exp.DataType.Type.BIGSERIAL, exp.DataType.Type.SMALLSERIAL}


def _distinct_string_keys(args: list[exp.Expression]) -> bool:
    """json_object matches jsonb_build_object only when every key is a distinct string literal.
    jsonb drops duplicate keys (the last wins) and accepts non-text keys. json_object does neither."""
    keys = args[0::2]
    return (
        len(args) % 2 == 0
        and all(isinstance(k, exp.Literal) and k.is_string for k in keys)
        and len({k.this for k in keys}) == len(keys)
    )


RULES = [
    Rule(
        "PG-R-ROUND-FLOAT",
        "Postgres round(double) breaks ties the platform's way, which is half to even on common "
        "platforms. DuckDB round() rounds half away from zero. Use round_even(x, 0).",
        lambda n: isinstance(n, exp.Round) and n.args.get("decimals") is None and is_type(n.this, FLOAT_TYPES),
        lambda n: exp.Anonymous(this="round_even", expressions=[n.this.copy(), exp.Literal.number(0)]),
        [
            Test("SELECT round(2.5::float8), round(-0.5::float8), round(3.5::float8)"),
            Test("SELECT round(x) FROM t", "CREATE TABLE t(x DOUBLE PRECISION); INSERT INTO t VALUES (0.5),(1.5),(2.5),(-2.5),(NULL),('NaN');"),
        ],
    ),
    Rule(
        "PG-R-JSONB-BUILD",
        "DuckDB has no jsonb_build_object() or json_build_object(). Use json_object() when every key is a distinct string literal.",
        lambda n: is_func(n, "JSONB_BUILD_OBJECT", "JSON_BUILD_OBJECT") and _distinct_string_keys(n.expressions),
        lambda n: exp.Anonymous(this="json_object", expressions=[e.copy() for e in n.expressions]),
        [
            Test("SELECT jsonb_build_object('a', 1, 'b', 'x')->>'b', json_build_object('n', 2)->>'n'"),
            # The whole object, with keys out of order: jsonb sorts them, json_object keeps them.
            Test("SELECT jsonb_build_object('b', 1, 'a', NULL)"),
        ],
    ),
]

TRAPS = [
    Trap(
        "PG-T-NUMERIC-SCALE",
        "Unbounded NUMERIC becomes DECIMAL(18,3) in DuckDB, so stored and cast values round to 3 decimal places.",
        lambda n: isinstance(n, exp.DataType) and n.this == exp.DataType.Type.DECIMAL and not n.expressions,
        [
            Test("SELECT CAST(123456789012345.6789 AS NUMERIC)"),
            Test("SELECT price FROM p", "CREATE TABLE p(price NUMERIC); INSERT INTO p VALUES (1.23456),(2.5);"),
        ],
        ddl=True,
    ),
    Trap(
        "PG-T-COLLATION",
        "Postgres sorts and compares text with the database collation (here en_US). DuckDB compares bytes, "
        "so ORDER BY, <, BETWEEN, min(), and max() on text differ.",
        lambda n: (isinstance(n, exp.Ordered) and is_type(n.this, TEXT_TYPES))
        or (isinstance(n, (exp.LT, exp.LTE, exp.GT, exp.GTE)) and (is_type(n.this, TEXT_TYPES) or is_type(n.expression, TEXT_TYPES)))
        or (isinstance(n, exp.Between) and is_type(n.this, TEXT_TYPES))
        or (isinstance(n, (exp.Min, exp.Max)) and is_type(n.this, TEXT_TYPES)),
        [
            Test("SELECT s FROM t ORDER BY s", "CREATE TABLE t(s TEXT); INSERT INTO t VALUES ('a'),('B'),('c'),('_x');"),
            Test("SELECT 'a' < 'B'"),
            Test("SELECT min(s), max(s) FROM t", "CREATE TABLE t(s TEXT); INSERT INTO t VALUES ('a'),('B');"),
            Test("SELECT s FROM t WHERE s BETWEEN 'a' AND 'c'", "CREATE TABLE t(s TEXT); INSERT INTO t VALUES ('a'),('B');"),
        ],
    ),
    Trap(
        "PG-T-CHAR-PADDING",
        "sqlglot maps CHAR(n) to TEXT(n), so Postgres blank-padding semantics are lost in length() and comparisons.",
        lambda n: isinstance(n, exp.DataType) and n.this == exp.DataType.Type.CHAR,
        [
            Test("SELECT length('ab  '::char(5)), 'ab'::char(4) = 'ab  '"),
            # Postgres ignores trailing blanks when comparing char(n), so 'ab' matches 'ab  '.
            Test("SELECT count(*) FROM c WHERE code = 'ab  '", "CREATE TABLE c(code CHAR(4)); INSERT INTO c VALUES ('ab');"),
        ],
        ddl=True,
    ),
    Trap(
        "PG-T-UPPER-UNICODE",
        "Postgres upper('ß') keeps 'ß' under en_US. DuckDB returns 'ẞ'.",
        lambda n: isinstance(n, exp.Upper),
        [Test("SELECT upper('straße')")],
    ),
]

GATES = [
    Gate(
        "PG-G-SERIAL",
        "sqlglot passes SERIAL, BIGSERIAL, and SMALLSERIAL through, and DuckDB has none of them.",
        "Create a SEQUENCE and use `id INTEGER DEFAULT nextval('seq')`.",
        lambda n: isinstance(n, exp.DataType) and n.this in SERIAL_TYPES,
        [
            Test("CREATE TABLE s(id SERIAL PRIMARY KEY, n TEXT); INSERT INTO s(n) VALUES ('x'); SELECT id, n FROM s"),
            Test("CREATE TABLE b(id BIGSERIAL, n TEXT); INSERT INTO b(n) VALUES ('x'); SELECT id, n FROM b"),
            Test("CREATE TABLE m(id SMALLSERIAL, n TEXT); INSERT INTO m(n) VALUES ('x'); SELECT id, n FROM m"),
        ],
    ),
    Gate(
        "PG-G-IDENTITY",
        "DuckDB does not support GENERATED ... AS IDENTITY columns.",
        "Create a SEQUENCE and use `DEFAULT nextval('seq')`.",
        lambda n: isinstance(n, exp.GeneratedAsIdentityColumnConstraint),
        [Test("CREATE TABLE g(id INT GENERATED ALWAYS AS\n  IDENTITY, n TEXT); INSERT INTO g(n) VALUES ('x'); SELECT id, n FROM g")],
    ),
    Gate(
        "PG-G-WIDTH-BUCKET",
        "DuckDB has no width_bucket().",
        "Compute the bucket with floor() and CASE for the out-of-range buckets.",
        lambda n: isinstance(n, exp.WidthBucket) or is_func(n, "WIDTH_BUCKET"),
        [Test("SELECT width_bucket(5, 0, 10, 4)")],
    ),
]

PAIR = Pair("postgres", "duckdb", RULES, TRAPS, GATES)
