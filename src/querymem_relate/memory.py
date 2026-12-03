"""Counterexamples, audits, and the quarantine blast radius (LLD-04).

A counterexample is a test a user or an agent adds to a rule after the seed. An audit re-runs a
rule's tests on the current engines. If the rewrite fails any of them, the rule is quarantined:
check and eval stop applying it, and every current conversion that used it is re-checked without
it. The new conversion REVISES the old one, so `impact` can walk from the rule to what changed.
"""

from __future__ import annotations

import datetime
import uuid
from pathlib import Path

from querymem_relate import engines, graph, workload
from querymem_relate.convert import convert
from querymem_relate.differential import PASS, differential_check
from querymem_relate.knowledge import PAIRS, Pair, Rule, Test
from querymem_relate.seed import _diff


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def find_rule(rule_id: str) -> tuple[Pair, Rule] | None:
    for pair in PAIRS.values():
        for rule in pair.rules:
            if rule.id == rule_id:
                return pair, rule
    return None


def add_counterexample(store: Path, rule_id: str, sql: str, setup: str = "") -> dict:
    """Record a test the rule must pass. It does not change the rule's status: audit does."""
    pair, rule = find_rule(rule_id)
    conn = graph.connect(store)
    n = len(graph.tests_of(conn, rule_id, origin="counterexample"))
    tid = f"{rule_id}#counterexample{n}"
    target_sql = convert(sql, pair, setup, rules=[rule]).target_sql
    graph.add_test(conn, rule_id, tid, sql, setup, target_sql, origin="counterexample")
    conn.close()
    return {"rule": rule_id, "test": tid, "sql": sql, "target_sql": target_sql}


def audit(store: Path, rule_id: str) -> dict:
    """Re-run every test of the rule. Quarantine it if the rewrite fails one, then re-check the
    conversions that used it."""
    pair, rule = find_rule(rule_id)
    conn = graph.connect(store)
    versions = engines.engine_versions(pair.source, pair.target)
    at = _now()
    tests = [Test(t.sql, t.setup) for t in rule.tests] + [Test(t["sql"], t["setup"]) for t in graph.tests_of(conn, rule_id, "counterexample")]
    ids = [f"{rule_id}#{i}" for i in range(len(rule.tests))] + [t["id"] for t in graph.tests_of(conn, rule_id, "counterexample")]
    failures = []
    for tid, t in zip(ids, tests, strict=True):
        d = _diff(pair, t, convert(t.sql, pair, t.setup, rules=[rule]).target_sql)
        graph.add_run(conn, tid, "audit", d.verdict, d.source, d.target, versions, at)
        if d.verdict != PASS:
            failures.append({"test": tid, "sql": t.sql, "verdict": d.verdict, "source": d.source, "target": d.target})
    report = {"rule": rule_id, "tests": len(tests), "failures": failures, "status": None, "rechecked": []}
    if not failures:
        conn.close()
        report["status"] = "trusted"
        return report

    # Find every workload fixture before changing anything, so a missing file never leaves the
    # rule quarantined with nothing re-checked.
    users = graph.current_users(conn, rule_id)
    setups: dict[str, Path] = {}
    for u in users:
        f = workload.resolve_path(u["path"], store) / f"chinook.{workload.SUFFIX[pair.source]}.sql"
        if not f.is_file():
            conn.close()
            raise FileNotFoundError(f"workload fixture {f} not found")
        setups[u["path"]] = f

    graph.set_status(conn, rule_id, "quarantined")
    report["status"] = "quarantined"
    status = graph.statuses(conn, pair.source, pair.target)
    trusted = [r for r in pair.rules if status.get(r.id) == "trusted"]
    by_workload: dict[str, list[dict]] = {}
    for u in users:
        by_workload.setdefault(u["path"], []).append(u)
    for path, items in by_workload.items():
        setup = setups[path].read_text()
        ddl = workload.ddl_only(setup, pair.source)
        budget = engines.CHECK_TIMEOUT_S * (len(items) + 1)
        with engines.executors(pair.source, pair.target, setup, check_timeout=budget) as (src, tgt):
            for u in items:
                conv = convert(u["sql"], pair, ddl, rules=trusted)
                d = differential_check(src, tgt, u["sql"], conv.target_sql, order_keys=conv.order_keys, strict=pair.strict_types)
                hits = [t for t in conv.traps + conv.gates if status.get(t) == "confirmed"]
                new_id = f"{u['query_id']}@{at}#{uuid.uuid4().hex[:8]}"  # ids must not collide within a second
                graph.add_conversion(
                    conn, new_id, u["query_id"], pair.name, conv.target_sql, d.verdict, "rechecked", at, conv.rules, hits,
                    {"verdict": d.verdict, "source": d.source, "target": d.target, "engines": versions},
                )
                graph.revise(conn, u["conversion"], new_id)
                report["rechecked"].append({"workload": u["workload"], "query": u["query"], "before": u["verdict"], "after": d.verdict})
    conn.close()
    return report


def impact(store: Path, rule_id: str) -> dict:
    conn = graph.connect(store, read_only=True)
    rows = graph.impact(conn, rule_id)
    status = conn.execute("MATCH (r:Rule {id: $id}) RETURN r.status AS s", {"id": rule_id}).data()
    conn.close()
    changed = [r for r in rows if r["after"] is not None and r["after"] != r["before"]]
    return {
        "rule": rule_id,
        "status": status[0]["s"] if status else None,
        "conversions": len(rows),
        "changed_after_recheck": len(changed),
        "affected": rows,
    }
