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
from querymem_relate.knowledge.learned import learned_trap
from querymem_relate.knowledge.template import template_rule
from querymem_relate.seed import _diff


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def find_rule(rule_id: str, conn=None) -> tuple[Pair, Rule] | None:
    """A code rule, or with `conn`, a proposed template rule stored in the graph."""
    for pair in PAIRS.values():
        for rule in pair.rules:
            if rule.id == rule_id:
                return pair, rule
    if conn is not None:
        for pair in PAIRS.values():
            for r in graph.proposed_rules(conn, pair.source, pair.target):
                if r["id"] == rule_id:
                    return pair, template_rule(r["id"], r["summary"], r["match"], r["rewrite"], pair.source, pair.target, [])
    return None


def trusted_rules(conn, pair: Pair) -> list[Rule]:
    """Every rule `check` and `eval` may apply: trusted code rules and trusted proposed rules."""
    status = graph.statuses(conn, pair.source, pair.target)
    rules = [r for r in pair.rules if status.get(r.id) == "trusted"]
    for r in graph.proposed_rules(conn, pair.source, pair.target):
        if r["status"] == "trusted":
            rules.append(template_rule(r["id"], r["summary"], r["match"], r["rewrite"], pair.source, pair.target, []))
    return rules


def known_traps(conn, pair: Pair) -> list:
    """Learned traps from the graph, to pass to convert() next to the pair's code traps."""
    return [learned_trap(t["id"], t["summary"], t["matcher"], t["repro"] or "") for t in graph.learned_traps(conn, pair.source, pair.target)]


def learn_trap(
    store: Path, trap_id: str, pair_name: str, matcher: str, repro: str, summary: str, *,
    query_id: str | None = None, setup: str = "",
) -> dict:
    """Verify a proposed trap and record it. It is confirmed only if the engines disagree on the
    repro twice (a flake check), the matcher fires on the repro, and, when it is learned from a
    workload query, the matcher also fires on that query. A rejected proposal is recorded too, so
    the attempt stays visible."""
    pair = PAIRS[pair_name]
    trap = learned_trap(trap_id, summary, matcher, repro, setup)
    conn = graph.connect(store)
    try:
        if conn.execute("MATCH (k {id: $id}) RETURN count(k) AS n", {"id": trap_id}).data()[0]["n"]:
            raise ValueError(f"an item named {trap_id} already exists")
        versions = engines.engine_versions(pair.source, pair.target)
        at = _now()
        conv = convert(repro, pair, setup, traps=[trap])
        runs = [_diff(pair, Test(repro, setup), conv.target_sql) for _ in range(2)]
        reasons = []
        if not all(r.verdict == "MISMATCH" for r in runs):
            reasons.append(f"the engines do not disagree on the repro twice ({[r.verdict for r in runs]})")
        if trap_id not in conv.traps:
            reasons.append("the matcher does not fire on the repro")
        source = None
        if query_id:
            q = conn.execute(
                "MATCH (q:Query {id: $q})<-[:HAS]-(w:Workload) OPTIONAL MATCH (c:Conversion {status: 'current'})-[:CONVERTS]->(q) "
                "RETURN q.sql AS sql, w.path AS path, c.id AS conversion, c.verdict AS verdict",
                {"q": query_id},
            ).data()
            if not q:
                raise ValueError(f"no workload query {query_id}")
            source = q[0]
            ddl = workload.ddl_only(workload.fixture(workload.resolve_path(source["path"], store), pair).read_text(), pair.source)
            if trap_id not in convert(source["sql"], pair, ddl, traps=[trap]).traps:
                reasons.append(f"the matcher does not fire on {query_id}")
        status = "confirmed" if not reasons else "unconfirmed"
        graph.add_dialect(conn, pair.source)
        graph.add_dialect(conn, pair.target)
        graph.add_knowledge(conn, "Trap", trap_id, summary, status, pair.source, pair.target, origin="learned", matcher=matcher)
        tid = f"{trap_id}#0"
        graph.add_test(conn, trap_id, tid, repro, setup, conv.target_sql, origin="learned")
        for r in runs:
            graph.add_run(conn, tid, "converted", r.verdict, r.source, r.target, versions, at)
        if source and source["conversion"] and status == "confirmed":
            graph.learned_from(conn, trap_id, source["conversion"])
        return {"trap": trap_id, "status": status, "reasons": reasons, "runs": [r.verdict for r in runs],
                "learned_from": source["conversion"] if source else None}
    finally:
        conn.close()


def _all_tests(conn, rule: Rule, rule_id: str) -> list[tuple[str, Test]]:
    code = [(f"{rule_id}#{i}", t) for i, t in enumerate(rule.tests)]
    stored = [(t["id"], Test(t["sql"], t["setup"])) for t in graph.tests_of(conn, rule_id) if t["origin"] != "seed"]
    return code + stored


