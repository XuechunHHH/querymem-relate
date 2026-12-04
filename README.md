# QueryMem on Relate

**Memory for coding agents that migrate SQL, kept as a Relate graph of proofs.** When an agent moves a query from SQLite or Postgres to DuckDB, QueryMem runs both versions and compares the rows. It fixes the query with rules it has verified, and records every rule, test, and run in one Relate file. When a rule turns out wrong, one Cypher traversal finds every report that relied on it.

[![ci](https://github.com/XuechunHHH/querymem-relate/actions/workflows/ci.yml/badge.svg)](https://github.com/XuechunHHH/querymem-relate/actions/workflows/ci.yml) ![tests](https://img.shields.io/badge/tests-113%20passing-brightgreen) ![relate](https://img.shields.io/badge/Relate-1.5%20single%20file-blue) ![license](https://img.shields.io/badge/license-MIT-lightgrey)

**[▶ 1:59 demo video](https://xuechunhhh.github.io/querymem-relate/)** · **[Playground: run your own query in the browser, nothing to install](https://xuechunhhh.github.io/querymem-relate/play.html)** · **[Full guide](docs/guide.md)**

![A counterexample quarantines a trusted rule, the graph lights up the 3 reports it broke, and a verified replacement turns them green again](assets/quarantine.gif)

## Use case

An agent rewrites a report query for DuckDB. The new query still runs, but it returns different rows. For example, `LastName LIKE 'g%'` finds 7 customers in SQLite and none in DuckDB, because DuckDB's `LIKE` is case-sensitive. Plain `sqlglot.transpile` returns wrong rows silently on 13 of 60 real reports.

QueryMem keeps proof, not just rules. These relationships matter:

- **Rule → Test → Run.** Each rule is linked to tests, and each test to runs on both engines. A rule is trusted only because those runs agree.
- **Conversion → Rule and Conversion → Query.** Each converted report records the rules it used. So when one counterexample breaks a rule, the graph answers which reports are affected, what they return now, and whether a replacement passes every old test.

On 60 Chinook reports, QueryMem **fixes 10, explains 5, and breaks 0**. It also handles a held-out database it had never seen, Sakila: 60 reports with 0 unexplained after learning from its first run. [Results](docs/guide.md#results-on-a-real-workload).

## How it uses Relate

- **Mode:** single file, [`data/querymem.rl`](data/querymem.rl), 196 KB.
- **Why this mode:** the graph is the record of verification, so it should travel with the code.
  - One file commits to git, opens read-only for `check` and `why`, and rebuilds from scratch with `seed`.
  - The same graph loads in the browser through `@relate/relate-wasm`, where the playground writes to it live.
- **What the graph models:**

```
(:Run)-[:OF]->(:Test)-[:CHECKS]->(:Rule|:Trap|:Gate)-[:FROM|TO]->(:Dialect)
(:Workload)-[:HAS]->(:Query)<-[:CONVERTS]-(:Conversion)-[:USED]->(:Rule)
(:Conversion)-[:REVISES]->(:Conversion)     (:Rule)-[:DEPRECATED_BY]->(:Rule)
```

The blast radius of a broken rule is one traversal. Relate answers it in about 0.03 ms:

```cypher
MATCH (:Rule {id: $id})<-[:USED]-(c:Conversion)-[:CONVERTS]->(q:Query)<-[:HAS]-(w:Workload)
RETURN w.id, q.name, c.verdict
```

## Setup and run

You need Python 3.12 and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/XuechunHHH/querymem-relate && cd querymem-relate
uv sync
uv run querymem demo          # about 5 s: a counterexample quarantines a rule, the blast radius, a verified replacement
```

Next steps:

```bash
uv run querymem try                                    # 8 ready-made examples on Chinook
uv run querymem try like-search --value "s%"           # change one value
uv run querymem check "SELECT 7/2, CAST(3.9 AS INTEGER)"   # any query: converted, run on both engines, compared
uv run querymem why R-LIKE-ILIKE                       # the tests and runs behind a rule
```

You can also run it without installing anything:

- **In the browser:** the [playground](https://xuechunhhh.github.io/querymem-relate/play.html) lets you try your own query, break a rule, and ask the graph.
- **From a coding agent:** run `claude mcp add querymem -- uv run --extra mcp querymem mcp` (after `uv sync --extra mcp`).

The Postgres pair is optional: `uv sync --extra postgres`. See [docs/postgres.md](docs/postgres.md).

## Where the data lives

- **The store:** [`data/querymem.rl`](data/querymem.rl), the persistent Relate store committed to this repo. It holds the verified knowledge for both pairs and the Chinook conversions.
- **Inspect it:**
  - `uv run querymem why <id>` or `uv run querymem impact R-LIKE-ILIKE`
  - the [overview page](https://xuechunhhh.github.io/querymem-relate/), which loads the same graph into Relate WASM
- **Rebuild it:**
  - `uv run querymem seed`
  - then `uv run querymem eval workload/chinook`, with and without `--from postgres`
- **Related files:**
  - [`workload/`](workload): eval reports per workload
  - [`docs/graph.json`](docs/graph.json): the website's export of the graph

---

[Full guide](docs/guide.md) · [Command reference](docs/reference.md) · [Video plan](video/presentation.md) · MIT license
