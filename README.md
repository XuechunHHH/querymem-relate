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
(:Rule|:Trap|:Gate {id, summary, status})
(:Test {sql, setup, target_sql})-[:CHECKS]->(:Rule|:Trap|:Gate)
(:Run {kind, verdict, source_result, target_result, engines, at})-[:OF]->(:Test)
(:Rule)-[:WARNS]->(:Trap)
```

A rule is `trusted` only when its rewrite passes on both engines and the converter without it fails at least one test. It is `redundant` when the converter already gets the case right, and `rejected` when the rewrite is wrong. A trap is `confirmed` only when the engines really disagree. A gate is `confirmed` only when DuckDB rejects the plain transpile. Status always comes from `Run` nodes, never from the author.

## Setup and run

Prerequisites: Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```bash
git clone <repo-url>
cd querymem-relate
uv sync
uv run querymem check "SELECT customer, qty / boxes, CAST(price AS INTEGER) FROM orders WHERE customer LIKE 'al%' OR customer LIKE 'él%'" --setup examples/orders.sql
```

`check` prints one JSON object: a verdict (`safe`, `rewrite`, `warn`, `mismatch`, or `block`), the DuckDB SQL, the plain sqlglot transpile for comparison, every rule, trap, and gate that applied with its run counts, and the rows both engines returned. It exits with 1 on `block` or `mismatch` and 2 on bad input.

In the example, typed conversion fixes the integer division and `R-CAST-TRUNC` fixes the cast, but the `T-ILIKE-UNICODE` trap fires. DuckDB returns an extra `ÉLODIE` row that SQLite does not.

```bash
uv run querymem why R-LIKE-ILIKE   # every test and run behind one rule
uv run querymem seed               # re-verify all knowledge and rebuild data/querymem.rl
uv run pytest
```

## Where the data lives

`data/querymem.rl`, committed to this repo.
