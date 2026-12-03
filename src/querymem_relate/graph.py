"""The Relate store: knowledge nodes, the tests that check them, and the runs that prove them.

    (:Rule|:Trap|:Gate {id, summary, status, source, target})
    (:Rule|:Trap|:Gate)-[:FROM]->(:Dialect {name}), (:Rule|:Trap|:Gate)-[:TO]->(:Dialect)
    (:Test {id, sql, setup, target_sql})-[:CHECKS]->(:Rule|:Trap|:Gate)
    (:Run {kind, verdict, source_result, target_result, engines, at})-[:OF]->(:Test)
    (:Rule)-[:WARNS]->(:Trap)
"""

from __future__ import annotations

import json
from pathlib import Path

import relate

DEFAULT_STORE = Path("data/querymem.rl")
LABELS = ("Rule", "Trap", "Gate")


def connect(path: Path = DEFAULT_STORE, *, read_only: bool = False):
    if read_only and not Path(path).exists():
        raise FileNotFoundError(f"{path} not found. Run `querymem seed` first.")
    return relate.connect(str(path), read_only=read_only) if read_only else relate.connect(str(path))


def reset(path: Path = DEFAULT_STORE):
    """Start a fresh store. Seeding rebuilds the whole graph, so reruns are deterministic."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    conn = connect(path)
    for label in (*LABELS, "Test", "Dialect"):
        conn.execute(f"CREATE CONSTRAINT {label.lower()}_id IF NOT EXISTS FOR (n:{label}) REQUIRE n.id IS UNIQUE")
    return conn


def _json(v) -> str:
    return json.dumps(v, default=str)


def add_dialect(conn, name: str) -> None:
    conn.execute("MERGE (:Dialect {id: $name, name: $name})", {"name": name})


def add_knowledge(conn, label: str, id: str, summary: str, status: str, source: str, target: str, **props) -> None:
    assert label in LABELS
    conn.execute(
        f"MATCH (s:Dialect {{id: $source}}), (t:Dialect {{id: $target}}) "
        f"CREATE (k:{label} {{id: $id, summary: $summary, status: $status, source: $source, target: $target}})"
        "-[:FROM]->(s), (k)-[:TO]->(t) SET k += $props",
        {"id": id, "summary": summary, "status": status, "source": source, "target": target, "props": props},
    )


def add_test(conn, knowledge_id: str, test_id: str, sql: str, setup: str, target_sql: str) -> None:
    conn.execute(
        "MATCH (k {id: $kid}) CREATE (:Test {id: $id, sql: $sql, setup: $setup, target_sql: $target_sql})-[:CHECKS]->(k)",
        {"kid": knowledge_id, "id": test_id, "sql": sql, "setup": setup, "target_sql": target_sql},
    )


def add_run(conn, test_id: str, kind: str, verdict: str, source, target, engines: str, at: str) -> None:
    conn.execute(
        "MATCH (t:Test {id: $tid}) "
        "CREATE (:Run {kind: $kind, verdict: $verdict, source_result: $src, target_result: $tgt, engines: $engines, at: $at})-[:OF]->(t)",
        {"tid": test_id, "kind": kind, "verdict": verdict, "src": _json(source), "tgt": _json(target), "engines": engines, "at": at},
    )


def link_warns(conn, rule_id: str, trap_id: str) -> None:
    conn.execute("MATCH (r:Rule {id: $r}), (t:Trap {id: $t}) CREATE (r)-[:WARNS]->(t)", {"r": rule_id, "t": trap_id})


def statuses(conn, source: str, target: str) -> dict[str, str]:
    return {
        r["id"]: r["status"]
        for r in conn.execute(
            "MATCH (s:Dialect {id: $source})<-[:FROM]-(k)-[:TO]->(t:Dialect {id: $target}) RETURN k.id AS id, k.status AS status",
            {"source": source, "target": target},
        )
    }


def has_dialects(conn) -> bool:
    """False for a store seeded before dialect pairs existed."""
    return bool(conn.execute("MATCH (d:Dialect) RETURN count(d) AS n").data()[0]["n"])


def evidence(conn, ids: list[str]) -> dict[str, dict]:
    """Per knowledge id: summary, status, and run counts by kind and verdict."""
    rows = conn.execute(
        "MATCH (k) WHERE k.id IN $ids AND (k:Rule OR k:Trap OR k:Gate) "
        "OPTIONAL MATCH (k)<-[:CHECKS]-(t:Test)<-[:OF]-(r:Run) "
        "RETURN k.id AS id, k.summary AS summary, k.status AS status, k.suggestion AS suggestion, "
        "count(DISTINCT t) AS tests, collect(r.kind + ':' + r.verdict) AS runs",
        {"ids": ids},
    )
    out = {}
    for r in rows:
        counts: dict[str, int] = {}
        for kv in r["runs"]:
            counts[kv] = counts.get(kv, 0) + 1
        out[r["id"]] = {"summary": r["summary"], "status": r["status"], "tests": r["tests"], "runs": counts}
        if r["suggestion"]:
            out[r["id"]]["suggestion"] = r["suggestion"]
    return out


def proof(conn, id: str) -> dict | None:
    """Every test and run behind one knowledge node, plus the traps a rule warns about."""
    head = conn.execute(
        "MATCH (k {id: $id}) WHERE k:Rule OR k:Trap OR k:Gate "
        "OPTIONAL MATCH (k)-[:WARNS]->(w:Trap) "
        "RETURN labels(k)[0] AS kind, k.source AS source, k.target AS target, k.summary AS summary, "
        "k.status AS status, collect(w.id) AS warns",
        {"id": id},
    ).data()
    if not head:
        return None
    tests = conn.execute(
        "MATCH (k {id: $id})<-[:CHECKS]-(t:Test)<-[:OF]-(r:Run) "
        "RETURN t.id AS test, t.sql AS sql, t.setup AS setup, t.target_sql AS target_sql, "
        "collect({kind: r.kind, verdict: r.verdict, source: r.source_result, target: r.target_result, engines: r.engines, at: r.at}) AS runs "
        "ORDER BY test",
        {"id": id},
    ).data()
    for t in tests:
        for run in t["runs"]:
            run["source"], run["target"] = json.loads(run["source"]), json.loads(run["target"])
        t["runs"].sort(key=lambda r: r["kind"])
    return {"id": id, **head[0], "tests": tests}
