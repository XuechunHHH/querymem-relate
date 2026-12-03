# `check` reference

`check` prints one JSON object with these fields:

- `pair`: the dialect pair, for example `sqlite->duckdb`.
- `verdict`: one of `safe`, `rewrite`, `warn`, `mismatch`, `block`, or `unverified`. `unverified` means nothing was compared: the query failed on the source engine, a check hit a limit, or the last statement changes rows without RETURNING.
- `target_sql`: the DuckDB SQL. `plain_sqlglot_sql` is the plain transpile, for comparison.
- `rules`, `traps`, `gates`: every item that applied, with its run counts.
- `verification`: the raw comparison. `verdict` is `PASS`, `MISMATCH`, `SOURCE_ERROR`, or `TARGET_ERROR`. `source` and `target` hold the rows each engine returned. On `TARGET_ERROR`, `target` holds the DuckDB error message instead. On `unverified`, `error` and `note` replace the rows. `ordered` is true when the query has a top-level ORDER BY. Then the sort columns must come back in the same sequence, and tied rows may come back in any order. When the sort columns are not in the result, whole rows must come back in the same sequence.
- `next`: the follow-up step. On `unverified` it says what to change so that the next check can compare results.

Exit codes:

- 0 on `safe`, `rewrite`, or `warn`.
- 1 on `block`, `mismatch`, or `unverified`.
- 2 on bad input or an engine that cannot run.
- 130 when Ctrl-C stops the command. The output is the `INTERRUPTED` error.

Errors after argument parsing are JSON too: `{"error": {"code", "message", "fix"}}`.

Limits for checked SQL, on every engine, that the SQL cannot turn off:

- **Time.** 10 seconds per statement, and 30 seconds for the whole check (setup plus query, both engines).
- **Statements.** At most 1,000 per check.
- **Result size.** At most 100,000 rows or 64 MB per result. Rows are read one at a time, and the caps are checked after each row. SQLite also caps each string or blob at 64 MB.

A check that hits a limit is `unverified`, with the reason. One case is still a `mismatch`: DuckDB goes over the row cap while the source result fits, so the row counts differ.

Results compare by value. Two engines never return identical Python values, so representation differences are folded, for example `1.0` vs `1.000`, or reordered JSON keys. For Postgres to DuckDB, values must also keep their type, since both engines have these types: bool, date, timestamp, time, interval, uuid, bytes, arrays, and structs or maps. JSON values compare as JSON, so JSON `null` is not SQL NULL. Both sides load an interval with 30-day months, so `interval '1 month'` equals `interval '30 days'`.

A query whose last statement is INSERT, UPDATE, DELETE, or MERGE without RETURNING is `unverified`. DuckDB returns a row count for it, the other engines return no rows, so there is nothing to compare. End the query with a SELECT that reads the changed rows, or add RETURNING.
