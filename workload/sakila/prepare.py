"""Download the Sakila scripts at a pinned commit and write the fixtures the eval loads (LLD-08).

Run from the repo root: `uv run python workload/sakila/prepare.py`. The outputs are committed
(gzipped, because each is over 3 MB), so the eval needs no network. The downloads go to their own
temp directory and are used only as SQL text.

Source: https://github.com/jOOQ/sakila (BSD-2-Clause, see LICENSE), directories sqlite-sakila-db/
and postgres-sakila-db/, the schema and insert-data scripts.

Data. Both upstream insert scripts hold the same 46,273 rows in 15 tables. This script parses
both, checks that every shared column holds the same literal, and writes the rows as multi-row
INSERTs of 500 rows each. The checker caps the statements of one check (engines.MAX_STATEMENTS),
and upstream has one INSERT per row. The literals are copied unchanged, so each engine converts
them to its column types exactly as the upstream script would. Nothing is subset.

Changes made to the upstream scripts, and why. Each one is a real migration blocker: DuckDB, or
sqlglot's transpile into DuckDB, cannot load the upstream statement as written.

SQLite:
- Drop the 30 triggers. Each one sets last_update to DATETIME('NOW') after every insert, so the
  loaded rows would depend on the load time and differ from DuckDB, which has no triggers.
- Drop the 22 foreign keys. The script references tables before it creates them (customer and
  staff reference store, which is created later), and DuckDB does not support ON UPDATE CASCADE.
- `BLOB SUB_TYPE TEXT` (2 columns, a Firebird type name) becomes TEXT. sqlglot cannot parse it.
  SQLite gives both names TEXT affinity, so SQLite loads the same values.
- Drop the upstream comment headers. The notice is kept in LICENSE and in each fixture's header.

Postgres:
- Drop the psql and pg_dump session lines: SET (client_encoding, standard_conforming_strings,
  search_path, and others), COMMENT ON SCHEMA, CREATE and ALTER PROCEDURAL LANGUAGE, every
  ALTER ... OWNER TO, REVOKE and GRANT, and ALTER TABLE ... DISABLE/ENABLE TRIGGER ALL. Checks run
  in their own schema. No string literal holds a backslash, so standard_conforming_strings = off
  changes nothing.
- Sequences: drop `CACHE 1` (DuckDB rejects it) and the `::regclass` cast in the nextval defaults
  (DuckDB has no regclass type). Drop the 13 setval calls (DuckDB has no setval), so the sequences
  start at 1. The inserts give every id, and the report queries only read.
- `CREATE DOMAIN year` (integer with a CHECK) is dropped. film.release_year becomes integer with
  the same CHECK as a column constraint. DuckDB has no domains.
- film.fulltext (tsvector, filled by a trigger), its trigger, and its GiST index are dropped.
  DuckDB has no tsvector.
- The partition children payment_p2007_01 to _06 (CREATE TABLE ... INHERITS), the 6 rules that
  route inserts into them, and their constraints and indexes are dropped. DuckDB has no table
  inheritance or rules. Every payment is dated 2005 or 2006, so the rules never fire and every row
  is in the parent table either way.
- Drop the 3 views that call group_concat (actor_info, film_list, nicer_but_slower_film_list),
  the custom aggregate itself, and its function. DuckDB cannot create a SQL aggregate.
- Drop the 8 PL/pgSQL and SQL functions and the 14 last_updated triggers (BEFORE UPDATE only, so
  loading does not fire them). DuckDB has neither.
- `ALTER TABLE ONLY` becomes `ALTER TABLE` for the 15 primary keys. DuckDB does not parse ONLY.
- Drop the 22 foreign keys on the kept tables. DuckDB does not support ALTER TABLE ... ADD FOREIGN
  KEY, or ON UPDATE CASCADE.
- `CREATE INDEX ... USING btree` loses `USING btree` (16 indexes). DuckDB has no btree index type.
- Kept as is, because DuckDB loads them: CREATE TYPE mpaa_rating AS ENUM, text[] with
  string_to_array(...) in the data, character(20), bytea, boolean, and the 4 other views.
"""

import gzip
import re
import sqlite3
import tempfile
import urllib.request
from collections import Counter
from pathlib import Path

