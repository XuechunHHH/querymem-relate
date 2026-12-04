"""The Relate store: knowledge nodes, the tests that check them, and the runs that prove them.

    (:Rule|:Trap|:Gate {id, summary, status, source, target})
    (:Rule|:Trap|:Gate)-[:FROM]->(:Dialect {name}), (:Rule|:Trap|:Gate)-[:TO]->(:Dialect)
    (:Test {id, sql, setup, target_sql})-[:CHECKS]->(:Rule|:Trap|:Gate)
    (:Run {kind, verdict, source_result, target_result, engines, at})-[:OF]->(:Test)
    (:Rule)-[:WARNS]->(:Trap)

Conversion memory (LLD-04):

    (:Workload {id, path})-[:HAS]->(:Query {id, name, intent, sql, pair})
    (:Conversion {id, pair, target_sql, verdict, bucket, at, status})-[:CONVERTS]->(:Query)
    (:Conversion)-[:USED]->(:Rule), (:Conversion)-[:HIT]->(:Trap|:Gate)
    (:Run {kind: 'conversion'})-[:VERIFIES]->(:Conversion)
    (:Conversion)-[:REVISES]->(:Conversion)       a re-check after a quarantine
    (:Test {origin: 'seed' | 'counterexample'})
"""

from __future__ import annotations

import json
from pathlib import Path


DEFAULT_STORE = Path("data/querymem.rl")
LABELS = ("Rule", "Trap", "Gate")


def connect(path: Path = DEFAULT_STORE, *, read_only: bool = False):
    if read_only and not Path(path).exists():
        raise FileNotFoundError(f"{path} not found. Run `querymem seed` first.")
    import relate  # here, not at the top: the browser playground imports graph's queries without it

    return relate.connect(str(path), read_only=read_only) if read_only else relate.connect(str(path))


