# Presentation cut, about 90 seconds (draft for review)

Two registers. Part 1 is fast and plain, for someone who knows nothing about SQL: short lines, one
big idea per screen, kinetic type on black. Parts 2 and 3 slow down into the 3Blue1Brown style: one
graph, things drawn and recoloured, with time to read.

Every number and name comes from the repo: the Chinook reports, the `querymem demo` run, and the
playground.

## Part 1: the problem (0:00 to 0:30, fast)

| Time | Voice | Screen |
|---|---|---|
| 0:00 | "Every company runs on reports. Sales. Customers. Revenue." | Three words punch in, one per beat. |
| 0:05 | "Behind every report is a database query, written in SQL." | A report card flips over to show its SQL. |
| 0:09 | "Companies keep moving those queries to faster databases. And now AI agents rewrite them for us. In minutes." | A stack of queries flies from a box labelled SQLite to one labelled DuckDB (names only, no logos). A counter spins: 1, 10, 1,000. |
| 0:16 | "Here's the catch." | Hard cut to black, one word. |
| 0:18 | "The query still runs. No error. No warning. And it gives a different answer." | The real one: `LIKE 'g%'`. SQLite 7 customers, DuckDB 0. The 0 is boxed in red. |
| 0:24 | "On a real test database, plain translation returned wrong rows for 13 of 60 reports. Silently." | 60 dots; 13 turn red. |
| 0:28 | "So how do you trust an agent's rewrite?" | A question mark, held. |

## Part 2: QueryMem (0:30 to 1:20, 3Blue1Brown pace)

| Time | Voice | Screen |
|---|---|---|
| 0:30 | "Meet QueryMem: memory for coding agents, stored as a graph in Relate." | The title writes in, then shrinks into a node. |
| 0:35 | "When QueryMem learns a fix, like rewriting LIKE as ILIKE, it does not just remember it. It proves it: tests that run on both databases, linked to the rule." | The rule node, with tests drawn in on the left, each with a green check. |
| 0:45 | "Every conversion it makes links back to the rules it used." | Four report nodes drawn in on the right, connected. |
| 0:50 | "Now one accented letter breaks the rule. QueryMem quarantines it." | The É test appears; the rule turns red. |
| 0:56 | "Which reports relied on it? One graph traversal answers that. Three of four." | Red pulses run along the edges; 3 reports turn red. The Cypher line writes in. |
| 1:04 | "A fix must pass every test the old rule had, the counterexample included. Then the three reports are checked again, and they match." | The new rule takes over the edges; the reports turn green, with their history: PASS, MISMATCH, PASS. |
| 1:14 | "Across 60 reports: 10 fixed, 5 explained, none broken." | Three numbers count up. |

## Part 3: try it (1:20 to 1:30)

| Time | Voice | Screen |
|---|---|---|
| 1:20 | "Try it in your browser. Pick a query, change one value, run it on both engines. Nothing to install." | A screenshot of the playground: the three result columns, 8, 0, 8. |
| 1:26 | "QueryMem on Relate. Memory your agent can check." | End card with the repo link. |

## Production notes

- Voice: the same local Kokoro voice, a little faster in Part 1 (speed 1.15) than in Part 2 (1.0).
- No music, so there is no licence question. A soft click on each Part 1 cut is optional.
- Part 2 reuses the current scene code, shortened.
- Captions burned in, plus an `.srt` file.
