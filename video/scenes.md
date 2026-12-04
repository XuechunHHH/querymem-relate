# When a trusted rule turns out wrong

## Overview
- **Topic**: proof-carrying memory for SQL migrations, shown on one real rule.
- **Hook**: a rule that passed every test is still wrong for some input. What else did it touch?
- **Audience**: hackathon judges and developers. They know SQL and graphs, not dialect details.
- **Length**: about 75 seconds, captions on screen, no voice needed.
- **Key insight**: because every conversion links to the rules it used, one counterexample finds every affected report, and a replacement is trusted only after it passes every test the old rule had.

## Narrative arc
A rule fixes a real difference between SQLite and DuckDB, and the graph shows the proof. One accented letter breaks it. The graph lights up the reports that relied on it. A verified replacement turns them green again.

All values come from a real `querymem demo` run on the committed store (`demo.run()`), read when the scene renders.

---

## Scene 1: The rule (about 10 s)
- `LastName LIKE 'g%'` written in. SQLite returns 7 customers, DuckDB returns 0.
- The rule `R-LIKE-ILIKE` (teal) transforms `LIKE` into `ILIKE`. DuckDB returns 7.
- Caption: "SQLite LIKE ignores case. DuckDB LIKE does not."
- Manim: `Write`, `TransformMatchingStrings` on the SQL, counters as `Text`.

## Scene 2: The proof (about 12 s)
- The SQL shrinks to the top. The rule becomes a node at the centre.
- Tests appear on the left with `CHECKS` edges drawn in (`Create`), each with green run marks.
- Four reports appear on the right with `USED` edges, all green.
- Caption: "Trusted: it passes every test on both engines. 4 reports use it."

## Scene 3: The counterexample (about 12 s)
- A new test slides in: `SELECT 'É' LIKE 'é'`. SQLite: false. DuckDB ILIKE: true.
- Its run mark turns red. The rule node flashes and turns red: "quarantined".
- Manim: `FadeIn(shift=RIGHT)`, `Indicate`, `Circumscribe`.

## Scene 4: The blast radius (about 15 s)
- Red pulses travel along every `USED` edge (`ShowPassingFlash`).
- Each report is re-checked without the rule: 3 turn red (MISMATCH), `audio_media_types` stays green.
- The Cypher traversal is written at the bottom.
- Caption: "One traversal from the rule: 3 of 4 reports now return wrong rows."

## Scene 5: The replacement (about 15 s)
- A second rule node, `R-LIKE-ASCII-FOLD`, with its template: fold A-Z on both sides, then LIKE.
- Every test of the old rule, the counterexample included, moves its edge to the new rule and turns green.
- The old rule dims, with a dashed `DEPRECATED_BY` arrow.

## Scene 6: Restored (about 10 s)
- Pulses run along the new `USED` edges. The 3 red reports turn green.
- Each report shows its history: PASS → MISMATCH → PASS.
- End card: "QueryMem on Relate. Every rule links to the runs that prove it."

---

## Transitions and motifs
- Objects move and recolour instead of being replaced: the SQL becomes the header, the rule stays at the centre, edges are handed from the old rule to the new one.
- Pulses along edges always mean "the graph is being traversed".

## Colour palette (Manim constants)
- `TEAL`: rules.
- `BLUE_C`: SQLite. `YELLOW`: DuckDB.
- `GREEN`: same rows. `RED`: different rows, quarantined.
- `GREY_B`: edges and labels. Background: Manim's default black.

## Implementation order
One scene class, `Quarantine`, so the motifs carry across. Render low quality while iterating, then 1080p60 for the video and a 720p GIF for the README.
