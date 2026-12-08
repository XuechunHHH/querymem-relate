# Presentation video (1:59), as built

Three parts: a fast plain-language opening, one real report followed through the Relate graph (Manim, 3Blue1Brown style), and a live recording of the playground's Break a rule. Times are from `video/presentation-full.srt` (the cut plays at 1.08x); every number and name comes from the repo, and the render refuses to run if the narration disagrees with the reports. Build steps: README, The videos.


## 1. The problem

| Time | Voice | Screen |
|---|---|---|
| 0:00 | "Every company runs on reports." | Three words punch in: Sales. Customers. Revenue. |
| 0:02 | "Behind every report is a database query, written in SQL." | A report card flips over to show its SQL. |
| 0:06 | "Teams move them to faster databases, and AI agents rewrite them in minutes." | Queries move from SQLite to DuckDB; a counter runs to 1,000, rewritten by an AI agent. |
| 0:11 | "Here's the catch: the query still runs. No error. No warning. A different answer." | `LIKE 'g%'`: SQLite 7 customers, DuckDB 0, boxed in red. |
| 0:15 | "On a real test database, plain translation got 13 of 60 reports wrong. Silently." | 60 dots; 13 turn red. |
| 0:21 | "So how do you trust an agent's rewrite?" | A question mark. |

## 2. One report through the Relate graph

| Time | Voice | Screen |
|---|---|---|
| 0:24 | "Meet QueryMem: memory for coding agents, kept in Relate. One small graph file. No server." | The file `querymem.rl`: Relate graph database, embedded, one file, its size and node count read from the store. |
| 0:30 | "One real report in it: customers whose last name starts with g." | A `:Query` node, customers_last_name_g, `LIKE 'g%'`. |
| 0:34 | "Converting it adds a Conversion node, linked to the report and to the rule it used: LIKE becomes ILIKE." | `:Conversion` (verdict: PASS) with `:CONVERTS` and `:USED` to `:Rule R-LIKE-ILIKE`. |
| 0:41 | "The rule's proof is Test nodes, each with Run nodes on SQLite and DuckDB." | `:Test` nodes with `:CHECKS`, `:Run` nodes with `:OF`. |
| 0:46 | "A new test, a capital E with an accent, fails. The rule is quarantined." | The É test; its run fails; status: quarantined. |
| 0:51 | "Who relied on it? One Cypher query along the USED edges: four reports, in under a millisecond." | The real Cypher; pulses along the edges; four reports; the measured time on Relate. |
| 0:57 | "Each is checked again. A new Conversion revises the old one, so the history stays in the graph. Three now break." | A new `:Conversion` with `:REVISES`; three reports turn red. |
| 1:04 | "A replacement must pass every old test, the counterexample too. It does. The three match again." | `R-LIKE-ASCII-FOLD` with `:DEPRECATED_BY`; edges move to it; the reports match again. |
| 1:10 | "On 6,626 held-out queries by other people, it fixes 1,976 of the 2,198 plain translation gets wrong." | Spider's held-out split, first run (from `report.train.first-run.json`): 1,976 fixed, 74 explained, 2 broken, of 2,198 that plain transpile gets wrong; below it, Chinook: 60 reports, 10 fixed, 0 broken. |

## 3. The playground, live

| Time | Voice | Screen |
|---|---|---|
| 1:21 | "Try it yourself in the playground. Pick a rule, write a test it must pass, and press Audit the rule." | Live recording of play.html: pick R-LIKE-ILIKE, type `SELECT 'É' LIKE 'é'`, press Audit the rule. |
| 1:27 | "Your test runs on SQLite and DuckDB, right in the browser. They disagree, so QueryMem quarantines the rule." | The verdict: broken, SQLite vs DuckDB. |
| 1:35 | "Then one traversal in Relate finds every report that used it. Three of four now return wrong rows." | The traversal with its time, then the blast radius: 3 of 4 MISMATCH. |
| 1:41 | "Every change Relate stored is listed, as Cypher." | The 11 Cypher statements Relate stored. |
| 1:44 | "It isn't a mock-up. It runs the same graph functions as the command line, on Relate in your browser, and a test checks both give the same result." | Callout: It isn't a mock-up. |

## End

| Time | Voice | Screen |
|---|---|---|
| 1:53 | "QueryMem on Relate. Memory your agent can check." | End card with the site address. |

## Production

- Voice: local Kokoro `am_michael`; spoken overrides where a caption would be misread ("Query Mem", "eye-like").
- Captions: burned in and in the SRT; checked against a speech-to-text transcript of the final audio.
- The playground part is recorded from the deployed site by `video/record_playground.mjs`.
