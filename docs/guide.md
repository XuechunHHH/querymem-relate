# QueryMem on Relate: the full guide

The [README](../README.md) is the short version. This page has every detail: results per pair, the quarantine and learning loops, the MCP tools, the website, the videos, and how the data is built.

**Proof-carrying memory for coding agents that migrate SQL.** On 60 real reports, plain `sqlglot.transpile` silently returns wrong rows for 13 and fails on 2. QueryMem fixes 10, explains the other 5, and breaks none. Every fix links to the engine runs that prove it. When a rule turns out wrong, one Cypher traversal finds every report that relied on it.

[![ci](https://github.com/XuechunHHH/querymem-relate/actions/workflows/ci.yml/badge.svg)](https://github.com/XuechunHHH/querymem-relate/actions/workflows/ci.yml) ![tests](https://img.shields.io/badge/tests-120%20passing-brightgreen) ![relate](https://img.shields.io/badge/Relate-1.5%20single%20file-blue) ![license](https://img.shields.io/badge/license-MIT-lightgrey)

> **Live, nothing to install:** [overview and 1:59 video](https://xuechunhhh.github.io/querymem-relate/) · [playground: run your own query on SQLite and DuckDB in the browser](https://xuechunhhh.github.io/querymem-relate/play.html)

**[For judges](#for-judges)** · **[Try your own query](#try-your-own-query)** · **[Use it from an agent](#use-it-from-a-coding-agent)**

![From the demo video: a rule's proof on both engines, the reports that used it, a counterexample that takes it out of use, one graph query that finds the 3 reports it broke, and a verified replacement that fixes them](../assets/quarantine.gif)

<sub>Rendered with [Manim](https://www.manim.community/) by `video/quarantine.py` from a real `querymem demo` run. The same run in a terminal: [assets/demo.svg](../assets/demo.svg).</sub>

## Try it in one command

```bash
git clone https://github.com/XuechunHHH/querymem-relate && cd querymem-relate
uv sync
uv run querymem demo
```

It runs in about 5 seconds, on a temp copy of the committed graph. The repo is never changed. Expected output, shortened:

```
2. A counterexample breaks a trusted rule. R-LIKE-ILIKE passed all its seed tests.
   counterexample: SELECT 'É' LIKE 'é'   (SQLite: false, DuckDB ILIKE: true)
   audit -> quarantined

3. Blast radius, one Cypher traversal from the rule: 4 reports used it, 3 now return wrong rows without it.
      artists_named_the          PASS -> MISMATCH
      audio_media_types          PASS -> PASS
      customers_city_search      PASS -> MISMATCH
      customers_last_name_g      PASS -> MISMATCH

4. A verified replacement, R-LIKE-ASCII-FOLD: fold ASCII letters with translate(), compare case-sensitively.
   propose-rule -> trusted on 3 tests, the counterexample included
      artists_named_the          PASS -> MISMATCH -> PASS
      ...
```

## Try your own query

**In the browser, nothing to install.** Open the [playground](https://xuechunhhh.github.io/querymem-relate/play.html) and use "Try your own query":

1. Pick an example.
2. Change the highlighted value.
3. Press "Run on both engines".
4. Read the three results: SQLite, DuckDB after plain transpile, and DuckDB after QueryMem.

The page runs SQLite and the QueryMem converter in Pyodide and DuckDB in duckdb-wasm, on the Chinook database. The rules come from the graph state you pick, so the accented-capital example fails in step 1 and passes in step 3.

**Break a rule yourself.** The playground's "Break a rule" section takes a test you write, for example `SELECT 'É' LIKE 'é'`, and runs it on both engines with only that rule applied. If they disagree, the page does what `querymem counterexample` and `querymem audit` do, with the same graph functions, on the Relate graph in the browser:

1. It writes a `(:Test)-[:CHECKS]->(:Rule)` and a `(:Run)-[:OF]->(:Test)` and sets the rule to `quarantined`.
2. It runs one traversal, `(:Rule)<-[:USED]-(:Conversion)-[:CONVERTS]->(:Query)`, to find every report that used the rule.
3. It checks each report again and writes a new `(:Conversion)-[:REVISES]->(:Conversion)`.

It lists every Cypher statement it wrote. "Ask the graph" then sees your test.

**In a terminal.** The same examples, on the same engines `check` uses:

```bash
uv run querymem try                                   # list the examples
uv run querymem try like-search --value "s%"          # change one value
uv run querymem try group-by-key --value 3
uv run querymem try custom --sql "SELECT Name FROM Genre WHERE Name LIKE 'r%' ORDER BY GenreId"
```

| Example | Change | What it shows |
|---|---|---|
| `like-search` | `'g%'` | SQLite LIKE ignores case; a verified rule rewrites it to ILIKE |
| `accent` | `'É'` | The story's counterexample: wrong in step 1, right in step 3 |
| `whole-minutes` | `60000` | Integer division stays integer |
| `cast-truncate` | `1` | SQLite truncates a cast, DuckDB rounds |
| `days-between` | `'2009-03-01'` | DuckDB has no julianday() |
| `group-by-key` | `5` | DuckDB rejects a column grouped only by its table's key |
| `total-sum` | `'Canada'` | total() returns 0.0 for no rows |
| `upper-unicode` | `'café'` | No safe rewrite, so a confirmed trap flags it |

## Use case

A team moves its report and analytics queries off SQLite or the Postgres OLTP database onto DuckDB, which is much faster for aggregations, and has a coding agent rewrite the SQL. Every query still runs, but some return different rows. `LIKE` stops ignoring case, integer division starts returning fractions, text sorts in a different order. Nobody notices until a report is wrong.

QueryMem runs every converted query on both real engines and compares the rows. What it knows is a graph. Each rewrite rule, semantic trap, and gate links to the tests and engine runs that prove it. Each conversion links to the rules it used. So when a rule turns out wrong, the graph answers the questions a person or an agent needs: which reports relied on it, what happens without it, and whether a replacement passes every test the old rule had.

## Results on a real workload

30 store reports on [Chinook](https://github.com/lerocha/chinook-database), the public sample music-store database, in its SQLite and Postgres versions. Each query runs twice, plain `sqlglot.transpile` and QueryMem's conversion, and both are compared with the source engine:

| Pair | Plain transpile: rows differ | Plain transpile: fails | QueryMem: fixed by a verified rule | fixed by typed conversion | explained by a trap | unexplained | broken |
|---|---|---|---|---|---|---|---|
| SQLite to DuckDB | 7 | 2 | 5 | 3 | 1 | 0 | 0 |
| Postgres to DuckDB, Linux | 6 | 0 | 0 | 2 | 4 | 0 | 0 |
| Postgres to DuckDB, macOS | 5 | 0 | 0 | 3 | 2 | 0 | 0 |

- **Example.** Plain transpile keeps `LastName LIKE 'g%'` case-sensitive in DuckDB, which returns none of the 7 customers SQLite finds, from Girard to Gutiérrez. A verified rule rewrites it to `ILIKE`.
- **"Explained" is checked by hand.** It means a confirmed trap fired on a query whose rows differ, which is a correlation, so each case was inspected. Every explained Postgres query holds the same rows and differs only in order: en_US collation vs byte order.
- **The platform matters for Postgres.** Postgres sorts text with the operating system's C library. glibc's en_US ignores punctuation and spaces, and macOS's does not, so on Linux two more reports sort differently ("R&B/Soul", "Sci Fi & Fantasy"). The headline uses Linux, the usual place Postgres runs, as measured in CI. The SQLite numbers are the same on both.
- **Not tuned.** The queries were written once, before the first run. `uv run querymem eval workload/chinook` (add `--from postgres`) reproduces the table. Per-query SQL and results are in `workload/chinook/report.*.json`.

### Held out: a database it had never seen

The seed knowledge was written for Chinook. [Sakila](https://github.com/jOOQ/sakila), a public DVD-rental database with 46,273 rows, was added later with 30 new reports per pair, written once before the first run. The first run used the knowledge unchanged:

| Sakila, 60 reports (Linux) | Plain: rows differ | Plain: fails | Fixed | Explained | Unexplained | Broken |
|---|---|---|---|---|---|---|
| First run, Chinook knowledge only | 8 | 8 | 7 | 2 | 7 | 1 |
| After learning from that run | 8 | 8 | 13 | 3 | 0 | 0 |

The memory learned three things from the first run, and the engines verified each one:

- **6 of the 7 unexplained reports were one gap.** They group by a primary key and select the table's other columns bare. SQLite and Postgres accept that; DuckDB rejects it. A new rule wraps those columns in `any_value()`, but only when the table is grouped by its whole primary key. When it is not, SQLite returns the value from the row that holds the `MAX()`, and the rule stays silent.
- **The 7th was rule order.** `CAST(julianday(a) - julianday(b) AS INTEGER)` needs the julianday rewrite first and then the truncating cast. Rules now apply bottom-up and retype what they rewrite. Its rows still differed, because SQLite returns a DATETIME as the text it stored. That became a learned trap, `T-DATETIME-TEXT`, through `querymem learn`.
- **The broken report** was QueryMem's own bug: it typed `EXTRACT(EPOCH ...) / 86400` without the source dialect and truncated the result. It now types in the source dialect.

Chinook's numbers did not change. Both runs are committed: `workload/sakila/report.*.first-run.json` and `report.*.json`.

### Breadth: 8,000 queries written by other people

[Spider](https://yale-lily.github.io/spider) is a public text-to-SQL benchmark: SQLite queries written by people, with a question each, on 160 databases (CC BY-SA 4.0). `workload/spider/prepare.py` downloads it once, checks its SHA-256, and writes one workload per database. Spider ships SQLite only, so the DuckDB side is a migration we chose: each column's type comes from the values it holds (BIGINT, DOUBLE, or VARCHAR), with no keys, because Spider's data does not always satisfy them.

The dev split (20 databases) is where the gaps showed. The train split (134 other databases) ran once, untuned, as the held-out measure:

| Spider (Linux) | Queries | Plain: rows differ | Plain: fails | Fixed | Explained | Unexplained | Broken |
|---|---:|---:|---:|---:|---:|---:|---:|
| dev, before the changes below | 1,034 | 32 | 347 | 53 | 92 | 234 | 1 |
| dev, after | 1,034 | 10 | 347 | 326 | 16 | 15 | 2 |
| train, held out, first run | 6,626 | 48 | 2,150 | 1,976 | 74 | 148 | 2 |
| train, after learning from that run | 6,626 | 48 | 2,150 | 1,976 | 139 | 83 | 0 |

What the dev split taught it, each verified by `querymem seed` on both engines:

- **`R-DQ-STRING`.** SQLite reads `"Paris"` as a string when no column has that name. DuckDB reads a column and fails. Used 1,472 times on train.
- **`R-GROUP-BY-PK` follows join keys.** `GROUP BY o.cid` with `o.cid = c.id` groups `c` by its key, so `c.name` has one value per group.
- **`R-BARE-MINMAX`.** With exactly one `max()` or `min()`, SQLite takes the other bare columns from that row. The rule rewrites them to `arg_max()`/`arg_min()`.
- **`R-TEXT-VS-NUMBER` and `R-AVG-TEXT`.** SQLite compares a TEXT column with a number as text, and averages numbers stored as text.
- **`G-BARE-COLUMN`.** A bare column that no key and no single max/min determines comes from an arbitrary row in SQLite. No rewrite can match it, so it is a gate.
- **Ties are not mismatches.** Under `ORDER BY ... LIMIT`, two engines may keep different tied rows, and SQL allows both. QueryMem now reruns the query on the source engine without LIMIT and with the sort keys, and accepts the target's rows only if they are a valid answer. 139 train queries counted as the same this way in the latest run.
- **Floats one unit apart in the last digit are equal.** Rounding each to 15 digits had split them.

What the train run taught it, after the held-out numbers were published (`report.train.first-run.json` keeps them):

- **`G-MIXED-COLUMN`.** Spider columns declared as numbers often also hold text, such as `''`, so the DuckDB column is VARCHAR. QueryMem now reads the target schema the workload ships and flags number operations on such a column. It is a gate: cleaning the data is a decision for a person.
- **`T-NESTED-LIMIT-TIES`.** `ORDER BY ... LIMIT` inside a subquery can keep different tied rows on each engine. Both are valid SQL answers.
- **The tie check covers DISTINCT**, when each output row has one sort value. When a row has several, the order is undefined and there is no verdict.

The two broken dev queries are one shape, a tied `LIMIT 1` inside a subquery, flagged by `T-NESTED-LIMIT-TIES`. QueryMem's SQL there is plain transpile's with qualified names, and which tied row DuckDB keeps changes between runs.

What is left after learning, 83 train queries: 25 bare GROUP BY columns in shapes `G-BARE-COLUMN` does not match yet, about 35 TEXT columns compared with or cast to numbers where some value is not a number, and 19 that run and return different rows. 6 train databases (371 queries) did not load: sqlglot rejects DDL that SQLite accepts. The first run's 2 broken queries used `DISTINCT ... ORDER BY` a column they do not select. The DISTINCT tie check now verifies the `store_product` one. The `soccer_1` one orders players by a rating each has several of, so its order is undefined, and it lands as unexplained or as a lucky match depending on the run. The full reports, every query with its bucket and both SQL texts, are `workload/spider/report.dev.json`, `report.train.first-run.json`, and `report.train.json`.

## When a rule turns out wrong

`R-LIKE-ILIKE` passes all its seed tests, but it is only right for ASCII: SQLite `LIKE` folds ASCII case only, while DuckDB `ILIKE` folds every letter. `querymem demo` runs the steps below. Each one is also a command:

1. **`counterexample R-LIKE-ILIKE "SELECT 'É' LIKE 'é'"`** adds a test the rule must pass.
2. **`audit R-LIKE-ILIKE`** re-runs every test. The new one fails, so the rule is quarantined, and every conversion that used it is re-checked without it. Each re-check `REVISES` the old conversion.
3. **`impact R-LIKE-ILIKE`** shows the blast radius: 4 reports used the rule, and 3 now return wrong rows.
4. **`propose-rule R-LIKE-ASCII-FOLD --replaces R-LIKE-ILIKE --match "{x} LIKE {p}" --rewrite "translate({x}, ...) LIKE translate({p}, ...)"`** proposes a SQL template, not code. It is verified on every test of the old rule, the counterexample included. Then it deprecates the old rule and re-checks the 3 reports: `PASS -> MISMATCH -> PASS`.

A wrong proposal, such as plain `{x} ILIKE {p}` again, is rejected and never applied. Nothing here is simulated. The counterexample is a real engine difference, and the conversions are the ones `eval` recorded.

## When nothing explains a mismatch

`eval` puts a report in `silent_drift_unexplained` when the engines disagree and no rule or trap covers it. The agent, or a person, proposes a trap with a minimal repro and a matcher, and `learn` checks it on the engines:

```bash
uv run querymem learn T-MOD-FRACTION --matcher node:Mod \
  --repro "SELECT 10 % 3.5, -7.5 % 2" \
  --summary "SQLite % casts both operands to integers; DuckDB keeps the fraction."
```

The trap is `confirmed` only if the repro mismatches on two runs and the matcher fires on it. With `--query`, the matcher must also fire on that report, and the trap links to it with `LEARNED_FROM`. On the next `eval` the report moves to `explained`. A proposal that fails a check is kept as `unconfirmed`, with the reasons.

## The videos

- **The 1:59 demo** on the [overview page](https://xuechunhhh.github.io/querymem-relate/) has three parts:
  - the problem, in plain words
  - one real report followed through the Relate graph
  - a live recording of "Break a rule" in the playground

  Every name and number in it comes from the repo. Captions are burned in, and there is an `.srt` file. The voice is a local [Kokoro](https://github.com/thewh1teagle/kokoro-onnx) model (Apache-2.0).
- **The animation at the top** of the README is the "How it works" part of the demo, cut from `docs/media/querymem-demo.mp4` with ffmpeg.

To render the demo, install cairo, pango, pkg-config, and ffmpeg (macOS: `brew install cairo pango pkgconf ffmpeg`), then run:

```bash
uv run --no-project --with kokoro-onnx --with soundfile python video/narration.py presentation
uv run --no-project --with kokoro-onnx --with soundfile python video/narration.py playground
uv run --with manim manim -qh --media_dir video/media video/presentation.py PresentationMain
uv run --with manim manim -qh --media_dir video/media video/presentation.py EndCard
node video/record_playground.mjs        # records the live playground in Chromium
uv run --no-project python video/assemble.py
uv run --with manim manim -qh --media_dir video/media video/quarantine.py Quarantine   # the README animation
```

## Website

Two pages, published from `docs/` to GitHub Pages on every push to main. Both run in the browser with nothing to install.

- **[Overview](https://xuechunhhh.github.io/querymem-relate/)**:
  - one report run live three ways
  - the 1:59 video
  - **For judges**: each judging criterion, with where to look and how long it takes
  - **How it uses Relate**: the graph model and the blast-radius query
  - **Results**: every workload, with links to its report
  - **Run it yourself**: terminal commands and the MCP setup
  - **Explore the graph**: every rule, trap, and gate with its tests and runs, in three states: committed, after the counterexample and audit, and after the verified replacement
- **[Playground](https://xuechunhhh.github.io/querymem-relate/play.html)**:
  - **Try your own query**: run it on SQLite and DuckDB.
  - **Break a rule**: audit a rule in the Relate graph and see every Cypher write.
  - **Ask the graph**: plain questions, each answered by one Cypher query.

The graph runs on Relate WASM. SQLite and the QueryMem converter run in Pyodide, and DuckDB runs in duckdb-wasm. To open the site locally:

```bash
python3 -m http.server -d docs --bind 127.0.0.1 8000   # from the repo root, then open http://127.0.0.1:8000
```

`uv run querymem export-web` regenerates `docs/graph.json` and the playground's files from the store.

## Use it from a coding agent

`querymem mcp` is a stdio MCP server, with no listening socket. By default its tools are read-only:

| Tool | What it returns |
|---|---|
| `check(sql, source, setup_sql)` | The verdict, the DuckDB SQL, every rule, trap, and gate with its evidence, and both engines' rows |
| `why(id)` | Every test and engine run behind a rule, trap, or gate |
| `impact(rule)` | Every report that used the rule, with its verdict history |
| `results()` | The measured Chinook results |

```bash
uv sync --extra mcp
claude mcp add querymem -- uv run --extra mcp querymem mcp
```

With `--write`, the agent can also teach the memory. It works on its own copy of the store, because `--write` refuses the committed one:

| Tool | What it does |
|---|---|
| `learn(trap, matcher, repro, summary, query)` | Records a trap for a mismatch nothing explains. Confirmed only if the engines disagree on the repro twice and the matcher fires on it |
| `counterexample(rule, sql)` then `audit(rule)` | Adds a test a rule must pass, re-runs all its tests, and quarantines it if one fails |
| `propose_rule(rule, match, rewrite, replaces)` | Proposes a SQL template rule. Trusted only if it passes every test of the rule it replaces |

```bash
cp data/querymem.rl work.rl
claude mcp add querymem-learn -- uv run --extra mcp querymem --store work.rl mcp --write
```

The agent can propose anything, but only what the engines confirm is trusted. A rejected proposal is recorded with its failing runs.

## How it uses Relate

- **Mode:** single file, `data/querymem.rl`.
- **Why this mode:** the graph is a build artifact of verification. One file commits to git and ships with the repo, so a judge can inspect it with no setup. `check`, `why`, and `impact` open it read-only. `seed` rebuilds it from scratch, so a rerun after a DuckDB or sqlglot upgrade shows exactly which proofs changed. The demo works on a temp copy.
- **What the graph models:**

```
(:Rule|:Trap|:Gate {id, summary, status})-[:FROM|TO]->(:Dialect)
(:Test {sql, setup})-[:CHECKS]->(:Rule|:Trap|:Gate)
(:Run {kind, verdict, source_result, target_result, engines})-[:OF]->(:Test)
(:Rule)-[:WARNS]->(:Trap)
(:Rule {origin: 'proposed', match_template, rewrite_template})
(:Rule)-[:DEPRECATED_BY]->(:Rule)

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

Trust comes only from `Run` nodes, never from the author:

- **A rule is `trusted`** when it applies to and passes every one of its tests, and the converter without it fails at least one. Otherwise it is `redundant` (the converter already gets every case right) or `rejected` (a rewrite fails).
- **A trap is `confirmed`** when it fires on its tests and the engines really disagree.
- **A gate is `confirmed`** when it fires on its tests and DuckDB rejects the plain transpile.
- **Matching is structural.** Gates and traps match the parsed query, never raw text, so a column named `serial` is not a SERIAL column.

## For judges

| Criterion | Where to look |
|---|---|
| Relate and connected context (30) | [How it uses Relate](#how-it-uses-relate). The blast radius is one traversal, through `USED`, `CONVERTS`, `HAS`, and `REVISES*1..`. In the [playground](https://xuechunhhh.github.io/querymem-relate/play.html), "Break a rule" writes the test, runs, quarantine, and re-checks into Relate WASM, and shows each Cypher statement. You can also run `uv run querymem why R-LIKE-ILIKE`. |
| Functionality (25) | The [playground](https://xuechunhhh.github.io/querymem-relate/play.html), `uv run querymem demo`, `uv run querymem try`, and `uv run pytest` (120 tests). CI runs the full Chinook and Sakila evals and the demo. |
| Usefulness (20) | [Results on a real workload](#results-on-a-real-workload), including the [held-out Sakila run](#held-out-a-database-it-had-never-seen). The MCP tools let an agent check its own migrated SQL and teach the memory. |
| Documentation (15) | The [README](../README.md), this guide, the [1:59 video](https://xuechunhhh.github.io/querymem-relate/), [check reference](reference.md), [Postgres pair](postgres.md), and `workload/*/prepare.py` |
| Creativity (10) | Trust as a graph of engine runs, with counterexamples, quarantine, and verified replacement, instead of a static rule list |

## More

- **Check a query yourself:**

  ```bash
  uv run querymem check "SELECT customer, qty / boxes FROM orders WHERE customer LIKE 'él%'" --setup examples/orders.sql
  ```

  The output fields, exit codes, limits, and comparison rules are in [docs/reference.md](reference.md).
- **Postgres to DuckDB** needs `uv sync --extra postgres`. pgserver ships PostgreSQL 16.2, so there is no Docker. Sandbox details are in [docs/postgres.md](postgres.md).
- **Limits.**
  - Two pairs only, both into DuckDB.
  - The knowledge is hand-written, then verified: 12 rules, 8 traps, and 8 gates. Spider shows where it stops: columns that mix numbers and text need a data decision, which no query rewrite can make.
  - A reseed drops proposed rules and counterexamples.
  - "Explained" is a correlation, checked by hand for the published numbers.

## Where the data lives

`data/querymem.rl`, committed to this repo. It is built in CI on Linux (the manual `build-artifacts` job), together with the eval reports, `docs/graph.json`, the playground's files, and `assets/demo.svg`, so every published number comes from one run. It holds the seeded knowledge for every pair and the Chinook conversions for both pairs. To rebuild it, run `uv run querymem seed`, then `uv run querymem eval workload/chinook` and `uv run querymem eval workload/chinook --from postgres`. If a local run changed it, `git checkout data/querymem.rl` restores it.
