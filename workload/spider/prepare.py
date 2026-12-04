"""Build the Spider workloads: queries written by other people, on their databases (LLD-12).

Spider (Yu et al., 2018, CC BY-SA 4.0) is a public text-to-SQL benchmark: natural-language questions
with gold SQLite queries over 200 databases. Its gold SQL is a large, third-party sample of how
people write SQLite. We use the `dev` split to find what QueryMem gets wrong and the `train` split,
on 140 other databases, as the held-out measure.

    uv run python workload/spider/prepare.py [--split dev|train]

Downloads spider_data.zip (206 MB) once into ~/.cache/querymem-spider, checks its SHA-256, and
writes one workload per database under ~/.cache/querymem-spider/<split>/<db>/:

- <db>.sqlite.sql.gz: the database exactly as Spider ships it: its own CREATE TABLE statements and
  every row, so SQLite keeps Spider's type affinities.
- <db>.duckdb.sql.gz: the same rows for DuckDB. A migration has to choose DuckDB types, and Spider
  columns often hold values their declared type does not (text in an int column, dates as
  integers), so each column's type comes from the values it actually holds: BIGINT if every value
  is an integer, DOUBLE if every value is a number, VARCHAR otherwise. Keys and foreign keys are
  left out, because Spider's data does not always satisfy them.
- queries.sqlite.sql: the gold queries, named <split>_<n>, with the question as the intent.

Nothing from Spider is committed to this repo except the eval reports (workload/spider/report.*.json),
which quote its queries under the same license (see LICENSE.md).
"""

from __future__ import annotations

import argparse
import collections
import gzip
import hashlib
import json
import sqlite3
import urllib.request
import zipfile
from pathlib import Path

URL = "https://huggingface.co/datasets/HAL-9001/spider-databases/resolve/main/spider_data.zip"
SHA256 = "00636695dabed6b5f4b8328a16b13e069a2f16591d5efcce57660669c85b121b"
CACHE = Path.home() / ".cache" / "querymem-spider"
SPLITS = {"dev": "dev.json", "train": "train_spider.json"}
BATCH = 5000  # rows per INSERT, so the biggest database stays under the 1,000-statement cap per check


def fetch() -> Path:
    CACHE.mkdir(parents=True, exist_ok=True)
    z = CACHE / "spider_data.zip"
    if not z.is_file():
        print(f"downloading {URL}")
        urllib.request.urlretrieve(URL, z)
    h = hashlib.sha256()
    with z.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    if h.hexdigest() != SHA256:
        raise SystemExit(f"{z} has SHA-256 {h.hexdigest()}, expected {SHA256}; delete it and run again")
    root = CACHE / "spider_data"
    if not (root / "dev.json").is_file():
        with zipfile.ZipFile(z) as zf:
            for m in zf.namelist():  # only the files we read, and never outside the cache
                if m.startswith("spider_data/") and ".." not in m and not m.endswith("/"):
                    zf.extract(m, CACHE)
    return root


def literal(v) -> str:
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        return repr(v) if v == v and v not in (float("inf"), float("-inf")) else "NULL"
    if isinstance(v, bytes):
        v = v.decode("utf-8", "replace")
    return "'" + str(v).replace("'", "''") + "'"


def q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def dump(db: Path) -> tuple[str, str]:
    src = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    src.text_factory = lambda b: b.decode("utf-8", "replace")
    tables = src.execute("SELECT name, sql FROM sqlite_master WHERE type = 'table' AND sql IS NOT NULL AND name NOT LIKE 'sqlite_%' ORDER BY rowid").fetchall()
    sqlite_out, duck_out = [], []
    for name, ddl in tables:
        cols = [r[1] for r in src.execute(f"PRAGMA table_info({q(name)})")]
        kinds = []
        for c in cols:
            seen = {t for (t,) in src.execute(f"SELECT DISTINCT typeof({q(c)}) FROM {q(name)}")} - {"null"}
            kinds.append("BIGINT" if seen <= {"integer"} and seen else "DOUBLE" if seen <= {"integer", "real"} and seen else "VARCHAR")
        sqlite_out.append(ddl.rstrip(";") + ";")
        duck_out.append(f"CREATE TABLE {q(name)} ({', '.join(f'{q(c)} {k}' for c, k in zip(cols, kinds))});")
        rows = src.execute(f"SELECT * FROM {q(name)}").fetchall()
        for i in range(0, len(rows), BATCH):
            values = ", ".join("(" + ", ".join(literal(v) for v in r) + ")" for r in rows[i:i + BATCH])
            stmt = f"INSERT INTO {q(name)} VALUES {values};"
            sqlite_out.append(stmt)
            duck_out.append(stmt)
    src.close()
    return "\n".join(sqlite_out) + "\n", "\n".join(duck_out) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--split", choices=sorted(SPLITS), default="dev")
    args = ap.parse_args()
    root = fetch()
    items = json.loads((root / SPLITS[args.split]).read_text())
    by_db: dict[str, list[dict]] = collections.defaultdict(list)
    for i, it in enumerate(items):
        by_db[it["db_id"]].append({"n": i, **it})
    out = CACHE / args.split
    for db, qs in sorted(by_db.items()):
        d = out / db
        d.mkdir(parents=True, exist_ok=True)
        s, k = dump(root / "database" / db / f"{db}.sqlite")
        (d / f"{db}.sqlite.sql.gz").write_bytes(gzip.compress(s.encode()))
        (d / f"{db}.duckdb.sql.gz").write_bytes(gzip.compress(k.encode()))
        lines = []
        for it in qs:
            sql = it["query"].strip().rstrip(";")
            question = " ".join(it["question"].split())
            lines += [f"-- name: {args.split}_{it['n']:04d}", f"-- intent: {question}", sql + ";", ""]
        (d / "queries.sqlite.sql").write_text("\n".join(lines))
    print(f"{len(items)} {args.split} queries on {len(by_db)} databases in {out}")


if __name__ == "__main__":
    main()
