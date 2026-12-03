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
- `verification`: the rows both engines returned. `ordered` is true when the query has a top-level ORDER BY. `order_checked` is true when the sort columns are in the result, so their order was compared too. Tied rows may come back in any order.

It exits with 1 on `block`, `mismatch`, or `unverified`, and with 2 on bad input or an engine that cannot run. Errors are JSON too: `{"error": {"code", "message", "fix"}}`.

In the example, typed conversion fixes the integer division and `R-CAST-TRUNC` fixes the cast, but the `T-ILIKE-UNICODE` trap fires. DuckDB returns an extra `ÉLODIE` row that SQLite does not.

```bash
uv run querymem why R-LIKE-ILIKE   # every test and run behind one rule
uv run querymem seed               # re-verify all knowledge and rebuild data/querymem.rl (needs every extra)
uv run pytest
```

### Postgres to DuckDB (optional)

```bash
uv sync --extra postgres
uv run querymem check "SELECT name, round(price) FROM products ORDER BY name" --from postgres --setup examples/products.pg.sql
```

`PG-R-ROUND-FLOAT` rewrites `round()` to `round_even()`, because Postgres rounds float ties half to even on common platforms. The verdict is still `mismatch`: `PG-T-COLLATION` explains why. Postgres sorts `_sample, apple, Banana, cherry` (en_US), and DuckDB sorts `Banana, _sample, apple, cherry` (bytes).

No Docker. The extra installs [pgserver](https://github.com/orm011/pgserver), which ships PostgreSQL 16.2 binaries.

- **Where it runs.** The first Postgres check in a process starts a private server in a temp directory. On macOS and Linux it listens on a Unix socket only, with no TCP port. On Windows pgserver uses a local 127.0.0.1 port. The server and its directory are deleted at exit, including on SIGTERM.
- **Locale.** Checks run in a database created with the `en_US.UTF-8` locale, so the machine needs that locale. If it is missing, `check` returns `ENGINE_START_FAILED` with the fix.
- **Privileges.** Checked SQL is untrusted, so it runs as a non-superuser role with a 10 second statement timeout, in a fresh schema that is dropped afterwards. A superuser could run shell commands with `COPY ... TO PROGRAM`. SQLite cannot `ATTACH` files, and DuckDB has external access turned off.
- **PG_DSN.** Set `PG_DSN` to use another Postgres. Point it only at a disposable database with a non-superuser role: checked SQL runs with that role's privileges. A superuser DSN is refused.

Without the extra, `check --from postgres` returns `ENGINE_UNAVAILABLE` with the install command, and `seed` refuses to rebuild the store, since that would drop the Postgres knowledge. Pass `--allow-partial` to seed anyway.

Known limits of pgserver:

- Its last release was June 2024, so Postgres is frozen at 16.2 and misses later 16.x security fixes. That is acceptable for a disposable local checker. Use `PG_DSN` for anything shared.
- Wheels exist for Python 3.12 and earlier on macOS, Linux x86_64, and Windows. There is no Linux aarch64 wheel.
- When run as root, it creates a `pgserver` system user.

## Where the data lives

`data/querymem.rl`, committed to this repo and seeded with every pair. If a local `seed` changed it, `git checkout data/querymem.rl` restores it.
