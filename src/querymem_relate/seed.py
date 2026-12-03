"""Verify every rule, trap, and gate on the real engines and write the results to the graph."""

from __future__ import annotations

import datetime
from pathlib import Path

from querymem_relate import engines, graph
from querymem_relate.convert import convert, naive
from querymem_relate.differential import MISMATCH, PASS, TARGET_ERROR, differential_check
from querymem_relate.knowledge import PAIRS, Pair, Test


def _diff(pair: Pair, test: Test, target_sql: str):
    src, tgt = engines.executors(pair.source, pair.target, test.setup)
    return differential_check(src, tgt, test.sql, target_sql, ordered=test.ordered)


def seed_pair(conn, pair: Pair, at: str) -> dict:
    versions = engines.engine_versions(pair.source, pair.target)
    report = {"engines": versions, "rules": {}, "traps": {}, "gates": {}}
    graph.add_dialect(conn, pair.source)
    graph.add_dialect(conn, pair.target)
    kw = {"source": pair.source, "target": pair.target}

    for trap in pair.traps:
        results = [(t, convert(t.sql, pair, t.setup).target_sql) for t in trap.tests]
        diffs = [_diff(pair, t, sql) for t, sql in results]
        status = "confirmed" if all(d.verdict == MISMATCH for d in diffs) else "unconfirmed"
        graph.add_knowledge(conn, "Trap", trap.id, trap.summary, status, **kw)
        for i, ((t, sql), d) in enumerate(zip(results, diffs)):
            graph.add_test(conn, trap.id, f"{trap.id}#{i}", t.sql, t.setup, sql)
            graph.add_run(conn, f"{trap.id}#{i}", "converted", d.verdict, d.source, d.target, versions, at)
        report["traps"][trap.id] = status

    for rule in pair.rules:
        rows = []
        for t in rule.tests:
            target_sql = convert(t.sql, pair, t.setup, rules=[rule]).target_sql
            rows.append((
                t,
                target_sql,
                _diff(pair, t, target_sql),  # with the rule
                _diff(pair, t, convert(t.sql, pair, t.setup, rules=[]).target_sql),  # same converter, without it
                _diff(pair, t, naive(t.sql, pair)),  # plain sqlglot.transpile, for contrast
            ))
        # trusted: correct on every test and needed on at least one. redundant: correct but the
        # converter already gets it right (a sqlglot upgrade can flip this, so reseed after one).
        if not all(r[2].verdict == PASS for r in rows):
            status = "rejected"
        elif any(r[3].verdict != PASS for r in rows):
            status = "trusted"
        else:
            status = "redundant"
        graph.add_knowledge(conn, "Rule", rule.id, rule.summary, status, **kw)
        for i, (t, target_sql, rewritten, without, plain) in enumerate(rows):
            tid = f"{rule.id}#{i}"
            graph.add_test(conn, rule.id, tid, t.sql, t.setup, target_sql)
            graph.add_run(conn, tid, "rewrite", rewritten.verdict, rewritten.source, rewritten.target, versions, at)
            graph.add_run(conn, tid, "without_rule", without.verdict, without.source, without.target, versions, at)
            graph.add_run(conn, tid, "plain_sqlglot", plain.verdict, plain.source, plain.target, versions, at)
        for trap_id in rule.warns:
            graph.link_warns(conn, rule.id, trap_id)
        report["rules"][rule.id] = status

    for gate in pair.gates:
        diffs = [(t, naive(t.sql, pair)) for t in gate.tests]
        diffs = [(t, sql, _diff(pair, t, sql)) for t, sql in diffs]
        status = "confirmed" if all(d.verdict == TARGET_ERROR for *_, d in diffs) else "unconfirmed"
        graph.add_knowledge(conn, "Gate", gate.id, gate.summary, status, suggestion=gate.suggestion, keyword=gate.keyword, **kw)
        for i, (t, sql, d) in enumerate(diffs):
            graph.add_test(conn, gate.id, f"{gate.id}#{i}", t.sql, t.setup, sql)
            graph.add_run(conn, f"{gate.id}#{i}", "plain_sqlglot", d.verdict, d.source, d.target, versions, at)
        report["gates"][gate.id] = status
    return report


def seed(path: Path = graph.DEFAULT_STORE, pairs: dict[str, Pair] | None = None) -> dict:
    """Rebuild the store. A pair whose source or target engine is not installed is skipped."""
    pairs = PAIRS if pairs is None else pairs
    conn = graph.reset(path)
    at = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    report: dict = {"store": str(path), "pairs": {}}
    for name, pair in pairs.items():
        missing = [e for e in (pair.source, pair.target) if not engines.available(e)]
        if missing:
            report["pairs"][name] = {"skipped": f"engine not installed: {', '.join(missing)}", "fix": engines.INSTALL.get(missing[0], "")}
        else:
            report["pairs"][name] = seed_pair(conn, pair, at)
    conn.close()
    return report
