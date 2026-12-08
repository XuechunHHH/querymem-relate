"""Verify every rule, trap, and gate on the real engines and write the results to the graph."""

from __future__ import annotations

import datetime
import os
from pathlib import Path

from querymem_relate import engines, graph
from querymem_relate.convert import convert, naive
from querymem_relate.differential import (
    MISMATCH,
    PASS,
    SOURCE_ERROR,
    TARGET_ERROR,
    DiffResult,
    differential_check,
)
from querymem_relate.knowledge import PAIRS, Pair, Test


def _diff(pair: Pair, test: Test, target_sql: str) -> DiffResult:
    order = convert(test.sql, pair, test.setup, rules=[]).order_keys
    try:
        with engines.executors(pair.source, pair.target, test.setup, target_setup=test.target_setup) as (src, tgt):
            return differential_check(src, tgt, test.sql, target_sql, order_keys=order, strict=pair.strict_types)
    except engines.SetupError as e:
        # Same mapping as `check`: setup that runs on the source but not the target is a target error.
        return DiffResult(TARGET_ERROR if e.side == pair.target else SOURCE_ERROR, target=str(e))


def seed_pair(conn, pair: Pair, at: str) -> dict:
    versions = engines.engine_versions(pair.source, pair.target)
    report = {"engines": versions, "rules": {}, "traps": {}, "gates": {}}
    graph.add_dialect(conn, pair.source)
    graph.add_dialect(conn, pair.target)
    kw = {"source": pair.source, "target": pair.target}

    # Every item must also be detected on its own tests, so a matcher that never fires can't be
    # trusted or confirmed.
    for trap in pair.traps:
        convs = [convert(t.sql, pair, t.setup, target_setup=t.target_setup) for t in trap.tests]
        diffs = [_diff(pair, t, c.target_sql) for t, c in zip(trap.tests, convs, strict=True)]
        ok = all(d.verdict == MISMATCH for d in diffs) and all(trap.id in c.traps for c in convs)
        status = "confirmed" if ok else "unconfirmed"
        graph.add_knowledge(conn, "Trap", trap.id, trap.summary, status, **kw)
        for i, (t, c, d) in enumerate(zip(trap.tests, convs, diffs, strict=True)):
            graph.add_test(conn, trap.id, f"{trap.id}#{i}", t.sql, t.setup, c.target_sql)
            graph.add_run(conn, f"{trap.id}#{i}", "converted", d.verdict, d.source, d.target, versions, at)
        report["traps"][trap.id] = status

    for rule in pair.rules:
        rows = []
        for t in rule.tests:
            conv = convert(t.sql, pair, t.setup, rules=[rule])
            rows.append((
                t,
                conv,
                _diff(pair, t, conv.target_sql),  # with the rule
                _diff(pair, t, convert(t.sql, pair, t.setup, rules=[]).target_sql),  # same converter, without it
                _diff(pair, t, naive(t.sql, pair)),  # plain sqlglot.transpile, for contrast
            ))
        # A rule must stay out of inputs that are already correct, and those must pass untouched.
        ignored = []
        for t in rule.ignores:
            conv = convert(t.sql, pair, t.setup, rules=[rule])
            ignored.append((t, conv, _diff(pair, t, conv.target_sql)))
        # trusted: applied and correct on every test, needed on at least one, and silent on every
        # ignore test. redundant: correct but the converter already gets it right (a sqlglot upgrade
        # can flip this, so reseed).
        if not all(rule.id in c.rules and r.verdict == PASS for _, c, r, _w, _p in rows):
            status = "rejected"
        elif any(rule.id in c.rules or d.verdict != PASS for _, c, d in ignored):
            status = "rejected"
        elif any(w.verdict != PASS for *_, w, _p in rows):
            status = "trusted"
        else:
            status = "redundant"
        graph.add_knowledge(conn, "Rule", rule.id, rule.summary, status, **kw)
        for i, (t, conv, rewritten, without, plain) in enumerate(rows):
            tid = f"{rule.id}#{i}"
            graph.add_test(conn, rule.id, tid, t.sql, t.setup, conv.target_sql)
            graph.add_run(conn, tid, "rewrite", rewritten.verdict, rewritten.source, rewritten.target, versions, at)
            graph.add_run(conn, tid, "without_rule", without.verdict, without.source, without.target, versions, at)
            graph.add_run(conn, tid, "plain_sqlglot", plain.verdict, plain.source, plain.target, versions, at)
        for i, (t, conv, d) in enumerate(ignored):
            tid = f"{rule.id}#ignore{i}"
            graph.add_test(conn, rule.id, tid, t.sql, t.setup, conv.target_sql)
            graph.add_run(conn, tid, "ignore", d.verdict, d.source, d.target, versions, at)
        for trap_id in rule.warns:
            graph.link_warns(conn, rule.id, trap_id)
        report["rules"][rule.id] = status

    for gate in pair.gates:
        convs = [convert(t.sql, pair, t.setup, target_setup=t.target_setup) for t in gate.tests]
        diffs = [_diff(pair, t, naive(t.sql, pair)) for t in gate.tests]
        ok = all(d.verdict == TARGET_ERROR for d in diffs) and all(gate.id in c.gates for c in convs)
        status = "confirmed" if ok else "unconfirmed"
        graph.add_knowledge(conn, "Gate", gate.id, gate.summary, status, suggestion=gate.suggestion, **kw)
        for i, (t, d) in enumerate(zip(gate.tests, diffs, strict=True)):
            graph.add_test(conn, gate.id, f"{gate.id}#{i}", t.sql, t.setup, naive(t.sql, pair))
            graph.add_run(conn, f"{gate.id}#{i}", "plain_sqlglot", d.verdict, d.source, d.target, versions, at)
        report["gates"][gate.id] = status
    return report