COMMIT = "e089a5b1ec9af0df7a9c6a5d47d49fa1736a4e84"
BASE = f"https://raw.githubusercontent.com/jOOQ/sakila/{COMMIT}/"
FILES = {
    "sqlite_schema": "sqlite-sakila-db/sqlite-sakila-schema.sql",
    "sqlite_data": "sqlite-sakila-db/sqlite-sakila-insert-data.sql",
    "pg_schema": "postgres-sakila-db/postgres-sakila-schema.sql",
    "pg_data": "postgres-sakila-db/postgres-sakila-insert-data.sql",
}
BATCH = 500
HERE = Path(__file__).parent
HEADER = f"""\
-- Sakila sample database, from https://github.com/jOOQ/sakila at {COMMIT[:7]}.
-- BSD-2-Clause, Copyright (c) 2021, jOOQ Object Oriented Querying. See LICENSE.
-- Sakila was originally developed by Mike Hillyer of the MySQL AB documentation team.
-- Prepared by workload/sakila/prepare.py, which lists every change from upstream.
"""


def fetch(names: dict[str, str]) -> dict[str, str]:
    """Download each file into a fresh temp directory and read it back as text."""
    out = {}
    with tempfile.TemporaryDirectory(prefix="sakila-dl-") as d:
        for key, rel in names.items():
            dest = Path(d) / Path(rel).name
            with urllib.request.urlopen(BASE + rel, timeout=120) as r:  # noqa: S310 - fixed https URL
                dest.write_bytes(r.read())
            out[key] = dest.read_text(encoding="utf-8-sig")
    return out


# ---- statement splitting --------------------------------------------------------------------------


def sqlite_statements(text: str) -> list[str]:
    """Statements of a SQLite script, without comments. complete_statement knows that a trigger
    body's semicolons do not end the statement."""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)
    out, buf = [], ""
    for line in text.splitlines():
        if line.strip().startswith("--") and not buf.strip():
            continue
        buf += line + "\n"
        if sqlite3.complete_statement(buf):
            out.append(buf.strip())
            buf = ""
    assert not buf.strip(), buf[:200]
    return out


def pg_statements(text: str) -> list[str]:
    """Statements of a pg_dump script, without comment lines. A statement ends with a line ending in
    ';' outside a dollar-quoted body."""
    out, buf, tag = [], [], None
    for line in text.splitlines():
        if tag is None and not buf and (not line.strip() or line.startswith("--")):
            continue
        buf.append(line)
        for m in re.finditer(r"\$\w*\$", line):
            tag = m.group() if tag is None else (None if m.group() == tag else tag)
        if tag is None and line.rstrip().endswith(";"):
            out.append("\n".join(buf).strip())
            buf = []
    assert not buf, buf[:3]
    return out


# ---- data -----------------------------------------------------------------------------------------


def split_values(s: str) -> list[str]:
    """Split one VALUES tuple's body on top-level commas, outside quotes and parentheses."""
    out, cur, depth, quoted, i = [], [], 0, False, 0
    while i < len(s):
        c = s[i]
        if quoted:
            cur.append(c)
            if c == "'":
                if i + 1 < len(s) and s[i + 1] == "'":
                    cur.append("'")
                    i += 1
                else:
                    quoted = False
        elif c == "'":
            quoted = True
            cur.append(c)
        elif c == "(":
            depth += 1
            cur.append(c)
        elif c == ")":
            depth -= 1
            cur.append(c)
        elif c == "," and depth == 0:
            out.append("".join(cur).strip())
            cur = []
        else:
            cur.append(c)
        i += 1
    out.append("".join(cur).strip())
    return out


INSERT = re.compile(r"^Insert into (\w+)\s*\(([^)]*)\)\s*Values\s*\((.*)\)\s*;?$", re.DOTALL)


