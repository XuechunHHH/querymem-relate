"""`querymem demo`: the whole arc in one command, on a temp copy of the committed store.

1. The Chinook numbers, from the committed eval reports.
2. A counterexample breaks a trusted rule: audit quarantines it.
3. The blast radius: which reports relied on it, re-checked without it.
4. A verified replacement: the reports go back to PASS.

The committed store is never modified.
"""

from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path

from querymem_relate import graph, memory, workload

RULE = "R-LIKE-ILIKE"
REPLACEMENT = "R-LIKE-ASCII-FOLD"
COUNTEREXAMPLE = "SELECT 'É' LIKE 'é'"
UPPER = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
MATCH = "{x} LIKE {p}"
REWRITE = f"translate({{x}}, '{UPPER}', '{UPPER.lower()}') LIKE translate({{p}}, '{UPPER}', '{UPPER.lower()}')"
IMPACT_CYPHER = (
    "MATCH (:Rule {id: $rule})<-[:USED]-(c:Conversion)-[:CONVERTS]->(q:Query)<-[:HAS]-(w:Workload)\n"
    "OPTIONAL MATCH (latest:Conversion {status: 'current'})-[:REVISES*1..]->(c)\n"
    "RETURN q.name, c.verdict AS before, latest.verdict AS after"
)


def _headlines(root: Path) -> list[str]:
    out = []
    for suffix in ("sqlite", "pg"):
        f = root / "workload" / "chinook" / f"report.{suffix}.json"
        if f.is_file():
            out.append(json.loads(f.read_text())["headline"])
    return out


def run(store: Path = graph.DEFAULT_STORE) -> dict:
    with tempfile.TemporaryDirectory(prefix="querymem-demo-") as tmp:
        copy = Path(tmp) / "demo.rl"
        shutil.copy(store, copy)
        before = memory.impact(copy, RULE)
        memory.add_counterexample(copy, RULE, COUNTEREXAMPLE)
        audited = memory.audit(copy, RULE)
        broken = memory.impact(copy, RULE)
        proposed = memory.propose_rule(
            copy, REPLACEMENT, MATCH, REWRITE, replaces=RULE,
            summary="SQLite LIKE folds ASCII case only. Fold ASCII letters on both sides with translate().",
        )
        after = memory.impact(copy, RULE)
    ok = (
        before["status"] == "trusted"
        and audited["status"] == "quarantined"
        and broken["changed_after_recheck"] > 0
        and proposed["status"] == "trusted"
        and all(a["after"] == "PASS" for a in after["affected"])
    )
    return {
        "ok": ok,
        "headlines": _headlines(workload.PACKAGE_ROOT),
        "before": before,
        "audit": audited,
        "broken": broken,
        "replacement": proposed,
        "after": after,
        "impact_cypher": IMPACT_CYPHER,
    }


def render(r: dict) -> str:
    def reports(impact: dict) -> str:
        return "\n".join(f"      {a['query']:<26} {' -> '.join(a['history'])}" for a in impact["affected"])

    broken = [a["query"] for a in r["broken"]["affected"] if a["after"] != a["before"]]
    lines = [
        "QueryMem: proof-carrying memory for SQL migrations, in a Relate graph",
        "",
        "1. Measured on 30 Chinook reports per pair (plain sqlglot.transpile vs QueryMem):",
        *[f"   {h}" for h in r["headlines"]],
        "",
        f"2. A counterexample breaks a trusted rule. {RULE} passed all its seed tests.",
        f"   counterexample: {COUNTEREXAMPLE}   (SQLite: false, DuckDB ILIKE: true)",
        f"   audit -> {r['audit']['status']}",
        "",
        f"3. Blast radius, one Cypher traversal from the rule: {r['broken']['conversions']} reports used it,"
        f" {len(broken)} now return wrong rows without it.",
        reports(r["broken"]),
        "",
        f"4. A verified replacement, {REPLACEMENT}: fold ASCII letters with translate(), compare case-sensitively.",
        f"   propose-rule -> {r['replacement']['status']} on {r['replacement']['tests']} tests, the counterexample included",
        reports(r["after"]),
        "",
        "The impact query:",
        *[f"   {line}" for line in r["impact_cypher"].splitlines()],
        "",
        "OK: the committed store was not modified (the demo used a temp copy)." if r["ok"] else "UNEXPECTED: the arc did not end as expected.",
    ]
    return "\n".join(lines)
