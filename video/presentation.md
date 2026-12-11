# Presentation video (1:59), as built

Three parts: a fast plain-language opening, one real report followed through the Relate graph (Manim, 3Blue1Brown style), and a live recording of the playground's Break a rule. Times are from `video/presentation-full.srt` (the cut plays at 1.08x); every number and name comes from the repo, and the render refuses to run if the narration disagrees with the reports. Build steps: README, The videos.


## Section labels

A label in the top-left corner names each part: 1 The problem, 2 Our solution, 3 How it works, 4 Results, 5 Try it yourself. It changes at each part without adding time; the playground recording gets the same label as an overlay.

## 0. Cover

The first second is the YouTube cover (`video/thumbnail.py`), so the video's first frame is the cover.

## 1. The problem

| Time | Voice | Screen |
|---|---|---|
| 0:01 | "Every company runs on reports." | Three words punch in: Sales. Customers. Revenue. |
| 0:03 | "Behind every report is a database query, written in SQL." | A report card flips over to show its SQL. |
| 0:07 | "Teams move them to faster databases, and AI agents rewrite them in minutes." | Queries move from SQLite to DuckDB; a counter runs to 1,000, rewritten by an AI agent. |
| 0:12 | "Here's the catch: the query still runs. No error. No warning. A different answer." | `LIKE 'g%'`: SQLite 7 customers, DuckDB 0, boxed in red. |
| 0:16 | "On a real test database, plain translation got 13 of 60 reports wrong. Silently." | 60 dots; 13 turn red. |
| 0:22 | "So how do you trust an agent's rewrite?" | A question mark. |

## 2. One rule, its proof, and the reports that used it

Every card says what it is in plain words ("rule", "proof", "report"); its Relate label sits small underneath.

| Time | Voice | Screen |
|---|---|---|
| 0:25 | "Meet QueryMem: memory for coding agents, kept in one small Relate graph file." | The file `querymem.rl`: Relate graph database, embedded, one file, its size and node count read from the store. |
| 0:30 | "QueryMem fixes each query with rules. Here's one: on DuckDB, write LIKE as ILIKE." | One card: rule, `LIKE → ILIKE` (`:Rule R-LIKE-ILIKE`). |
| 0:36 | "A rule isn't trusted because someone wrote it. It's tested on both databases, and the results are saved as proof." | Proof cards (✓ SQLite ✓ DuckDB; `:Test`, `:Run`) point to the rule. |
| 0:43 | "Each report it converts records the rule it used. Four reports used this one." | Four report cards (`:Query`), each with an arrow to the rule: "each records the rule it used (:USED)". |
| 0:48 | "Then a case the rule gets wrong: a capital E with an accent. The rule is taken out of use." | A red "new proof" card, `'É' LIKE 'é'`, SQLite false, DuckDB true; the rule turns red, "out of use". |
| 0:54 | "Which reports depended on it? Each points to its rule, so one graph query finds all four, in under a millisecond." | The Cypher query, small; the four arrows flash; "one graph query · 4 reports · the measured time on Relate". |
| 1:01 | "Each is checked again. Three now give wrong answers." | Three report cards turn red, "✗ wrong rows"; one stays green; "old answers kept (:REVISES)". |
| 1:04 | "A replacement must pass every old test, and the new one. It does, and the three reports are right again." | The replacement rule (`R-LIKE-ASCII-FOLD`, fold A-Z, then LIKE); every proof and report arrow moves to it; all cards turn green. |
| 1:10 | "On 6,626 held-out queries by other people, it fixes 1,976 of the 2,198 plain translation gets wrong." | Spider's held-out split, first run (from `report.train.first-run.json`): 1,976 fixed, 74 explained, 2 broken, of 2,198 that plain transpile gets wrong; below it, Chinook: 60 reports, 10 fixed, 0 broken. |

## 3. The playground, live

| Time | Voice | Screen |
|---|---|---|
| 1:22 | "Try it yourself in the playground. Pick a rule, write a test it must pass, and press Audit the rule." | Live recording of play.html: pick R-LIKE-ILIKE, type `SELECT 'É' LIKE 'é'`, press Audit the rule. |
| 1:27 | "Your test runs on SQLite and DuckDB, right in the browser. They disagree, so QueryMem quarantines the rule." | The verdict: broken, SQLite vs DuckDB. |
| 1:35 | "Then one traversal in Relate finds every report that used it. Three of four now return wrong rows." | The traversal with its time, then the blast radius: 3 of 4 MISMATCH. |
| 1:42 | "Every change Relate stored is listed, as Cypher." | The 11 Cypher statements Relate stored. |

## End

| Time | Voice | Screen |
|---|---|---|
| 1:45 | "It isn't a mock-up. It runs the same graph functions as the command line, on Relate in your browser, and a test checks both give the same result." | Drawn like the graph section: playground and command line cards point to "same graph functions", which points to Relate; "✓ a test checks both give the same result". |
| 1:54 | "QueryMem on Relate. Memory your agent can check." | End card with the site address. |

## Production

- Voice: local Kokoro `am_michael`; spoken overrides where a caption would be misread ("Query Mem", "eye-like").
- Captions: burned in and in the SRT (the site's caption track is off by default, so it does not cover them); checked against a speech-to-text transcript of the final audio.
- The playground part is recorded from the deployed site by `video/record_playground.mjs`.
