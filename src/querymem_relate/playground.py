"""The browser playground's logic, run in Pyodide (LLD-11). Pure Python: no engine, no Relate binding.

The page gives it three things: a `run_graph(cypher, params)` backed by Relate WASM, a `run_source`
backed by Pyodide's sqlite3, and an async `run_target` backed by duckdb-wasm. It converts the query
with the rules trusted in the selected graph state, runs it three ways, and returns the same verdict
`querymem check` would.
"""

from __future__ import annotations

import datetime
import decimal
from typing import Any, Awaitable, Callable

import sqlglot

from querymem_relate import graph
from querymem_relate.convert import convert
from querymem_relate.differential import jsonable, rows_match
from querymem_relate.knowledge import PAIRS
from querymem_relate.rules import known_traps, trusted_rules

MAX_ROWS = 20


class GraphConn:
    """The part of a Relate connection that graph.* uses, answered by Relate WASM in the page."""

    def __init__(self, run: Callable[[str, dict], list[dict]]):
        self._run = run

    def execute(self, query: str, params: dict | None = None) -> "_Rows":
        return _Rows(self._run(query, params or {}))


class _Rows(list):
    def data(self) -> list[dict]:
        return list(self)


def duckdb_setup(setup: str, source: str = "sqlite") -> list[str]:
    """The fixture for DuckDB, as engines.executors loads it: the sqlglot transpile, one per statement."""
    return [s for s in sqlglot.transpile(setup, read=source, write="duckdb") if s.strip()]


def from_js(v: Any) -> Any:
    """duckdb-wasm values arrive tagged where JSON would lose the type: {"t": "decimal", "v": "1.98"}."""
    if isinstance(v, dict) and "t" in v:
        t, s = v["t"], v["v"]
        if t == "decimal":
            return decimal.Decimal(s)
        if t == "int":
            return int(s)
        if t == "timestamp":
            return datetime.datetime.fromisoformat(s)
        if t == "date":
            return datetime.date.fromisoformat(s)
        return s
    return v


def _display(c: Any) -> Any:
    """A cell as plain JSON for the page: exact numbers and dates as text."""
    if isinstance(c, decimal.Decimal):
        return str(c)
    if isinstance(c, (datetime.date, datetime.datetime)):
        return c.isoformat(sep=" ") if isinstance(c, datetime.datetime) else c.isoformat()
    if isinstance(c, bytes):
        return c.hex()
    return c


async def check(sql: str, ddl: str, conn: GraphConn, run_source: Callable[[str], list[tuple]],
                run_target: Callable[[str], Awaitable[list[list]]], pair_name: str = "sqlite->duckdb") -> dict:
    pair = PAIRS[pair_name]
    status = graph.statuses(conn, pair.source, pair.target)
    try:
        conv = convert(sql, pair, ddl, rules=trusted_rules(conn, pair), traps=known_traps(conn, pair))
    except sqlglot.errors.SqlglotError as e:
        return {"verdict": "error", "error": f"The query does not parse as SQLite: {str(e).splitlines()[0]}"}
    traps = [t for t in conv.traps if status.get(t) == "confirmed"]
    gates = [g for g in conv.gates if status.get(g) == "confirmed"]

    async def target(q: str) -> dict:
        try:
            return {"rows": [tuple(from_js(c) for c in row) for row in await run_target(q)]}
        except Exception as e:  # noqa: BLE001 - the engine's own message is the answer
            return {"error": str(e).splitlines()[0]}

    try:
        src = {"rows": [tuple(r) for r in run_source(sql)]}
    except Exception as e:  # noqa: BLE001
        src = {"error": str(e).splitlines()[0]}
    plain, ours = await target(conv.naive_sql), await target(conv.target_sql)

    def same(side: dict) -> bool | None:
        if "error" in src:
            return None
        return "rows" in side and rows_match(src["rows"], side["rows"], order_keys=conv.order_keys, strict=pair.strict_types)

    matched = same(ours)
    if gates:
        verdict = "block"
    elif matched is None:
        verdict = "unverified"
    elif not matched:
        verdict = "mismatch"
    elif traps:
        verdict = "warn"
    elif conv.rules:
        verdict = "rewrite"
    else:
        verdict = "safe"

    def show(side: dict) -> dict:
        if "error" in side:
            return {"error": side["error"]}
        return {"rows": jsonable([[_display(c) for c in r] for r in side["rows"][:MAX_ROWS]]), "count": len(side["rows"])}

    return {
        "verdict": verdict,
        "rules": conv.rules,
        "traps": traps,
        "gates": gates,
        "plain_sql": conv.naive_sql,
        "target_sql": conv.target_sql,
        "source": show(src),
        "plain": {**show(plain), "same": same(plain)},
        "querymem": {**show(ours), "same": matched},
    }