def reset(path: Path = DEFAULT_STORE):
    """Start a fresh store. Seeding rebuilds the whole graph, so reruns are deterministic."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    conn = connect(path)
    for label in (*LABELS, "Test", "Dialect", "Workload", "Query", "Conversion"):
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


def add_test(conn, knowledge_id: str, test_id: str, sql: str, setup: str, target_sql: str, origin: str = "seed") -> None:
    conn.execute(
        "MATCH (k {id: $kid}) "
        "CREATE (:Test {id: $id, sql: $sql, setup: $setup, target_sql: $target_sql, origin: $origin})-[:CHECKS]->(k)",
        {"kid": knowledge_id, "id": test_id, "sql": sql, "setup": setup, "target_sql": target_sql, "origin": origin},
    )


def tests_of(conn, knowledge_id: str, origin: str | None = None) -> list[dict]:
    rows = conn.execute(
        "MATCH (t:Test)-[:CHECKS]->({id: $kid}) WHERE $origin IS NULL OR t.origin = $origin "
        "RETURN t.id AS id, t.sql AS sql, t.setup AS setup, t.origin AS origin ORDER BY id",
        {"kid": knowledge_id, "origin": origin},
    ).data()
    return rows


def set_status(conn, knowledge_id: str, status: str) -> None:
    conn.execute("MATCH (k {id: $id}) WHERE k:Rule OR k:Trap OR k:Gate SET k.status = $s", {"id": knowledge_id, "s": status})


# ---- conversion memory --------------------------------------------------------------------------


def add_workload(conn, workload_id: str, path: str) -> None:
    conn.execute("MERGE (w:Workload {id: $id}) SET w.path = $path", {"id": workload_id, "path": path})


def add_query(conn, workload_id: str, query_id: str, name: str, intent: str, sql: str, pair: str) -> None:
    conn.execute(
        "MATCH (w:Workload {id: $wid}) MERGE (q:Query {id: $id}) "
        "SET q.name = $name, q.intent = $intent, q.sql = $sql, q.pair = $pair MERGE (w)-[:HAS]->(q)",
        {"wid": workload_id, "id": query_id, "name": name, "intent": intent, "sql": sql, "pair": pair},
    )


def current_conversion(conn, query_id: str) -> str | None:
    rows = conn.execute(
        "MATCH (c:Conversion {status: 'current'})-[:CONVERTS]->(:Query {id: $q}) RETURN c.id AS id", {"q": query_id}
    ).data()
    return rows[0]["id"] if rows else None


def add_conversion(
    conn, conversion_id: str, query_id: str, pair: str, target_sql: str, verdict: str, bucket: str, at: str,
    rules: list[str], hits: list[str], run: dict,
) -> None:
    conn.execute(
        "MATCH (q:Query {id: $qid}) "
        "CREATE (c:Conversion {id: $id, pair: $pair, target_sql: $sql, verdict: $verdict, bucket: $bucket, at: $at, status: 'current'})"
        "-[:CONVERTS]->(q) "
        "CREATE (:Run {kind: 'conversion', verdict: $rv, source_result: $src, target_result: $tgt, engines: $engines, at: $at})"
        "-[:VERIFIES]->(c)",
        {
            "qid": query_id, "id": conversion_id, "pair": pair, "sql": target_sql, "verdict": verdict, "bucket": bucket,
            "at": at, "rv": run["verdict"], "src": _json(run.get("source")), "tgt": _json(run.get("target")),
            "engines": run.get("engines", ""),
        },
    )
    for rid in rules:
        conn.execute("MATCH (c:Conversion {id: $c}), (r:Rule {id: $r}) CREATE (c)-[:USED]->(r)", {"c": conversion_id, "r": rid})
    for kid in hits:
        conn.execute(
            "MATCH (c:Conversion {id: $c}), (k {id: $k}) WHERE k:Trap OR k:Gate CREATE (c)-[:HIT]->(k)", {"c": conversion_id, "k": kid}
        )


def revise(conn, old_id: str, new_id: str) -> None:
    conn.execute(
        "MATCH (old:Conversion {id: $o}), (new:Conversion {id: $n}) SET old.status = 'superseded' CREATE (new)-[:REVISES]->(old)",
        {"o": old_id, "n": new_id},
    )


def current_users(conn, rule_id: str) -> list[dict]:
    """Current conversions that used a rule, with their query and workload."""
    return conn.execute(
        "MATCH (:Rule {id: $id})<-[:USED]-(c:Conversion {status: 'current'})-[:CONVERTS]->(q:Query)<-[:HAS]-(w:Workload) "
        "RETURN c.id AS conversion, c.verdict AS verdict, c.bucket AS bucket, q.id AS query_id, q.name AS query, "
        "q.sql AS sql, q.pair AS pair, w.id AS workload, w.path AS path ORDER BY query",
        {"id": rule_id},
    ).data()


def proposed_rules(conn, source: str, target: str) -> list[dict]:
    """Template rules stored in the graph for a pair (LLD-05)."""
    return conn.execute(
        "MATCH (s:Dialect {id: $s})<-[:FROM]-(r:Rule {origin: 'proposed'})-[:TO]->(t:Dialect {id: $t}) "
        "RETURN r.id AS id, r.summary AS summary, r.status AS status, r.match_template AS match, r.rewrite_template AS rewrite "
        "ORDER BY id",
        {"s": source, "t": target},
    ).data()


def learned_traps(conn, source: str, target: str) -> list[dict]:
    """Traps learned from mismatches, with their matcher spec and repro (LLD-05)."""
    return conn.execute(
        "MATCH (s:Dialect {id: $s})<-[:FROM]-(k:Trap {origin: 'learned'})-[:TO]->(t:Dialect {id: $t}) "
        "OPTIONAL MATCH (x:Test)-[:CHECKS]->(k) "
        "RETURN k.id AS id, k.summary AS summary, k.status AS status, k.matcher AS matcher, "
        "collect(x.sql)[0] AS repro ORDER BY id",
        {"s": source, "t": target},
    ).data()


def learned_from(conn, trap_id: str, conversion_id: str) -> None:
    conn.execute(
        "MATCH (k:Trap {id: $k}), (c:Conversion {id: $c}) CREATE (k)-[:LEARNED_FROM]->(c)", {"k": trap_id, "c": conversion_id}
    )


def deprecate(conn, old_id: str, new_id: str) -> None:
    conn.execute("MATCH (o:Rule {id: $o}), (n:Rule {id: $n}) CREATE (o)-[:DEPRECATED_BY]->(n)", {"o": old_id, "n": new_id})


def latest_of(conn, rule_id: str) -> list[dict]:
    """The newest conversion of every query where any conversion, original or re-check, used the
    rule. A proposed rule is only ever used by re-checks, so this cannot start from originals."""
    return conn.execute(
        "MATCH (:Rule {id: $id})<-[:USED]-(c:Conversion)-[:CONVERTS]->(q:Query)<-[:HAS]-(w:Workload) "
        "MATCH (latest:Conversion {status: 'current'})-[:REVISES*0..]->(c) "
        "RETURN DISTINCT latest.id AS conversion, latest.verdict AS verdict, q.id AS query_id, q.name AS query, "
        "q.sql AS sql, w.id AS workload, w.path AS path ORDER BY query",
        {"id": rule_id},
    ).data()


def impact(conn, rule_id: str) -> list[dict]:
    """Every conversion that ever used the rule, and its newest re-check, however many REVISES deep."""
    rows = conn.execute(
        # Start from every conversion that used the rule, walk REVISES back to the root of its
        # chain, and report each chain once.
        "MATCH (:Rule {id: $id})<-[:USED]-(u:Conversion) "
        "MATCH (u)-[:REVISES*0..]->(c:Conversion) WHERE NOT (c)-[:REVISES]->() "
        "WITH DISTINCT c "
        "MATCH (c)-[:CONVERTS]->(q:Query)<-[:HAS]-(w:Workload) "
        "OPTIONAL MATCH p = (latest:Conversion {status: 'current'})-[:REVISES*1..]->(c) "
        "RETURN w.id AS workload, q.name AS query, q.intent AS intent, c.verdict AS before, c.bucket AS bucket_before, "
        "latest.verdict AS after, latest.target_sql AS target_sql_after, "
        "CASE WHEN p IS NULL THEN [c.verdict] ELSE reverse([n IN nodes(p) | n.verdict]) END AS history "
        "ORDER BY workload, query",
        {"id": rule_id},
    ).data()
    return rows


def add_run(conn, test_id: str, kind: str, verdict: str, source, target, engines: str, at: str) -> None:
    conn.execute(
        "MATCH (t:Test {id: $tid}) "
        "CREATE (:Run {kind: $kind, verdict: $verdict, source_result: $src, target_result: $tgt, engines: $engines, at: $at})-[:OF]->(t)",
        {"tid": test_id, "kind": kind, "verdict": verdict, "src": _json(source), "tgt": _json(target), "engines": engines, "at": at},
    )


def link_warns(conn, rule_id: str, trap_id: str) -> None:
    conn.execute("MATCH (r:Rule {id: $r}), (t:Trap {id: $t}) CREATE (r)-[:WARNS]->(t)", {"r": rule_id, "t": trap_id})


def delete_pair(conn, source: str, target: str) -> None:
    """Delete one pair's knowledge with its tests and runs. Dialect nodes stay, other pairs share them."""
    conn.execute(
        "MATCH (k {source: $source, target: $target}) WHERE k:Rule OR k:Trap OR k:Gate "
        "OPTIONAL MATCH (k)<-[:CHECKS]-(t:Test) OPTIONAL MATCH (t)<-[:OF]-(r:Run) "
        "DETACH DELETE r, t, k",
        {"source": source, "target": target},
    )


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
