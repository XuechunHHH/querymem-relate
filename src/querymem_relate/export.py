"""`querymem export-web`: dump the graph, and the demo's later states, for the website (LLD-07).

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
        "workloads": workloads(),
        "demo": {"rule": demo.RULE, "replacement": demo.REPLACEMENT, "counterexample": demo.COUNTEREXAMPLE},
        "impact_cypher": demo.IMPACT_CYPHER,
        "results": results,
        "snapshots": snaps,
    }


WORKLOADS = [  # (label, held out, report files under workload/)
    ("Chinook, both pairs", False, ["chinook/report.sqlite.json", "chinook/report.pg.json"]),
    ("Sakila, both pairs", True, ["sakila/report.sqlite.json", "sakila/report.pg.json"]),
    ("Spider dev, 20 databases", False, ["spider/report.dev.json"]),
    ("Spider train, 134 databases", True, ["spider/report.train.first-run.json"]),
    ("Spider train, after learning from it", False, ["spider/report.train.json"]),
]


def workloads() -> list[dict]:
    """One row per committed workload report, for the website's results table."""
    out = []
    for label, held_out, files in WORKLOADS:
        paths = [workload.PACKAGE_ROOT / "workload" / f for f in files]
        if not all(p.is_file() for p in paths):
            continue
        t: dict[str, int] = {}
        for p in paths:
            for k, v in json.loads(p.read_text())["totals"].items():
                t[k] = t.get(k, 0) + v

        def total(*parts: str) -> int:
            return sum(v for k, v in t.items() if any(k.endswith(x) or k.startswith(x) for x in parts))

        out.append({
            "label": label, "held_out": held_out, "first_run": any("first-run" in f for f in files), "reports": [f"workload/{f}" for f in files],
            "queries": sum(t.values()) - t.get("invalid_query", 0),
            "wrong": total("silent_drift"), "failed": total("loud_failure"),
            "fixed": total("_fixed_by_rule", "_fixed_by_types"), "explained": total("_explained"),
            "unexplained": total("_unexplained"), "broken": t.get("broken_by_querymem", 0),
        })
    return out


def write_play(docs: Path) -> dict:
    """Files the browser playground loads (LLD-11): the Chinook fixture for SQLite, its DuckDB transpile
    (done here, since parsing 600 KB of SQL in Pyodide is slow), its DDL for type annotation, the
    examples, and the wheels in docs/py/ (built by CI's build-artifacts job)."""
    from querymem_relate import examples, playground

    play = docs / "play"
    play.mkdir(exist_ok=True)
    fixture = (workload.PACKAGE_ROOT / "workload" / "chinook" / "chinook.sqlite.sql").read_text()
    (play / "chinook.sqlite.sql").write_text(fixture)
    (play / "chinook.duckdb.json").write_text(json.dumps(playground.duckdb_setup(fixture), ensure_ascii=False))
    (play / "chinook.ddl.sql").write_text(workload.ddl_only(fixture, "sqlite"))
    (play / "examples.json").write_text(json.dumps(examples.EXAMPLES, ensure_ascii=False, indent=1))
    wheels = sorted(w.name for w in (docs / "py").glob("*.whl"))
    (play / "wheels.json").write_text(json.dumps(wheels))
    return {"examples": len(examples.EXAMPLES), "wheels": wheels}


def write(out: Path, store: Path = graph.DEFAULT_STORE) -> dict:
    data = build(store)
    write_play(out.parent)
    out.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=str))
    return {k: v["counts"] for k, v in data["snapshots"].items()}
