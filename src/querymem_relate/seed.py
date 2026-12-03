"""Verify every rule, trap, and gate on the real engines and write the results to the graph."""

from __future__ import annotations

import datetime
from pathlib import Path

from querymem_relate import graph
from querymem_relate.convert import convert, naive
from querymem_relate.differential import MISMATCH, PASS, TARGET_ERROR, differential_check
from querymem_relate.engines import engine_versions, executors
from querymem_relate.knowledge import GATES, RULES, TRAPS, Test


def _diff(test: Test, target_sql: str):
    src, tgt = executors(test.setup)
    return differential_check(src, tgt, test.sql, target_sql, ordered=test.ordered)


def seed(path: Path = graph.DEFAULT_STORE) -> dict:
    conn = graph.reset(path)
    engines = engine_versions()
    at = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    report = {"store": str(path), "engines": engines, "rules": {}, "traps": {}, "gates": {}}

    for trap in TRAPS:
        results = [(t, convert(t.sql, t.setup).target_sql) for t in trap.tests]
        diffs = [_diff(t, sql) for t, sql in results]
        status = "confirmed" if all(d.verdict == MISMATCH for d in diffs) else "unconfirmed"
        graph.add_knowledge(conn, "Trap", trap.id, trap.summary, status)
        for i, ((t, sql), d) in enumerate(zip(results, diffs)):
            graph.add_test(conn, trap.id, f"{trap.id}#{i}", t.sql, t.setup, sql)
            graph.add_run(conn, f"{trap.id}#{i}", "converted", d.verdict, d.source, d.target, engines, at)
        report["traps"][trap.id] = status

    for rule in RULES:
        rows = []
        for t in rule.tests:
            target_sql = convert(t.sql, t.setup, rules=[rule]).target_sql
            rows.append((
                t,
                target_sql,
                _diff(t, target_sql),  # with the rule
                _diff(t, convert(t.sql, t.setup, rules=[]).target_sql),  # same converter, without it
                _diff(t, naive(t.sql)),  # plain sqlglot.transpile, for contrast
            ))
        # trusted: correct on every test and needed on at least one. redundant: correct but the
        # converter already gets it right (a sqlglot upgrade can flip this, so reseed after one).
        if not all(r[2].verdict == PASS for r in rows):
            status = "rejected"
        elif any(r[3].verdict != PASS for r in rows):
            status = "trusted"
        else:
            status = "redundant"
        graph.add_knowledge(conn, "Rule", rule.id, rule.summary, status)
        for i, (t, target_sql, rewritten, without, plain) in enumerate(rows):
            tid = f"{rule.id}#{i}"
            graph.add_test(conn, rule.id, tid, t.sql, t.setup, target_sql)
            graph.add_run(conn, tid, "rewrite", rewritten.verdict, rewritten.source, rewritten.target, engines, at)
            graph.add_run(conn, tid, "without_rule", without.verdict, without.source, without.target, engines, at)
            graph.add_run(conn, tid, "plain_sqlglot", plain.verdict, plain.source, plain.target, engines, at)
        for trap_id in rule.warns:
            graph.link_warns(conn, rule.id, trap_id)
        report["rules"][rule.id] = status

    for gate in GATES:
        diffs = [(t, naive(t.sql), None) for t in gate.tests]
        diffs = [(t, sql, _diff(t, sql)) for t, sql, _ in diffs]
        status = "confirmed" if all(d.verdict == TARGET_ERROR for *_, d in diffs) else "unconfirmed"
        graph.add_knowledge(conn, "Gate", gate.id, gate.summary, status, suggestion=gate.suggestion, keyword=gate.keyword)
        for i, (t, sql, d) in enumerate(diffs):
            graph.add_test(conn, gate.id, f"{gate.id}#{i}", t.sql, t.setup, sql)
            graph.add_run(conn, f"{gate.id}#{i}", "plain_sqlglot", d.verdict, d.source, d.target, engines, at)
        report["gates"][gate.id] = status

    conn.close()
    return report
