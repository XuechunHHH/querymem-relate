"""SQLite -> DuckDB knowledge. Checked on SQLite 3.53.1 and DuckDB 2.0.1."""

from __future__ import annotations

from sqlglot import exp

from querymem_relate.knowledge.base import (
    arbitrary_bare,
    bare_group_rule,
    extreme_bare_rule,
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

def _affinity(col: exp.Expression) -> str | None:
    """SQLite's column affinity from the declared type (https://sqlite.org/datatype3.html, 3.1)."""
    decl = col.meta.get("declared_type") if isinstance(col, exp.Column) else None
    if decl is None:
        return None
    d = decl.upper()
    if "INT" in d:
        return "INTEGER"
    if any(k in d for k in ("CHAR", "CLOB", "TEXT")):
        return "TEXT"
    if "BLOB" in d or not d:
        return "BLOB"
    if any(k in d for k in ("REAL", "FLOA", "DOUB")):
        return "REAL"
    return "NUMERIC"


def _int_literal(n: exp.Expression) -> bool:
    if isinstance(n, exp.Neg):
        n = n.this
    return isinstance(n, exp.Literal) and n.is_int


COMPARE = (exp.EQ, exp.NEQ, exp.GT, exp.GTE, exp.LT, exp.LTE)


def _text_vs_number(n: exp.Expression) -> bool:
    return isinstance(n, COMPARE) and any(
        _affinity(a) == "TEXT" and _int_literal(b) for a, b in ((n.left, n.right), (n.right, n.left)))


def _quote_number(n: exp.Expression) -> exp.Expression:
    new = n.copy()
    for side in ("this", "expression"):
        v = new.args[side]
        if _int_literal(v):
            new.set(side, exp.Literal.string(v.sql()))
    return new


def _mixed_column(n: exp.Expression) -> bool:
    """A column SQLite declares as a number whose target column is text: the SQLite column holds
    numbers and text (often ''), so the migration kept it as VARCHAR."""
    t = n.meta.get("target_type") if isinstance(n, exp.Column) else None
    if t is None or _affinity(n) not in ("INTEGER", "REAL", "NUMERIC") or not exp.DataType.build(t).is_type(*exp.DataType.TEXT_TYPES):
        return False
    # Only where it is used as a number; reading or matching it as text works the same on both.
    child, p = n, n.parent
    while isinstance(p, (exp.Paren, exp.Cast)):
        child, p = p, p.parent
    if isinstance(p, COMPARE):
        other = p.right if child is p.left else p.left
        return not (isinstance(other, exp.Literal) and other.is_string)
    return isinstance(p, (exp.Avg, exp.Sum, exp.Max, exp.Min, exp.Add, exp.Sub, exp.Mul, exp.Div, exp.Between, exp.In, exp.Ordered))


def _hidden_distinct_order(n: exp.Expression) -> bool:
    """SELECT DISTINCT ... ORDER BY an expression the select list does not have."""
    if not isinstance(n, exp.Select) or not n.args.get("distinct") or not n.args.get("order"):
        return False
    shown = {e.sql() for p in n.expressions for e in (p, p.unalias())} | {p.alias_or_name for p in n.expressions}
    return any(o.this.sql() not in shown and not (isinstance(o.this, exp.Literal) and o.this.is_int) for o in n.args["order"].expressions)


def _nested_limit(n: exp.Expression) -> bool:
    """ORDER BY ... LIMIT inside a subquery or CTE, where the tie check cannot see the rows."""
    return isinstance(n, exp.Select) and bool(n.args.get("order")) and bool(n.args.get("limit")) and n.parent is not None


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
        ), Test(
            # grouped by o.cid, which the join makes equal to the key c.id
            "SELECT c.last, COUNT(*) FROM o JOIN c ON o.cid = c.id GROUP BY o.cid ORDER BY c.last",
            "CREATE TABLE c(id INTEGER PRIMARY KEY, last TEXT); CREATE TABLE o(cid INT, amt INT);"
            " INSERT INTO c VALUES (1,'Lee'),(2,'Kim'); INSERT INTO o VALUES (1,5),(1,7),(2,3);",
        )],
        [
            # every column is grouped or aggregated: already valid in DuckDB
            Test("SELECT c.id, c.last, COUNT(*) FROM c GROUP BY c.id, c.last ORDER BY c.id",
                 "CREATE TABLE c(id INTEGER PRIMARY KEY, last TEXT); INSERT INTO c VALUES (1,'Lee'),(2,'Kim');"),
        ],
    ),
    Rule(
        "R-DQ-STRING",
        "SQLite reads a double-quoted name that is not a column as a string literal. DuckDB reads it "
        "as a column and fails. Write it as a single-quoted string.",
        lambda n: isinstance(n, exp.Column) and n.meta.get("string", False),
        lambda n: exp.Literal.string(n.meta.get("raw", n.name)),
        [
            Test('SELECT name FROM t WHERE city = "Paris" OR name = "Bo"',
                 "CREATE TABLE t(name TEXT, city TEXT); INSERT INTO t VALUES ('Ann','Paris'),('Bo','Rome'),('Cy','Oslo');"),
            Test('SELECT "a" || "b"'),
        ],
        ignores=[
            # "city" is a column, so it stays a column
            Test('SELECT "city" FROM t ORDER BY "city"', "CREATE TABLE t(city TEXT); INSERT INTO t VALUES ('Oslo'),('Paris');"),
        ],
    ),
    Rule(
        "R-TEXT-VS-NUMBER",
        "SQLite compares a TEXT column with a number as text: it turns the number into a string "
        "('99' > 150 is true). DuckDB rejects VARCHAR compared with INTEGER. Quote the number.",
        _text_vs_number,
        _quote_number,
        [Test("SELECT x FROM t WHERE x > 150 OR x = 7 OR -5 > x",
              "CREATE TABLE t(x TEXT); INSERT INTO t VALUES ('100'),('150'),('99'),('7'),(' 12'),('-6');")],
        ignores=[
            # an INTEGER column compares as a number, and DuckDB already does that
            Test("SELECT n FROM t WHERE n > 50", "CREATE TABLE t(n INT); INSERT INTO t VALUES (100),(9);"),
        ],
    ),
    Rule(
        "R-AVG-TEXT",
        "SQLite avg() and sum() read numbers out of TEXT values. DuckDB has no avg(VARCHAR). Cast to "
        "DOUBLE, which fails loudly on text that is not a number rather than return a guess.",
        lambda n: isinstance(n, (exp.Avg, exp.Sum)) and _affinity(n.this) == "TEXT",
        lambda n: type(n)(this=exp.Cast(this=n.this.copy(), to=exp.DataType.build("DOUBLE"))),
        [Test("SELECT avg(x), sum(x), avg(x) FILTER (WHERE x > '2') FROM t",
              "CREATE TABLE t(x TEXT); INSERT INTO t VALUES ('18'),('15.5'),(' 12'),('1e3'),(NULL);")],
    ),
    extreme_bare_rule(
        "R-BARE-MINMAX",
        [
            Test("SELECT name, MAX(age) FROM p", "CREATE TABLE p(name TEXT, age INT, g INT); INSERT INTO p VALUES ('Ann',30,1),('Bo',41,1),('Cy',25,2);"),
            Test("SELECT g, name, MIN(age), COUNT(*) FROM p GROUP BY g ORDER BY g",
                 "CREATE TABLE p(name TEXT, age INT, g INT); INSERT INTO p VALUES ('Ann',30,1),('Bo',41,1),('Cy',25,2);"),
        ],
        [
            Test("SELECT g, MAX(age) FROM p GROUP BY g ORDER BY g", "CREATE TABLE p(age INT, g INT); INSERT INTO p VALUES (30,1),(41,1),(25,2);"),
        ],
    ),
]