def unavailable_pairs(pairs: dict[str, Pair] | None = None) -> dict[str, str]:
    """Pair name to the install hint, for every pair whose engines are not installed."""
    pairs = PAIRS if pairs is None else pairs
    out = {}
    for name, pair in pairs.items():
        missing = [e for e in (pair.source, pair.target) if not engines.available(e)]
        if missing:
            out[name] = engines.install_hint(missing[0])
    return out


class SeedIncomplete(Exception):
    def __init__(self, report: dict):
        super().__init__("a pair was skipped")
        self.report = report


def seed(path: Path = graph.DEFAULT_STORE, pairs: dict[str, Pair] | None = None, *, allow_partial: bool = False) -> dict:
    """Rebuild the store. A pair whose engine is not installed or does not start is skipped, and
    any of its knowledge written before the failure is deleted.

    The new graph is written to a temp file and moved over `path` only at the end. Without
    `allow_partial`, a skipped pair raises SeedIncomplete and the old store stays untouched.
    """
    path = Path(path)
    pairs = PAIRS if pairs is None else pairs
    missing = unavailable_pairs(pairs)
    tmp = path.with_name(f".{path.stem}.{os.getpid()}.tmp{path.suffix}")  # Relate picks the layout from the suffix
    conn = graph.reset(tmp)
    at = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    report: dict = {"store": str(path), "pairs": {}}
    try:
        try:
            for name, pair in pairs.items():
                if name in missing:
                    report["pairs"][name] = {"skipped": "engine not installed", "fix": missing[name]}
                    continue
                try:
                    report["pairs"][name] = seed_pair(conn, pair, at)
                except engines.EngineError as e:
                    graph.delete_pair(conn, pair.source, pair.target)  # drop what it wrote before failing
                    report["pairs"][name] = {"skipped": str(e), "fix": e.fix}
        finally:
            conn.close()
        if not allow_partial and any("skipped" in p for p in report["pairs"].values()):
            raise SeedIncomplete(report)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)  # gone after os.replace; removed on any failure
    return report
