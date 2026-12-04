"""Postgres -> DuckDB knowledge. Checked on PostgreSQL 16.2 (en_US.UTF-8) and DuckDB 2.0.1."""

from __future__ import annotations

from sqlglot import exp

from querymem_relate.knowledge.base import (
    bare_group_rule,
    Gate,
    Pair,
    Rule,
    Test,
    Trap,
    is_func,
    is_type,
)

FLOAT_TYPES = {exp.DataType.Type.DOUBLE, exp.DataType.Type.FLOAT}
TEXT_TYPES = {exp.DataType.Type.TEXT, exp.DataType.Type.VARCHAR}
SERIAL_TYPES = {exp.DataType.Type.SERIAL, exp.DataType.Type.BIGSERIAL, exp.DataType.Type.SMALLSERIAL}


def _postgres_float(node: exp.Expression) -> bool:
    """True only when Postgres itself types the value as float8 or float4: an explicit cast, or a
    base-table column declared that way in the setup schema. sqlglot types decimal literals and
    avg() as DOUBLE, also through a subquery or CTE column, but Postgres types them as numeric, and
    numeric round() already rounds half away from zero like DuckDB."""
    while isinstance(node, (exp.Neg, exp.Paren)):  # -x::float8 parses as Neg(Cast)
        node = node.this
    if isinstance(node, exp.Cast):
        return node.to.this in FLOAT_TYPES
    declared = node.meta.get("declared_type") if isinstance(node, exp.Column) else None
    # udt=True: a domain or other user-defined type builds as USERDEFINED instead of raising.
    return declared is not None and exp.DataType.build(declared, dialect="postgres", udt=True).this in FLOAT_TYPES


RULES = [
    Rule(
        "PG-R-ROUND-FLOAT",
        "Postgres round(double) breaks ties the platform's way, which is half to even on common "
        "platforms. DuckDB round() rounds half away from zero. Use round_even(x, 0) for float8 and float4 values.",
        lambda n: isinstance(n, exp.Round) and n.args.get("decimals") is None and _postgres_float(n.this),
        lambda n: exp.Anonymous(this="round_even", expressions=[n.this.copy(), exp.Literal.number(0)]),
        [
            Test("SELECT round(2.5::float8), round(-0.5::float8), round(3.5::real)"),
            Test("SELECT round(x) FROM t", "CREATE TABLE t(x DOUBLE PRECISION); INSERT INTO t VALUES (0.5),(1.5),(2.5),(-2.5),(NULL),('NaN');"),
        ],
        ignores=[
            # numeric, not float: both engines already round half away from zero
            Test("SELECT round(2.5), round(-2.5)"),
            Test("SELECT round(avg(x)), round(sum(x) / 2.0) FROM t", "CREATE TABLE t(x INT); INSERT INTO t VALUES (2),(3);"),
            # sqlglot types these subquery and CTE columns as DOUBLE too
            Test("SELECT round(a) FROM (SELECT avg(x) AS a FROM t) s", "CREATE TABLE t(x INT); INSERT INTO t VALUES (2),(3);"),
            Test("WITH c AS (SELECT 2.5 AS a) SELECT round(a) FROM c"),
        ],
    ),
    bare_group_rule(
        "PG-R-GROUP-BY-PK",
        "PostgreSQL",
        [Test(
            "SELECT c.id, c.first || ' ' || c.last AS name, SUM(o.amt) AS total FROM c JOIN o ON o.cid = c.id GROUP BY c.id ORDER BY total DESC, c.last",
            "CREATE TABLE c(id INT NOT NULL, first TEXT, last TEXT); ALTER TABLE c ADD CONSTRAINT c_pkey PRIMARY KEY (id); CREATE TABLE o(cid INT, amt INT);"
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
        "so ORDER BY, <, BETWEEN, min(), max(), greatest(), and least() on text differ.",
        lambda n: (isinstance(n, exp.Ordered) and is_type(n.this, TEXT_TYPES))
        or (isinstance(n, (exp.LT, exp.LTE, exp.GT, exp.GTE)) and (is_type(n.this, TEXT_TYPES) or is_type(n.expression, TEXT_TYPES)))
        or (isinstance(n, exp.Between) and is_type(n.this, TEXT_TYPES))
        or (isinstance(n, (exp.Min, exp.Max)) and is_type(n.this, TEXT_TYPES))
        or (isinstance(n, (exp.Greatest, exp.Least)) and any(is_type(a, TEXT_TYPES) for a in [n.this, *n.expressions])),
        [
            Test("SELECT s FROM t ORDER BY s", "CREATE TABLE t(s TEXT); INSERT INTO t VALUES ('a'),('B'),('c'),('_x');"),
            Test("SELECT 'a' < 'B'"),
            Test("SELECT min(s), max(s) FROM t", "CREATE TABLE t(s TEXT); INSERT INTO t VALUES ('a'),('B');"),
            Test("SELECT s FROM t WHERE s BETWEEN 'a' AND 'c'", "CREATE TABLE t(s TEXT); INSERT INTO t VALUES ('a'),('B');"),
            Test("SELECT greatest(s, 'b') FROM t", "CREATE TABLE t(s TEXT); INSERT INTO t VALUES ('a'),('B');"),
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
        "PG-G-JSONB-BUILD",
        "DuckDB has no jsonb_build_object() or json_build_object(). Its json_object() is not a drop-in "
        "replacement: jsonb sorts keys, drops duplicate keys, compares objects by value, and formats "
        "timestamps with a T.",
        "Use json_object() only where the result is read with ->> or compared as text you control, "
        "and check duplicate keys and timestamp values.",
        lambda n: is_func(n, "JSONB_BUILD_OBJECT", "JSON_BUILD_OBJECT"),
        [Test("SELECT jsonb_build_object('a', 1, 'b', 'x')->>'b'")],
    ),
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

PAIR = Pair("postgres", "duckdb", RULES, TRAPS, GATES, strict_types=True)