def parse_inserts(statements: list[str]) -> tuple[dict[str, tuple[list[str], list[list[str]]]], list[str]]:
    """{table: (columns, rows of SQL literals)} in upstream order, and the statements that are not
    inserts."""
    tables: dict[str, tuple[list[str], list[list[str]]]] = {}
    other = []
    for st in statements:
        m = INSERT.match(st)
        if not m:
            other.append(st)
            continue
        table, cols = m.group(1), [c.strip() for c in m.group(2).split(",")]
        row = split_values(m.group(3))
        assert len(row) == len(cols), (table, row)
        tables.setdefault(table, (cols, []))
        assert tables[table][0] == cols, table
        tables[table][1].append(row)
    return tables, other


STRING_TO_ARRAY = re.compile(r"^string_to_array\(('(?:[^']|'')*'),','\)$")


def unify_data(sq: dict, pg: dict) -> int:
    """Check that every shared column holds the same literal in both scripts, and make the 5 known
    differences agree. Postgres writes special_features as string_to_array('a,b', ','), SQLite as
    'a,b'. Only the SQLite payment table has last_update. Five payments have no rental: SQLite
    (like the original MySQL Sakila) stores NULL, and the Postgres port, whose column is NOT NULL,
    stores a placeholder ('1' four times, '291' once). Both fixtures get NULL."""
    assert list(sq) == list(pg), (list(sq), list(pg))
    n = placeholders = 0
    for table, (scols, srows) in sq.items():
        pcols, prows = pg[table]
        shared = [c for c in scols if c in pcols]
        assert set(pcols) <= set(scols) and (shared == scols or (table, set(scols) - set(pcols)) == ("payment", {"last_update"})), table
        assert len(srows) == len(prows), table
        for s, p in zip(srows, prows, strict=True):
            for c in shared:
                i = pcols.index(c)
                a, b = s[scols.index(c)], p[i]
                if (table, c, a) == ("payment", "rental_id", "NULL") and b in ("'1'", "'291'"):
                    p[i] = "NULL"
                    placeholders += 1
                    continue
                m = STRING_TO_ARRAY.match(b)
                assert a == (m.group(1) if m else b), (table, c, a, b)
            n += 1
    assert placeholders == 5, placeholders
    return n


def inserts(tables: dict) -> list[str]:
    out = []
    for table, (cols, rows) in tables.items():
        for i in range(0, len(rows), BATCH):
            body = ",\n".join("(" + ",".join(r) + ")" for r in rows[i:i + BATCH])
            out.append(f"INSERT INTO {table} ({','.join(cols)}) VALUES\n{body};")
    return out


# ---- schemas --------------------------------------------------------------------------------------


def adapt_sqlite(statements: list[str]) -> tuple[list[str], Counter]:
    kept, n = [], Counter()
    for st in statements:
        if re.match(r"DELETE FROM", st):  # the insert script empties every table first
            n["delete"] += 1
            continue
        if re.match(r"CREATE TRIGGER", st):
            n["trigger"] += 1
            continue
        st, k = re.subn(r",\s*CONSTRAINT \w+ FOREIGN KEY \([^)]*\) REFERENCES \w+ \([^)]*\)(\s+ON (DELETE|UPDATE) (NO ACTION|CASCADE|SET NULL))*", "", st)
        n["foreign key"] += k
        st, k = re.subn(r"BLOB SUB_TYPE TEXT", "TEXT", st)
        n["BLOB SUB_TYPE TEXT"] += k
        kept.append(st if st.endswith(";") else st + ";")
    return kept, n


DROP_PG = {
    "session line": r"(SET |COMMENT ON SCHEMA|CREATE OR REPLACE PROCEDURAL LANGUAGE|ALTER PROCEDURAL LANGUAGE|REVOKE |GRANT )",
    "owner": r"ALTER (TABLE|TYPE|DOMAIN|FUNCTION|AGGREGATE|SEQUENCE|VIEW) [\w.]+(\([^)]*\))? OWNER TO",
    "trigger toggle": r"ALTER TABLE \w+ (DISABLE|ENABLE) TRIGGER ALL",
    "setval": r"SELECT pg_catalog\.setval",
    "domain": r"CREATE DOMAIN year",
    "function": r"CREATE FUNCTION",
    "aggregate": r"CREATE AGGREGATE",
    "trigger": r"CREATE TRIGGER",
    "rule": r"CREATE RULE",
    "group_concat view": r"CREATE VIEW (actor_info|film_list|nicer_but_slower_film_list) ",
    "partition child": r"CREATE TABLE payment_p2007_\d\d ",
    "partition child constraint or index": r"(ALTER TABLE ONLY payment_p2007_\d\d|CREATE INDEX \w+ ON payment_p2007_\d\d )",
    "fulltext index": r"CREATE INDEX film_fulltext_idx",
    "foreign key": r"ALTER TABLE ONLY \w+\s+ADD CONSTRAINT \w+ FOREIGN KEY",
}


