# QueryMem on Relate

A SQL migration agent whose memory is a graph of proofs. When a learned rule goes bad, the graph finds everything that learned from it.

## Use case

Moving SQL between engines breaks in quiet ways. `NULL` handling, integer division, and timestamp precision differ, and the migrated query still runs. QueryMem runs every converted query on both engines and compares the results. Each verified result becomes memory for the next conversion.

The relationships that matter:

- A rewrite rule is proven by test runs.
- A converted query is derived from the rules and earlier conversions it used.
- A semantic trap is backed by a counterexample.
- A failed rule is replaced by a newer rule.

When a rule fails an audit, one Cypher traversal returns every conversion derived from it, and the agent re-validates each one.

## Results on a real workload

QueryMem runs 30 store reports on [Chinook](https://github.com/lerocha/chinook-database), the public sample music-store database, in both its SQLite and Postgres versions. For each query it compares a plain `sqlglot.transpile` with its own conversion, both checked against the source engine:

| Pair | Plain transpile runs but rows differ | Plain transpile fails | QueryMem fixes with a verified rule | fixes by typed conversion | explains with a trap | unexplained | breaks |
|---|---|---|---|---|---|---|---|
| SQLite to DuckDB | 7 | 2 | 5 | 3 | 1 | 0 | 0 |
| Postgres to DuckDB | 5 | 0 | 0 | 3 | 2 | 0 | 0 |

The other queries return the same rows either way. For example, plain transpile keeps `LastName LIKE 'g%'` as a case-sensitive DuckDB `LIKE`, which returns none of the 7 customers SQLite finds, from Girard to Gutiérrez. A verified rule makes it `ILIKE`. On Postgres, `ORDER BY` on city names sorts "São Paulo" differently, and the collation trap says why.

"Explains" means a confirmed trap fired on a query whose rows differ. That is a correlation, so each one was checked by hand. Both explained Postgres queries differ only in row order, from en_US collation vs byte order. The rows are the same.

Reproduce it with `uv run querymem eval workload/chinook` (add `--from postgres` for the second row). Per-query details, including the SQL each side ran, are in `workload/chinook/report.sqlite.json` and `report.pg.json`. The queries were written once and not tuned to these numbers. `workload/chinook/prepare.py` documents how the fixtures were derived from the upstream scripts.

## When a rule turns out wrong

`R-LIKE-ILIKE` rewrites SQLite `LIKE` to DuckDB `ILIKE`, and it passes all its seed tests. It is still only right for ASCII: SQLite `LIKE` folds ASCII case only, while `ILIKE` folds every letter. Add that counterexample and audit the rule:

```bash
cp data/querymem.rl /tmp/demo.rl          # the demo writes to the store, so use a copy
uv run querymem --store /tmp/demo.rl counterexample R-LIKE-ILIKE "SELECT 'É' LIKE 'é'"
uv run querymem --store /tmp/demo.rl audit R-LIKE-ILIKE
uv run querymem --store /tmp/demo.rl impact R-LIKE-ILIKE
```

- `audit` re-runs every test of the rule. The new one fails, because SQLite says false and DuckDB `ILIKE` says true, so the rule becomes `quarantined`.
- The audit then walks the graph from the rule to every conversion that used it, re-checks each one without the rule, and links the new result to the old one with `REVISES`.
- `impact` shows the blast radius. Four Chinook reports used the rule. Three of them now return wrong rows without it (`customers_last_name_g`, `artists_named_the`, `customers_city_search`), so a person or an agent knows exactly which reports to fix. `audio_media_types` still passes.
- `check` no longer applies the quarantined rule.

Nothing here is simulated. The counterexample is a real engine difference, and the conversions are the ones `eval` recorded.

## How it uses Relate

- Mode: single file (`data/querymem.rl`)
- Why this mode: the store is a build artifact of the knowledge seed. One file commits to git, ships with the repo, and opens read-only, so `check` and `why` never change it. `querymem seed` rebuilds it from scratch, so a rerun after a DuckDB or sqlglot upgrade shows exactly which proofs changed.
- What the graph models:

```
(:Rule|:Trap|:Gate {id, summary, status, source, target})
(:Rule|:Trap|:Gate)-[:FROM]->(:Dialect), (:Rule|:Trap|:Gate)-[:TO]->(:Dialect)
(:Test {sql, setup, target_sql})-[:CHECKS]->(:Rule|:Trap|:Gate)
(:Run {kind, verdict, source_result, target_result, engines, at})-[:OF]->(:Test)
(:Rule)-[:WARNS]->(:Trap)

(:Workload)-[:HAS]->(:Query)<-[:CONVERTS]-(:Conversion)
(:Conversion)-[:USED]->(:Rule), (:Conversion)-[:HIT]->(:Trap|:Gate)
(:Run)-[:VERIFIES]->(:Conversion), (:Conversion)-[:REVISES]->(:Conversion)
```

The blast radius is one traversal:

```cypher
MATCH (:Rule {id: $id})<-[:USED]-(c:Conversion)-[:CONVERTS]->(q:Query)<-[:HAS]-(w:Workload)
OPTIONAL MATCH (latest:Conversion {status: 'current'})-[:REVISES*1..]->(c)
RETURN w.id, q.name, c.verdict AS before, latest.verdict AS after
```

A rule is `trusted` only when it applies to every one of its tests, its rewrite passes on both engines, and the converter without it fails at least one test. It is `redundant` when the converter already gets the case right, and `rejected` when the rewrite is wrong. A trap is `confirmed` only when it fires on its tests and the engines really disagree. A gate is `confirmed` only when it fires on its tests and DuckDB rejects the plain transpile. Gates and traps match the parsed query, never raw text, so a column named `serial` is not a SERIAL column. Status always comes from `Run` nodes, never from the author.

## Setup and run

Prerequisites: [uv](https://docs.astral.sh/uv/). uv uses Python 3.12 from `.python-version`. The Postgres extra needs Python 3.12 or earlier.

```bash
git clone <repo-url>
cd querymem-relate
uv sync
uv run querymem check "SELECT customer, qty / boxes, CAST(price AS INTEGER) FROM orders WHERE customer LIKE 'al%' OR customer LIKE 'él%'" --setup examples/orders.sql
```

`check` prints one JSON object with these fields:

- `pair`: the dialect pair, for example `sqlite->duckdb`.
- `verdict`: one of `safe`, `rewrite`, `warn`, `mismatch`, `block`, or `unverified` (the query failed on the source engine).
- `target_sql`: the DuckDB SQL. `plain_sqlglot_sql` is the plain transpile, for comparison.
- `rules`, `traps`, `gates`: every item that applied, with its run counts.
- `verification`: the raw comparison (`verdict` is `PASS`, `MISMATCH`, `SOURCE_ERROR`, or `TARGET_ERROR`) and the rows both engines returned. On `unverified` it has `error` and `note` instead of rows. `ordered` is true when the query has a top-level ORDER BY. `order_checked` is true when the sort columns are in the result, so their order was compared too. Tied rows may come back in any order.
- `next`: the follow-up command.

It exits with 1 on `block`, `mismatch`, or `unverified`, and with 2 on bad input or an engine that cannot run. Errors after argument parsing are JSON too: `{"error": {"code", "message", "fix"}}`.

Limits for checked SQL, on every engine, that the SQL cannot turn off:

- **Time.** 10 seconds per statement, and 30 seconds for the whole check (setup plus query, both engines).
- **Statements.** At most 1,000 per check.
- **Result size.** At most 100,000 rows or 64 MB per result.

A check that hits a limit is `unverified`, with the reason.

Results compare by value. Two engines never return identical Python values, so representation differences are folded, for example `1.0` vs `1.000`, or reordered JSON keys. For Postgres to DuckDB, bool, date, timestamp, and bytes must also keep their type, since both engines have those types. JSON values compare as JSON, so JSON `null` is not SQL NULL.

In the example, typed conversion fixes the integer division and `R-CAST-TRUNC` fixes the cast, but the `T-ILIKE-UNICODE` trap fires. DuckDB returns an extra `ÉLODIE` row that SQLite does not.

```bash
uv run querymem why R-LIKE-ILIKE   # every test and run behind one rule
uv run pytest
```

### Postgres to DuckDB (optional)

```bash
uv sync --extra postgres
uv run querymem check "SELECT name, round(price) FROM products ORDER BY name" --from postgres --setup examples/products.pg.sql
```

`PG-R-ROUND-FLOAT` rewrites `round()` on the float `price` column to `round_even()`, because Postgres rounds float ties half to even on common platforms. It leaves `round()` on numeric values alone, since numeric already rounds like DuckDB. The verdict is still `mismatch`: `PG-T-COLLATION` explains why. Postgres sorts `_sample, apple, Banana, cherry` (en_US), and DuckDB sorts `Banana, _sample, apple, cherry` (bytes).

No Docker. The extra installs [pgserver](https://github.com/orm011/pgserver), which ships PostgreSQL 16.2 binaries.

- **Where it runs.** The first Postgres check in a process starts a private server in a temp directory. On macOS and Linux it listens on a Unix socket in a 0700 directory, with no TCP port. The server and its directory are deleted at exit, including on SIGTERM, SIGHUP, and Ctrl-C. SIGKILL cannot be caught and leaves them behind.
- **Locale.** Checks run in a database created with the `en_US.UTF-8` locale, so the machine needs that locale. If it is missing, `check` returns `ENGINE_START_FAILED` with the fix.
- **Privileges.** Checked SQL is untrusted. On Postgres it runs as a non-superuser role with no CREATE on the database, in a schema that the server's admin creates for the check and drops afterwards. A superuser could run shell commands with `COPY ... TO PROGRAM`. SQLite cannot `ATTACH` files. DuckDB has external access off, a 2 GB memory limit, and 4 threads. It spills to a private temp directory capped at 1 GB, which is removed after the check.
- **PG_DSN.** Set `PG_DSN` to use another Postgres instead, for example a newer version. Point it only at a disposable database: checked SQL runs with that role's privileges. The role needs CONNECT and CREATE on the database. A role that is, or through membership can `SET ROLE` to, a superuser, a role with CREATEROLE or BYPASSRLS, or `pg_execute_server_program`, `pg_read_server_files`, or `pg_write_server_files` is refused.
- **Windows.** pgserver listens on 127.0.0.1 with trust auth there, so any local process can connect while a check runs. Prefer macOS or Linux, or `PG_DSN`.
- **Root.** pgserver changes the host when run as root (it adds a system user and opens directory permissions), so querymem refuses to start it as root. Use a normal user, or `PG_DSN`.

Without the extra, `check --from postgres` returns `ENGINE_UNAVAILABLE` with the install command.

To re-verify all knowledge and rebuild the store, install every extra first:

```bash
uv sync --extra postgres
uv run querymem seed
```

`seed` writes to a temp file and replaces `data/querymem.rl` only when every pair seeded. If an engine is missing or fails to start, it returns `SEED_INCOMPLETE` and leaves the store as it was. Pass `--allow-partial` to seed only the pairs that work.

Known limits of pgserver:

- Its last release was June 2024, so Postgres is frozen at 16.2 and misses later 16.x security fixes. The isolation of checked SQL relies on that server's privilege checks. That is acceptable for a disposable local checker. Use `PG_DSN` for a current Postgres, still on a disposable database.
- Wheels exist for Python 3.12 and earlier on macOS, Linux x86_64, and Windows. There is no Linux aarch64 wheel. On that platform the extra installs only the Postgres driver, so set `PG_DSN`.
- psycopg reads a whole Postgres result into memory before the size cap applies. So the cap bounds what is compared, not the driver's memory.

## Where the data lives

`data/querymem.rl`, committed to this repo. It holds the seeded knowledge for every pair and the conversions from `eval` on Chinook for both pairs. To rebuild it: `uv run querymem seed`, then `uv run querymem eval workload/chinook` and `uv run querymem eval workload/chinook --from postgres`. If a local `seed` changed it, `git checkout data/querymem.rl` restores it.