def _recheck(conn, store: Path, pair: Pair, items: list[dict], rules: list[Rule], at: str, versions: str) -> list[dict]:
    """Re-check conversions with `rules` and record each new one as a revision of the old one."""
    status = graph.statuses(conn, pair.source, pair.target)
    out = []
    by_workload: dict[str, list[dict]] = {}
    for u in items:
        by_workload.setdefault(u["path"], []).append(u)
    for path, group in by_workload.items():
        setup = (workload.resolve_path(path, store) / f"chinook.{workload.SUFFIX[pair.source]}.sql").read_text()
        ddl = workload.ddl_only(setup, pair.source)
        with engines.executors(pair.source, pair.target, setup, check_timeout=engines.CHECK_TIMEOUT_S * (len(group) + 1)) as (src, tgt):
            for u in group:
                conv = convert(u["sql"], pair, ddl, rules=rules, traps=known_traps(conn, pair))
                d = differential_check(src, tgt, u["sql"], conv.target_sql, order_keys=conv.order_keys, strict=pair.strict_types)
                hits = [t for t in conv.traps + conv.gates if status.get(t) == "confirmed"]
                new_id = f"{u['query_id']}@{at}#{uuid.uuid4().hex[:8]}"
                graph.add_conversion(
                    conn, new_id, u["query_id"], pair.name, conv.target_sql, d.verdict, "rechecked", at, conv.rules, hits,
                    {"verdict": d.verdict, "source": d.source, "target": d.target, "engines": versions},
                )
                graph.revise(conn, u["conversion"], new_id)
                out.append({"workload": u["workload"], "query": u["query"], "before": u["verdict"], "after": d.verdict})
    return out


def propose_rule(
    store: Path, rule_id: str, match_template: str, rewrite_template: str, *, replaces: str | None = None,
    pair_name: str | None = None, summary: str = "", extra: list[Test] | None = None,
) -> dict:
    """Verify a template rule like the seed does. Its tests are its own plus, when it replaces a
    rule, every test of that rule, counterexamples included. A trusted replacement deprecates the
    old rule and re-checks the queries the old rule affected."""
    conn = graph.connect(store)
    try:
        if find_rule(rule_id, conn) is not None:
            raise ValueError(f"a rule named {rule_id} already exists")
        old = find_rule(replaces, conn) if replaces else None
        if replaces and old is None:
            raise ValueError(f"no rule named {replaces} to replace")
        pair = old[0] if old else PAIRS[pair_name]
        tests = list(extra or [])
        if old:
            tests += [t for _, t in _all_tests(conn, old[1], replaces)]
        if not tests:
            raise ValueError("a proposed rule needs tests: pass --test, or --replaces a rule that has some")
        rule = template_rule(rule_id, summary or f"{match_template} -> {rewrite_template}", match_template, rewrite_template,
                             pair.source, pair.target, tests)
        versions = engines.engine_versions(pair.source, pair.target)
        at = _now()
        results = []
        for t in tests:
            conv = convert(t.sql, pair, t.setup, rules=[rule])
            results.append((t, conv, _diff(pair, t, conv.target_sql), _diff(pair, t, convert(t.sql, pair, t.setup, rules=[]).target_sql)))
        applied = all(rule.id in c.rules for _, c, _r, _w in results)
        # Same bar as the seed: applied and correct on every test, and needed on at least one.
        if not applied or not all(r.verdict == PASS for _, _c, r, _w in results):
            status = "rejected"
        elif any(w.verdict != PASS for *_, w in results):
            status = "trusted"
        else:
            status = "redundant"
        graph.add_dialect(conn, pair.source)
        graph.add_dialect(conn, pair.target)
        graph.add_knowledge(conn, "Rule", rule_id, rule.summary, status, pair.source, pair.target,
                            origin="proposed", match_template=match_template, rewrite_template=rewrite_template)
        for i, (t, conv, r, w) in enumerate(results):
            tid = f"{rule_id}#{i}"
            graph.add_test(conn, rule_id, tid, t.sql, t.setup, conv.target_sql, origin="proposed")
            graph.add_run(conn, tid, "rewrite", r.verdict, r.source, r.target, versions, at)
            graph.add_run(conn, tid, "without_rule", w.verdict, w.source, w.target, versions, at)
        report = {
            "rule": rule_id, "status": status, "applied_on_every_test": applied, "tests": len(tests),
            "failures": [{"sql": t.sql, "verdict": r.verdict, "source": r.source, "target": r.target}
                         for t, _c, r, _w in results if r.verdict != PASS],
            "rechecked": [],
        }
        if status == "trusted" and replaces:
            graph.deprecate(conn, replaces, rule_id)
            graph.set_status(conn, replaces, "deprecated")  # no longer trusted, so never applied again
            report["replaces"] = replaces
            report["rechecked"] = _recheck(conn, store, pair, graph.latest_of(conn, replaces), trusted_rules(conn, pair), at, versions)
        return report
    finally:
        conn.close()


def add_counterexample(store: Path, rule_id: str, sql: str, setup: str = "") -> dict:
    """Record a test the rule must pass. It does not change the rule's status: audit does."""
    conn = graph.connect(store)
    pair, rule = find_rule(rule_id, conn)
    n = len(graph.tests_of(conn, rule_id, origin="counterexample"))
    tid = f"{rule_id}#counterexample{n}"
    target_sql = convert(sql, pair, setup, rules=[rule]).target_sql
    graph.add_test(conn, rule_id, tid, sql, setup, target_sql, origin="counterexample")
    conn.close()
    return {"rule": rule_id, "test": tid, "sql": sql, "target_sql": target_sql}


def audit(store: Path, rule_id: str) -> dict:
    """Re-run every test of the rule. Quarantine it if the rewrite fails one, then re-check the
    conversions that used it."""
    conn = graph.connect(store)
    pair, rule = find_rule(rule_id, conn)
    versions = engines.engine_versions(pair.source, pair.target)
    at = _now()
    pairs = _all_tests(conn, rule, rule_id)
    tests = [t for _, t in pairs]
    failures = []
    for tid, t in pairs:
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
    report["rechecked"] = _recheck(conn, store, pair, users, trusted_rules(conn, pair), at, versions)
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