def adapt_pg(statements: list[str]) -> tuple[list[str], Counter]:
    kept, n = [], Counter()
    for st in statements:
        drop = next((k for k, p in DROP_PG.items() if re.match(p, st)), None)
        if drop:
            n[drop] += 1
            continue
        st, k = re.subn(r"\s+CACHE 1;", ";", st)
        n["CACHE 1"] += k
        st, k = re.subn(r"nextval\('(\w+)'::regclass\)", r"nextval('\1')", st)
        n["::regclass"] += k
        st, k = re.subn(r"release_year year,", "release_year integer CONSTRAINT year_check CHECK (((release_year >= 1901) AND (release_year <= 2155))),", st)
        n["year column"] += k
        if st.startswith("CREATE TABLE payment ("):
            st, k = re.subn(r"rental_id integer NOT NULL,", "rental_id integer,", st)
            n["payment.rental_id NOT NULL"] += k
        st, k = re.subn(r",\n\s*fulltext tsvector NOT NULL", "", st)
        n["tsvector column"] += k
        st, k = re.subn(r"^ALTER TABLE ONLY (\w+)(\s+ADD CONSTRAINT \w+ PRIMARY KEY)", r"ALTER TABLE \1\2", st)
        n["ALTER TABLE ONLY"] += k
        st, k = re.subn(r" USING btree ", " ", st)
        n["USING btree"] += k
        kept.append(st)
    return kept, n


EXPECTED_SQLITE = {"delete": 16, "trigger": 30, "foreign key": 22, "BLOB SUB_TYPE TEXT": 2}
EXPECTED_PG = {
    "session line": 20, "owner": 53, "trigger toggle": 26, "setval": 13, "domain": 1, "function": 9,
    "aggregate": 1, "trigger": 15, "rule": 6, "group_concat view": 3, "partition child": 6,
    "partition child constraint or index": 30, "fulltext index": 1, "foreign key": 22, "CACHE 1": 13,
    "::regclass": 13, "year column": 1, "tsvector column": 1, "ALTER TABLE ONLY": 15, "USING btree": 16,
    "payment.rental_id NOT NULL": 1,
}


def main() -> None:
    src = fetch(FILES)
    sq_data, sq_other = parse_inserts(sqlite_statements(src["sqlite_data"]))
    pg_data, pg_other = parse_inserts(pg_statements(src["pg_data"]))
    rows = unify_data(sq_data, pg_data)

    sq_schema, sq_n = adapt_sqlite(sqlite_statements(src["sqlite_schema"]) + sq_other)
    pg_schema, pg_n = adapt_pg(pg_statements(src["pg_schema"]) + pg_other)
    for got, want, name in ((sq_n, EXPECTED_SQLITE, "sqlite"), (pg_n, EXPECTED_PG, "postgres")):
        got = {k: v for k, v in got.items() if v}
        assert got == want, (name, got)

    for suffix, schema, data in (("sqlite", sq_schema, sq_data), ("pg", pg_schema, pg_data)):
        text = HEADER + "\n" + "\n\n".join(schema + inserts(data)) + "\n"
        # mtime=0 keeps the gzip bytes the same on every run.
        (HERE / f"sakila.{suffix}.sql.gz").write_bytes(gzip.compress(text.encode(), mtime=0))
        print(f"sakila.{suffix}.sql.gz: {len(text) / 1e6:.1f} MB of SQL, {len(schema)} schema statements, {len(inserts(data))} inserts")
    print(f"wrote fixtures from {COMMIT[:7]}: {rows} rows in {len(sq_data)} tables, the same in both")
    print("sqlite changes:", dict(sq_n))
    print("postgres changes:", dict(pg_n))


if __name__ == "__main__":
    main()
