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
- Why this mode: TODO
- What the graph models: TODO (node and relationship types)

## Setup and run

Prerequisites: Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```bash
git clone <repo-url>
cd querymem-relate
uv sync
# TODO: first-result command
```

## Where the data lives

`data/querymem.rl`, committed to this repo.