TRAPS = [
    Trap(
        "T-DISTINCT-HIDDEN-ORDER",
        "SELECT DISTINCT ordered by a column it does not select. SQL forbids it; SQLite and DuckDB accept "
        "it, but when one output row comes from rows with different sort values, they order or keep it differently.",
        _hidden_distinct_order,
        [Test("SELECT DISTINCT a FROM t ORDER BY b LIMIT 2",
              "CREATE TABLE t(a TEXT, b INT); INSERT INTO t VALUES ('s',2),('p',8),('r',1),('q',2),('q',2),('r',4),('p',8);")],
    ),
    Trap(
        "T-NESTED-LIMIT-TIES",
        "ORDER BY ... LIMIT inside a subquery. When rows tie on the sort key, the engines can keep "
        "different ones, and the outer query then returns different rows. Both are valid SQL answers.",
        _nested_limit,
        [Test("SELECT a FROM t WHERE a = (SELECT a FROM t GROUP BY a ORDER BY COUNT(*) DESC LIMIT 1)",
              "CREATE TABLE t(a TEXT, b INT); INSERT INTO t VALUES ('x',1),('y',2),('x',3),('z',0),('y',-1);")],
    ),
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
        "G-MIXED-COLUMN",
        "SQLite lets a column declared as a number also hold text, such as ''. A DuckDB column has one "
        "type, so the migration kept it as VARCHAR, and number operations on it fail or compare as text.",
        "Decide what the text values mean (often '' is NULL), clean them, and give the DuckDB column a "
        "number type. Or TRY_CAST the column in the query.",
        _mixed_column,
        [Test("SELECT AVG(x) FROM t", "CREATE TABLE t(x INT); INSERT INTO t VALUES (1),(''),(4);",
              target_setup="CREATE TABLE t(x VARCHAR); INSERT INTO t VALUES ('1'),(''),('4');")],
    ),
    Gate(
        "G-BARE-COLUMN",
        "SQLite fills a column that is neither grouped nor aggregated from an arbitrary row of each "
        "group. DuckDB rejects it, and no rewrite can know which row SQLite picks.",
        "Use any_value(col) if any row's value will do, or add the column to GROUP BY.",
        arbitrary_bare,
        [Test("SELECT g, name, COUNT(*) FROM t GROUP BY g",
              "CREATE TABLE t(g INT, name TEXT); INSERT INTO t VALUES (1,'a'),(1,'b'),(2,'c');")],
    ),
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
