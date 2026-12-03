"""`querymem seed | check | why`. Every command prints one JSON object, so agents can parse it.

Exit codes: 0 ok, 1 the query is blocked or the engines disagree, 2 bad input.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import sqlglot

from querymem_relate import engines, graph
from querymem_relate.convert import convert
from querymem_relate.differential import PASS, SOURCE_ERROR, differential_check
from querymem_relate.knowledge import PAIRS, pair as find_pair
from querymem_relate.seed import seed

MAX_ROWS = 20  # rows of each result shown in output, to keep it small for agent context


def _emit(obj: dict, code: int = 0) -> int:
    print(json.dumps(obj, indent=2, default=str))
    return code


def _error(code: str, message: str, fix: str) -> int:
    return _emit({"error": {"code": code, "message": message, "fix": fix}}, 2)


def cmd_seed(args) -> int:
    return _emit(seed(Path(args.store)))


def cmd_check(args) -> int:
    setup = Path(args.setup).read_text() if args.setup else ""
    pair = find_pair(args.source, args.target)
    if pair is None:
        return _error("UNKNOWN_PAIR", f"No knowledge for {args.source} -> {args.target}.", f"Use one of: {', '.join(PAIRS)}.")
    for engine in (pair.source, pair.target):
        if not engines.available(engine):
            return _error("ENGINE_UNAVAILABLE", f"The {engine} engine is not installed.", f"Run `{engines.INSTALL.get(engine, 'uv sync')}`.")
    try:
        conn = graph.connect(Path(args.store), read_only=True)
    except FileNotFoundError as e:
        return _error("NO_STORE", str(e), "Run `querymem seed`.")
    status = graph.statuses(conn, pair.source, pair.target)
    if not status:
        conn.close()
        return _error("NO_PAIR_KNOWLEDGE", f"The store has no knowledge for {pair.name}.", "Install the engine and rerun `querymem seed`.")
    trusted = [r for r in pair.rules if status.get(r.id) == "trusted"]
    try:
        conv = convert(args.sql, pair, setup, rules=trusted)
    except sqlglot.errors.SqlglotError as e:
        return _error("PARSE_ERROR", str(e).splitlines()[0], "Pass valid SQLite SQL.")

    traps = [t for t in conv.traps if status.get(t) == "confirmed"]
    gates = [g for g in conv.gates if status.get(g) == "confirmed"]
    ev = graph.evidence(conn, conv.rules + traps + gates)
    conn.close()

    src, tgt = engines.executors(pair.source, pair.target, setup)
    diff = differential_check(src, tgt, args.sql, conv.target_sql, ordered=conv.ordered)
    verification = {"verdict": diff.verdict, "ordered": conv.ordered}
    if diff.verdict == SOURCE_ERROR:
        verification["error"] = diff.source
        verification["note"] = f"The query did not run on {pair.source}. Pass --setup with the tables it reads."
    else:
        for side in ("source", "target"):
            val = getattr(diff, side)
            verification[side] = val[:MAX_ROWS] if isinstance(val, list) else val

    if gates:
        verdict = "block"
    elif diff.verdict not in (PASS, SOURCE_ERROR):
        verdict = "mismatch"
    elif traps:
        verdict = "warn"
    elif conv.rules:
        verdict = "rewrite"
    else:
        verdict = "safe"

    result = {
        "pair": pair.name,
        "verdict": verdict,
        "target_sql": conv.target_sql,
        "plain_sqlglot_sql": conv.naive_sql,
        "rules": [{"id": i, **ev[i]} for i in conv.rules],
        "traps": [{"id": i, **ev[i]} for i in traps],
        "gates": [{"id": i, **ev[i]} for i in gates],
        "verification": verification,
        "next": "Run `querymem why <id>` to see the tests and runs behind any rule, trap, or gate.",
    }
    return _emit(result, 1 if verdict in ("block", "mismatch") else 0)


def cmd_why(args) -> int:
    try:
        conn = graph.connect(Path(args.store), read_only=True)
    except FileNotFoundError as e:
        return _error("NO_STORE", str(e), "Run `querymem seed`.")
    p = graph.proof(conn, args.id)
    conn.close()
    if p is None:
        return _error("UNKNOWN_ID", f"No rule, trap, or gate named {args.id}.", "Use an id from `querymem check` output.")
    return _emit(p)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="querymem", description="SQL migration checks backed by a Relate graph of proofs.")
    ap.add_argument("--store", default=str(graph.DEFAULT_STORE), help="Relate store file (default: %(default)s)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("seed", help="Verify the built-in knowledge on both engines and rebuild the store.").set_defaults(fn=cmd_seed)
    c = sub.add_parser("check", help="Convert one query to DuckDB and verify it on both engines.")
    c.add_argument("sql")
    c.add_argument("--from", dest="source", default="sqlite", choices=sorted({p.source for p in PAIRS.values()}))
    c.add_argument("--to", dest="target", default="duckdb", choices=sorted({p.target for p in PAIRS.values()}))
    c.add_argument("--setup", help="File in the source dialect with the CREATE TABLE and INSERT statements the query needs.")
    c.set_defaults(fn=cmd_check)
    w = sub.add_parser("why", help="Show the tests and runs behind a rule, trap, or gate.")
    w.add_argument("id")
    w.set_defaults(fn=cmd_why)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
