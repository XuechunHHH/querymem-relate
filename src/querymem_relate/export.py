"""`querymem export-web`: dump the graph, and the demo's later states, for the browser view (LLD-07).

Relate WASM cannot open a .rl file, so the page rebuilds the graph in an in-memory database from this
JSON: nodes grouped by label, relationships grouped by (type, start label, end label). Run results
are cut to a few rows so the file stays small.
"""

from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path

from querymem_relate import demo, graph, memory, workload

MAX_ROWS = 5


def _trim(v):
    if isinstance(v, str) and v.startswith("[") and len(v) > 400:
        try:
            rows = json.loads(v)
            return json.dumps(rows[:MAX_ROWS] + (["..."] if len(rows) > MAX_ROWS else []))
        except ValueError:
            return v[:400]
    return v


def snapshot(store: Path) -> dict:
    conn = graph.connect(store, read_only=True)
    try:
        nodes = conn.execute("MATCH (n) RETURN elementId(n) AS k, labels(n)[0] AS label, properties(n) AS p").data()
        rels = conn.execute(
            "MATCH (a)-[r]->(b) RETURN elementId(a) AS s, labels(a)[0] AS sl, type(r) AS t, elementId(b) AS e, labels(b)[0] AS el"
        ).data()
    finally:
        conn.close()
    by_label: dict[str, list] = {}
    for n in nodes:
        by_label.setdefault(n["label"], []).append({"_k": n["k"], **{k: _trim(v) for k, v in n["p"].items()}})
    by_type: dict[str, list] = {}
    for r in rels:
        by_type.setdefault(f'{r["t"]}|{r["sl"]}|{r["el"]}', []).append([r["s"], r["e"]])
    return {"nodes": by_label, "rels": by_type, "counts": {"nodes": len(nodes), "rels": len(rels)}}


def build(store: Path = graph.DEFAULT_STORE) -> dict:
    snaps = {"committed": snapshot(store)}
    with tempfile.TemporaryDirectory(prefix="querymem-web-") as tmp:
        copy = Path(tmp) / "web.rl"
        shutil.copy(store, copy)
        memory.add_counterexample(copy, demo.RULE, demo.COUNTEREXAMPLE)
        memory.audit(copy, demo.RULE)
        snaps["after_audit"] = snapshot(copy)
        memory.propose_rule(copy, demo.REPLACEMENT, demo.MATCH, demo.REWRITE, replaces=demo.RULE,
                            summary="SQLite LIKE folds ASCII case only. Fold ASCII letters on both sides with translate().")
        snaps["after_replacement"] = snapshot(copy)
    results = {}
    for suffix in ("sqlite", "pg"):
        f = workload.PACKAGE_ROOT / "workload" / "chinook" / f"report.{suffix}.json"
        if f.is_file():
            r = json.loads(f.read_text())
            results[r["pair"]] = {"headline": r["headline"], "totals": r["totals"]}
    return {
        "demo": {"rule": demo.RULE, "replacement": demo.REPLACEMENT, "counterexample": demo.COUNTEREXAMPLE},
        "impact_cypher": demo.IMPACT_CYPHER,
        "results": results,
        "snapshots": snaps,
    }


def write(out: Path, store: Path = graph.DEFAULT_STORE) -> dict:
    data = build(store)
    out.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=str))
    return {k: v["counts"] for k, v in data["snapshots"].items()}
