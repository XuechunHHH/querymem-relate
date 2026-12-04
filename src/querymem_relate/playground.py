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


# ---- Break a rule yourself (LLD-11) ------------------------------------------------------------


class _Logged(GraphConn):
    """Records every statement that writes to the graph, so the page can show what Relate stored."""

    WRITES = ("CREATE", "SET ", "MERGE", "DELETE")

    def __init__(self, inner: GraphConn):
        self._inner, self.writes = inner, []

    def execute(self, query: str, params: dict | None = None):
        if any(w in query for w in self.WRITES):
            self.writes.append({"cypher": " ".join(query.split()), "params": {k: v for k, v in (params or {}).items() if isinstance(v, (str, int, float)) and len(str(v)) < 120}})
        return self._inner.execute(query, params)


def _find_rule(conn: GraphConn, pair, rule_id: str):
    from querymem_relate.knowledge.template import template_rule

    for r in pair.rules:
        if r.id == rule_id:
            return r
    for r in graph.proposed_rules(conn, pair.source, pair.target):
        if r["id"] == rule_id:
            return template_rule(r["id"], r["summary"], r["match"], r["rewrite"], pair.source, pair.target, [])
    return None


async def _verdict(src_sql: str, tgt_sql: str, run_source, run_target, order_keys, strict) -> dict:
    try:
        src = [tuple(r) for r in run_source(src_sql)]
    except Exception as e:  # noqa: BLE001
        return {"verdict": "SOURCE_ERROR", "error": str(e).splitlines()[0]}
    try:
        tgt = [tuple(from_js(c) for c in row) for row in await run_target(tgt_sql)]
    except Exception as e:  # noqa: BLE001
        return {"verdict": "TARGET_ERROR", "source": src, "error": str(e).splitlines()[0]}
    same = rows_match(src, tgt, order_keys=order_keys, strict=strict)
    return {"verdict": "PASS" if same else "MISMATCH", "source": src, "target": tgt}


async def break_rule(rule_id: str, sql: str, ddl: str, conn: GraphConn, run_source, run_target, engines: str, at: str,
                     pair_name: str = "sqlite->duckdb") -> dict:
    """What `querymem counterexample` then `querymem audit` do, in the page: add the test, run it with
    only this rule, and if the engines disagree, quarantine the rule and re-check every report that
    used it, recording each re-check as a Conversion that REVISES the old one. Uses the same graph
    functions as the CLI, on the Relate graph in the page. The rule's earlier tests are not re-run
    here: their runs are already in the graph."""
    import uuid

    pair = PAIRS[pair_name]
    log = _Logged(conn)
    rule = _find_rule(log, pair, rule_id)
    if rule is None:
        return {"error": f"No {pair.name} rule named {rule_id}."}
    try:
        conv = convert(sql, pair, ddl, rules=[rule])  # the Chinook schema, so a test can read its tables
    except sqlglot.errors.SqlglotError as e:
        return {"error": f"The test does not parse as SQLite: {str(e).splitlines()[0]}"}
    fired = rule.id in conv.rules
    d = await _verdict(sql, conv.target_sql, run_source, run_target, conv.order_keys, pair.strict_types)
    if d["verdict"] == "SOURCE_ERROR":
        return {"error": f"SQLite rejected the test, so there is nothing to compare: {d['error']}"}
    test_id = f"{rule_id}#yours-{uuid.uuid4().hex[:6]}"
    graph.add_test(log, rule_id, test_id, sql, "", conv.target_sql, origin="counterexample")
    graph.add_run(log, test_id, "audit", d["verdict"], d.get("source"), d.get("target"), engines, at)
    out = {"rule": rule_id, "test": test_id, "fired": fired, "target_sql": conv.target_sql, "verdict": d["verdict"],
           "source": jsonable([[_display(c) for c in r] for r in d.get("source", [])]),
           "target": jsonable([[_display(c) for c in r] for r in d.get("target", [])]) if "target" in d else d.get("error"),
           "status": "trusted", "rechecked": []}
    if d["verdict"] == "PASS":
        out["writes"] = log.writes
        return out
    import time

    t0 = time.perf_counter()
    users = [u for u in graph.current_users(log, rule_id) if u["pair"] == pair.name]
    out["traversal"] = {
        "cypher": "MATCH (:Rule {id: $id})<-[:USED]-(c:Conversion {status: 'current'})-[:CONVERTS]->(q:Query)<-[:HAS]-(w:Workload)",
        "ms": round((time.perf_counter() - t0) * 1000, 2), "rows": len(users),
    }
    graph.set_status(log, rule_id, "quarantined")
    out["status"] = "quarantined"
    status = graph.statuses(log, pair.source, pair.target)
    rules = trusted_rules(log, pair)
    for u in users:
        c2 = convert(u["sql"], pair, ddl, rules=rules, traps=known_traps(log, pair))
        r2 = await _verdict(u["sql"], c2.target_sql, run_source, run_target, c2.order_keys, pair.strict_types)
        hits = [t for t in c2.traps + c2.gates if status.get(t) == "confirmed"]
        new_id = f"{u['query_id']}@{at}#{uuid.uuid4().hex[:8]}"
        graph.add_conversion(log, new_id, u["query_id"], pair.name, c2.target_sql, r2["verdict"], "rechecked", at, c2.rules, hits,
                             {"verdict": r2["verdict"], "engines": engines})
        graph.revise(log, u["conversion"], new_id)
        out["rechecked"].append({"query": u["query"], "before": u["verdict"], "after": r2["verdict"], "rules": c2.rules})
    out["writes"] = log.writes
    return out
