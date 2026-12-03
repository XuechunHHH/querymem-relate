"""Download the Chinook scripts at a pinned commit and write the fixtures the eval loads.

Run from the repo root: `uv run python workload/chinook/prepare.py`. The outputs are committed, so
the eval needs no network. Changes made to the upstream scripts, and why:
- Postgres: drop the psql-only lines (DROP DATABASE, CREATE DATABASE, \\c). Checks run in their own
  database.
- Postgres: drop the N prefix from string literals. Postgres types N'...' as character, which strips
  trailing blanks ('Edinburgh ' becomes 'Edinburgh'), so the two engines would load different rows.
- Both: drop the 11 foreign-key constraints. DuckDB cannot load them as written: the SQLite script
  references tables before it creates them, and the Postgres script adds them with ALTER TABLE ...
  ADD FOREIGN KEY, which DuckDB does not support. The report queries do not depend on them.
"""

import re
import urllib.request
from pathlib import Path

COMMIT = "7f67772503d71ba90f19283c38e93923addb43fa"
BASE = f"https://raw.githubusercontent.com/lerocha/chinook-database/{COMMIT}/ChinookDatabase/DataSources/"
HERE = Path(__file__).parent


def fetch(name: str) -> str:
    with urllib.request.urlopen(BASE + name, timeout=60) as r:  # noqa: S310 - fixed https URL
        return r.read().decode("utf-8-sig")


def main() -> None:
    sqlite, n = re.subn(
        r",\s*FOREIGN KEY \([^)]*\) REFERENCES [^\n]*\n\s*ON DELETE NO ACTION ON UPDATE NO ACTION", "", fetch("Chinook_Sqlite.sql")
    )
    pg = "\n".join(l for l in fetch("Chinook_PostgreSql.sql").splitlines() if not re.match(r"(DROP DATABASE|CREATE DATABASE|\\c )", l))
    pg, m = re.subn(r"ALTER TABLE \w+ ADD CONSTRAINT \w+\s+FOREIGN KEY[^;]*;", "", pg)
    pg = re.sub(r"(?<![A-Za-z0-9_'])N'", "'", pg)
    assert n == m == 11, (n, m)
    (HERE / "chinook.sqlite.sql").write_text(sqlite)
    (HERE / "chinook.pg.sql").write_text(pg)
    print(f"wrote fixtures from {COMMIT[:7]}, removed {n} foreign keys from each")


if __name__ == "__main__":
    main()
