"""`querymem seed | check | why`. Every command prints one JSON object, so agents can parse it.

Exit codes: 0 ok; 1 the query is blocked, the engines disagree, or the query could not be verified;
2 bad input or an engine that cannot run; 130 interrupted (Ctrl-C).
"""

from __future__ import annotations

import argparse
import contextvars
import json
import re
import sys
from pathlib import Path

import sqlglot

from querymem_relate import engines, graph
from querymem_relate.convert import convert, parse
from querymem_relate.differential import (
    MISMATCH,
    PASS,
    SOURCE_ERROR,
    TARGET_ERROR,
    DiffResult,
    differential_check,
    jsonable,
)
from querymem_relate.knowledge import PAIRS
from querymem_relate.knowledge import pair as find_pair
from querymem_relate.seed import SeedIncomplete, seed, unavailable_pairs

MAX_ROWS = 20  # rows of each result shown in output, to keep it small for agent context
WHY_NEXT = "Run `querymem why <id>` to see the tests and runs behind any rule, trap, or gate."
MISSING_RELATION = re.compile(r'relation "[^"]+" does not exist|no such table|Table with name \S+ does not exist', re.IGNORECASE)


# The MCP server collects results here instead of printing: stdio MCP uses stdout for the protocol.
_sink: contextvars.ContextVar[list | None] = contextvars.ContextVar("querymem_sink", default=None)


def _emit(obj: dict, code: int = 0) -> int:
    text = json.dumps(jsonable(obj), indent=2, default=str, allow_nan=False, ensure_ascii=False)
    sink = _sink.get()
    if sink is not None:
        sink.append(json.loads(text))
    else:
        print(text)
    return code


def call(argv: list[str]) -> tuple[int, dict]:
    """Run a command and return (exit code, its JSON) without printing. Used by the MCP server."""
    out: list = []
    token = _sink.set(out)
    try:
        code = main(argv)
    finally:
        _sink.reset(token)
    return code, (out[-1] if out else {})


def _error(code: str, message: str, fix: str) -> int:
    return _emit({"error": {"code": code, "message": message, "fix": fix}}, 2)


def cmd_seed(args) -> int:
    missing = unavailable_pairs()
    if missing and not args.allow_partial:
        engines_missing = sorted({e for name in missing for e in (PAIRS[name].source, PAIRS[name].target) if not engines.available(e)})
        return _error(
            "SEED_INCOMPLETE",
            f"The {', '.join(engines_missing)} engine is not installed, so seeding would drop the "
            f"{', '.join(missing)} knowledge from the store.",
            f"{next(iter(missing.values()))} Or pass --allow-partial to seed only the installed pairs.",
        )
    try:
        return _emit(seed(Path(args.store), allow_partial=args.allow_partial))
    except SeedIncomplete as e:
        skipped = {n: p for n, p in e.report["pairs"].items() if "skipped" in p}
        name, info = next(iter(skipped.items()))
        return _error(
            "SEED_INCOMPLETE",
            f"{name} could not be seeded ({info['skipped']}). The store was not changed.",
            f"{info['fix']} Or pass --allow-partial to seed only the pairs that work.",
        )


EXAMPLE_SETUP = {"sqlite": "examples/orders.sql", "postgres": "examples/products.pg.sql"}


def cmd_check(args) -> int:
    pair = find_pair(args.source, args.target)
    if pair is None:
        return _error("UNKNOWN_PAIR", f"No knowledge for {args.source} -> {args.target}.", f"Use one of: {', '.join(PAIRS)}.")
    try:
        setup = Path(args.setup).read_text() if args.setup else ""
    except OSError as e:
        example = EXAMPLE_SETUP.get(pair.source, "a .sql file")
        return _error("SETUP_NOT_FOUND", f"Cannot read --setup file {args.setup}: {e.strerror}.", f"Pass a path to a SQL file, for example {example}.")
    try:
        parse(setup, pair.source)
    except sqlglot.errors.SqlglotError as e:
        return _error("SETUP_ERROR", f"The --setup file does not parse: {str(e).splitlines()[0]}", f"Pass valid {engines.DISPLAY[pair.source]} SQL in --setup.")
    for engine in (pair.source, pair.target):
        if not engines.available(engine):
            return _error("ENGINE_UNAVAILABLE", f"The {engine} engine is not installed.", engines.install_hint(engine))
    try:
        conn = graph.connect(Path(args.store), read_only=True)
    except FileNotFoundError as e:
        return _error("NO_STORE", str(e), "Run `querymem seed`.")
    status = graph.statuses(conn, pair.source, pair.target)
    if not status:
        legacy = not graph.has_dialects(conn)
        conn.close()
        if legacy:
            return _error("NO_PAIR_KNOWLEDGE", "The store predates dialect pairs.", "Run `querymem seed` to rebuild it.")
        return _error(
            "NO_PAIR_KNOWLEDGE",
            f"The store has no knowledge for {pair.name}.",
            f"Restore the committed store (`git checkout {graph.DEFAULT_STORE}`), or install the engine and run `querymem seed`.",
        )
    from querymem_relate.memory import known_traps, trusted_rules

    trusted = trusted_rules(conn, pair)
    try:
        conv = convert(args.sql, pair, setup, rules=trusted, traps=known_traps(conn, pair))
    except sqlglot.errors.SqlglotError as e:
        conn.close()
        return _error("PARSE_ERROR", str(e).splitlines()[0], f"Pass valid {engines.DISPLAY[pair.source]} SQL.")

    traps = [t for t in conv.traps if status.get(t) == "confirmed"]
    gates = [g for g in conv.gates if status.get(g) == "confirmed"]
    ev = graph.evidence(conn, conv.rules + traps + gates)
    conn.close()

    try:
        with engines.executors(pair.source, pair.target, setup) as (src, tgt):
            diff = differential_check(
                src, tgt, args.sql, conv.target_sql, order_keys=conv.order_keys, strict=pair.strict_types, execute_only=conv.dml
            )
    except engines.EngineError as e:
        return _error("ENGINE_START_FAILED", str(e), e.fix)
    except engines.SetupError as e:
        if not (e.side == pair.target and gates):
            fix = (
                "Fix the --setup file so it runs on the source engine."
                if e.side == pair.source
                else f"The setup ran on {engines.DISPLAY[pair.source]} but not on {engines.DISPLAY[pair.target]}: it uses a construct with no {engines.DISPLAY[pair.target]} equivalent."
            )
            return _error("SETUP_ERROR", str(e), fix)
        # A gate in the setup DDL is why the target rejected it. Report the block, not a setup bug.
        diff = DiffResult(TARGET_ERROR, target=str(e))
    except Exception as e:  # noqa: BLE001 - keep the JSON contract for anything an engine raises
        return _error("ENGINE_ERROR", engines.sanitize(e), "Report this with the query and setup that caused it.")

    src_name, tgt_name = engines.DISPLAY[pair.source], engines.DISPLAY[pair.target]
    verification = {"verdict": diff.verdict, "ordered": conv.order_keys is not None}
    again = "then run `querymem check` again."
    todo = ""  # on unverified: what to change so that the next check can compare results
    if diff.limited and diff.verdict != SOURCE_ERROR:
        verification["error"] = engines.sanitize(diff.target)
        verification["note"] = f"{tgt_name} hit a time or size limit, so the results were not compared."
        todo = f"Make the query return fewer rows or smaller values, or do less work, {again}"
    elif diff.verdict == SOURCE_ERROR:
        verification["error"] = engines.sanitize(diff.source)
        if MISSING_RELATION.search(str(diff.source)):
            verification["note"] = "The query reads a table that does not exist. Pass --setup with the tables it reads."
            todo = f"Pass --setup with the CREATE TABLE and INSERT statements the query reads, {again}"
        else:
            verification["note"] = f"The query failed on {src_name}, so the conversion could not be verified."
            todo = f"Fix the query so it runs on {src_name}, {again}"
    else:
        for side in ("source", "target"):
            val = getattr(diff, side)
            verification[side] = val[:MAX_ROWS] if isinstance(val, list) else engines.sanitize(val)
        if diff.verdict == MISMATCH and isinstance(diff.target, str):
            verification["note"] = (
                f"{tgt_name} returned more than {engines.MAX_RESULT_ROWS} rows and {src_name} returned "
                f"{len(diff.source)}, so the row counts differ."
            )
        elif conv.dml and diff.verdict == PASS:
            verification["note"] = (
                f"The last statement changes rows without RETURNING. {src_name} returns no rows for it and "
                f"{tgt_name} returns a row count, so there are no results to compare."
            )
            todo = f"End the query with a SELECT that reads the changed rows, {again}"

    if gates:
        verdict = "block"
    elif diff.verdict == SOURCE_ERROR or diff.limited or (conv.dml and diff.verdict == PASS):
        verdict = "unverified"  # nothing was compared, so this is neither a pass nor a mismatch
    elif diff.verdict != PASS:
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
        "next": todo if verdict == "unverified" and todo else WHY_NEXT,
    }
    return _emit(result, 1 if verdict in ("block", "mismatch", "unverified") else 0)


def cmd_eval(args) -> int:
    from querymem_relate import workload

    pair = find_pair(args.source, args.target)
    if pair is None:
        return _error("UNKNOWN_PAIR", f"No knowledge for {args.source} -> {args.target}.", f"Use one of: {', '.join(PAIRS)}.")
    for engine in (pair.source, pair.target):
        if not engines.available(engine):
            return _error("ENGINE_UNAVAILABLE", f"The {engine} engine is not installed.", engines.install_hint(engine))
    try:
        report = workload.run(Path(args.workload), pair, Path(args.store))
    except FileNotFoundError as e:
        return _error("NO_WORKLOAD", str(e), "Pass a workload directory, for example workload/chinook.")
    except engines.EngineError as e:
        return _error("ENGINE_START_FAILED", str(e), e.fix)
    except engines.SetupError as e:
        return _error("SETUP_ERROR", str(e), "Check the workload fixture.")
    name = f"report.{workload.SUFFIX[pair.source]}.json"
    # Only a run on the committed store may refresh the committed report. A run on another store
    # (the README demo uses a copy in /tmp) writes its report next to that store.
    on_default = Path(args.store).resolve() == graph.DEFAULT_STORE.resolve()
    out = Path(args.workload) / name if on_default else Path(args.store).resolve().parent / f"{Path(args.workload).name}.{name}"
    out.write_text(json.dumps(jsonable(report), indent=2, default=str, ensure_ascii=False) + "\n")
    differ = [{"query": q["name"], "bucket": q["bucket"], "rules": q["rules"], "traps": q["traps"]}
              for q in report["queries"] if q["bucket"] != "correct"]
    return _emit({"headline": report["headline"], "totals": report["totals"], "not_correct_with_plain_transpile": differ, "report": str(out)})


def _known_rule(rule_id: str, store: str | None = None):
    from querymem_relate import memory

    if store and Path(store).exists():
        conn = graph.connect(Path(store), read_only=True)
        try:
            return memory.find_rule(rule_id, conn)
        finally:
            conn.close()
    return memory.find_rule(rule_id)


def cmd_counterexample(args) -> int:
    from querymem_relate import memory

    if _known_rule(args.rule, args.store) is None:
        return _error("UNKNOWN_ID", f"No rule named {args.rule}.", "Use a rule id from `querymem check` output.")
    try:
        setup = Path(args.setup).read_text() if args.setup else ""
    except OSError as e:
        return _error("SETUP_NOT_FOUND", f"Cannot read --setup file {args.setup}: {e.strerror}.", "Pass a path to a SQL file.")
    out = memory.add_counterexample(Path(args.store), args.rule, args.sql, setup)
    out["next"] = f"Run `querymem audit {args.rule}` to re-check the rule against it."
    return _emit(out)


def cmd_audit(args) -> int:
    from querymem_relate import memory

    if _known_rule(args.rule, args.store) is None:
        return _error("UNKNOWN_ID", f"No rule named {args.rule}.", "Use a rule id from `querymem check` output.")
    try:
        report = memory.audit(Path(args.store), args.rule)
    except engines.EngineError as e:
        return _error("ENGINE_START_FAILED", str(e), e.fix)
    except FileNotFoundError as e:
        return _error("NO_WORKLOAD", f"{e}. Nothing was changed.", "Run from a checkout that has the workload, or re-run `querymem eval` on it.")
    if report["status"] == "quarantined":
        report["next"] = f"Run `querymem impact {args.rule}` to see every query that relied on it."
    return _emit(report, 1 if report["status"] == "quarantined" else 0)


def cmd_impact(args) -> int:
    from querymem_relate import memory

    if _known_rule(args.rule, args.store) is None:
        return _error("UNKNOWN_ID", f"No rule named {args.rule}.", "Use a rule id from `querymem check` output.")
    return _emit(memory.impact(Path(args.store), args.rule))


def cmd_propose_rule(args) -> int:
    from querymem_relate import memory
    from querymem_relate.knowledge import Test
    from querymem_relate.knowledge.template import TemplateError

    extra = [Test(sql) for sql in args.test or []]
    try:
        report = memory.propose_rule(
            Path(args.store), args.rule, args.match, args.rewrite, replaces=args.replaces,
            pair_name=f"{args.source}->{args.target}", summary=args.summary or "", extra=extra,
        )
    except TemplateError as e:
        return _error("BAD_TEMPLATE", str(e), "Use SQL with {name} placeholders, for example \"{x} LIKE {p}\".")
    except ValueError as e:
        return _error("BAD_PROPOSAL", str(e), "Pick a new rule id, and --replaces an existing rule or pass --test.")
    except engines.EngineError as e:
        return _error("ENGINE_START_FAILED", str(e), e.fix)
    if report["status"] == "trusted" and report.get("replaces"):
        report["next"] = f"Run `querymem impact {report['replaces']}` to see each affected query's history."
    return _emit(report, 0 if report["status"] == "trusted" else 1)


def cmd_demo(args) -> int:
    from querymem_relate import demo

    try:
        report = demo.run(Path(args.store))
    except engines.EngineError as e:
        return _error("ENGINE_START_FAILED", str(e), e.fix)
    if args.json:
        return _emit(report, 0 if report["ok"] else 1)
    print(demo.render(report))
    return 0 if report["ok"] else 1


def cmd_try(args) -> int:
    """Run a ready-made example on Chinook, three ways: SQLite, plain transpile on DuckDB, QueryMem."""
    import asyncio
    import sqlite3

    import duckdb

    from querymem_relate import examples, playground, workload

    if not args.example:
        return _emit({
            "examples": [{"id": e["id"], "title": e["title"], "shows": e["shows"], "sql": examples.render(e),
                          "change": e["value"], "try": e["try"], "run": f"querymem try {e['id']} --value \"{e['value']}\""}
                         for e in examples.EXAMPLES],
            "next": "Run one, change --value, or pass your own SQL with --sql. Chinook's tables: Artist, Album, Track, Genre, Customer, Invoice, InvoiceLine, Employee, Playlist.",
        })
    ex = examples.find(args.example)
    if ex is None and args.example != "custom":
        return _error("UNKNOWN_EXAMPLE", f"No example named {args.example}.", "Run `querymem try` to list them.")
    sql = args.sql if args.sql else examples.render(ex, args.value)
    fixture = (workload.PACKAGE_ROOT / "workload" / "chinook" / "chinook.sqlite.sql").read_text()
    src = sqlite3.connect(":memory:")
    src.executescript(fixture)
    tgt = duckdb.connect()
    for stmt in playground.duckdb_setup(fixture):
        tgt.execute(stmt)
    store = graph.connect(Path(args.store), read_only=True)
    conn = playground.GraphConn(lambda q, p: store.execute(q, p).data())

    async def run_target(q):
        return [list(r) for r in tgt.execute(q).fetchall()]

    try:
        out = asyncio.run(playground.check(sql, workload.ddl_only(fixture, "sqlite"), conn, lambda q: src.execute(q).fetchall(), run_target))
    finally:
        store.close()
    out = {"sql": sql, **out, "next": "Change --value and run it again, or `querymem why <id>` for the proof behind a rule or trap."}
    return _emit(out, 0 if out["verdict"] in ("safe", "rewrite", "warn") else 1)


def cmd_mcp(args) -> int:
    from querymem_relate import workload

    # Before the import, so the refusal is the same with or without the mcp extra.
    if args.write and Path(args.store).resolve() == (workload.PACKAGE_ROOT / graph.DEFAULT_STORE).resolve():
        return _error("COMMITTED_STORE", "--write would change the committed store.",
                      "Copy it and point the server at the copy: cp data/querymem.rl work.rl, then querymem --store work.rl mcp --write.")
    try:
        from querymem_relate import mcp_server
    except ImportError:
        return _error("MCP_UNAVAILABLE", "The MCP server needs the mcp extra.", "Run `uv sync --extra mcp`.")
    mcp_server.serve(args.store, args.write)
    return 0


def cmd_export_web(args) -> int:
    from querymem_relate import export

    counts = export.write(Path(args.out), Path(args.store))
    return _emit({"out": args.out, "snapshots": counts})


def cmd_learn(args) -> int:
    from querymem_relate import memory
    from querymem_relate.knowledge.learned import MatcherError

    pair = f"{args.source}->{args.target}"
    if find_pair(args.source, args.target) is None:
        return _error("UNKNOWN_PAIR", f"No knowledge for {pair}.", f"Use one of: {', '.join(PAIRS)}.")
    try:
        setup = Path(args.setup).read_text() if args.setup else ""
        report = memory.learn_trap(Path(args.store), args.trap, pair, args.matcher, args.repro, args.summary, query_id=args.query, setup=setup)
    except OSError as e:
        return _error("SETUP_NOT_FOUND", f"Cannot read --setup file {args.setup}: {e.strerror}.", "Pass a path to a SQL file.")
    except MatcherError as e:
        return _error("BAD_MATCHER", str(e), "Use node:<sqlglot class> (node:Mod), func:<NAME>, or type:<declared type> (type:TIMESTAMP).")
    except ValueError as e:
        return _error("BAD_PROPOSAL", str(e), "Pick a new trap id, and an existing workload query id if you pass --query.")
    except engines.EngineError as e:
        return _error("ENGINE_START_FAILED", str(e), e.fix)
    if report["status"] == "confirmed":
        report["next"] = "Run `querymem eval` on the workload again: the query moves from unexplained to explained."
    return _emit(report, 0 if report["status"] == "confirmed" else 1)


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
    s = sub.add_parser("seed", help="Verify the built-in knowledge on the real engines and rebuild the store.")
    s.add_argument("--allow-partial", action="store_true", help="Seed even if an engine is missing, dropping that pair's knowledge.")
    s.set_defaults(fn=cmd_seed)
    c = sub.add_parser("check", help="Convert one query to DuckDB and verify it on both engines.")
    c.add_argument("sql")
    c.add_argument(
        "--from", dest="source", default="sqlite", choices=sorted({p.source for p in PAIRS.values()}),
        help="Source dialect (default: sqlite). postgres needs `uv sync --extra postgres`.",
    )
    c.add_argument("--to", dest="target", default="duckdb", choices=sorted({p.target for p in PAIRS.values()}), help="Target dialect (default: duckdb).")
    c.add_argument("--setup", help="File in the source dialect with the CREATE TABLE and INSERT statements the query needs.")
    c.set_defaults(fn=cmd_check)
    e = sub.add_parser("eval", help="Run a query workload and report what plain transpile gets wrong.")
    e.add_argument("workload", help="Workload directory, for example workload/chinook.")
    e.add_argument("--from", dest="source", default="sqlite", choices=sorted({p.source for p in PAIRS.values()}))
    e.add_argument("--to", dest="target", default="duckdb", choices=sorted({p.target for p in PAIRS.values()}))
    e.set_defaults(fn=cmd_eval)
    ce = sub.add_parser("counterexample", help="Add a test that a rule must pass. Run `audit` next.")
    ce.add_argument("rule")
    ce.add_argument("sql")
    ce.add_argument("--setup", help="File in the source dialect with the tables the test reads.")
    ce.set_defaults(fn=cmd_counterexample)
    au = sub.add_parser("audit", help="Re-run a rule's tests; quarantine it and re-check what used it if one fails.")
    au.add_argument("rule")
    au.set_defaults(fn=cmd_audit)
    im = sub.add_parser("impact", help="Show every query whose conversion used a rule, before and after re-checks.")
    im.add_argument("rule")
    im.set_defaults(fn=cmd_impact)
    pr = sub.add_parser("propose-rule", help="Verify a template rule; if it replaces a rule, re-check what that rule affected.")
    pr.add_argument("rule", help="New rule id, for example R-LIKE-ASCII-FOLD.")
    pr.add_argument("--match", required=True, help="Source-dialect SQL with {name} placeholders.")
    pr.add_argument("--rewrite", required=True, help="Target-dialect SQL using the same placeholders.")
    pr.add_argument("--replaces", help="A rule this one replaces. Its tests, counterexamples included, become this rule's tests.")
    pr.add_argument("--test", action="append", help="Extra test SQL in the source dialect. Repeat for more.")
    pr.add_argument("--summary")
    pr.add_argument("--from", dest="source", default="sqlite", choices=sorted({p.source for p in PAIRS.values()}))
    pr.add_argument("--to", dest="target", default="duckdb", choices=sorted({p.target for p in PAIRS.values()}))
    pr.set_defaults(fn=cmd_propose_rule)
    mc = sub.add_parser("mcp", help="Run a stdio MCP server: check, why, impact, results; with --write also counterexample, audit, propose_rule, learn.")
    mc.add_argument("--write", action="store_true", help="Let the agent add tests, rules, and traps. The engines still verify each one.")
    mc.set_defaults(fn=cmd_mcp)
    ew = sub.add_parser("export-web", help="Write the graph and the demo's states as JSON for the website (overview and playground).")
    ew.add_argument("--out", default="docs/graph.json")
    ew.set_defaults(fn=cmd_export_web)
    dm = sub.add_parser("demo", help="Run the whole arc on a temp copy of the store: numbers, quarantine, blast radius, replacement.")
    dm.add_argument("--json", action="store_true", help="Print the raw results as JSON.")
    dm.set_defaults(fn=cmd_demo)
    le = sub.add_parser("learn", help="Verify a trap for a mismatch no trap explains, and record it.")
    le.add_argument("trap", help="New trap id, for example T-MOD-FRACTION.")
    le.add_argument("--matcher", required=True, help="node:<sqlglot class> (node:Mod), func:<NAME> (func:JULIANDAY), or type:<declared type> (type:TIMESTAMP).")
    le.add_argument("--repro", required=True, help="Minimal source SQL where the engines disagree.")
    le.add_argument("--summary", required=True, help="What differs, in one sentence.")
    le.add_argument("--setup", help="File in the source dialect with the tables the repro reads.")
    le.add_argument("--query", help="The workload query it was learned from, for example chinook:sqlite->duckdb:genre_share_percent.")
    le.add_argument("--from", dest="source", default="sqlite", choices=sorted({p.source for p in PAIRS.values()}))
    le.add_argument("--to", dest="target", default="duckdb", choices=sorted({p.target for p in PAIRS.values()}))
    le.set_defaults(fn=cmd_learn)
    tr = sub.add_parser("try", help="List ready-made examples on Chinook, or run one three ways: SQLite, plain transpile, QueryMem.")
    tr.add_argument("example", nargs="?", help="An example id from `querymem try`, or `custom` with --sql.")
    tr.add_argument("--value", help="Replace the example's one changeable value.")
    tr.add_argument("--sql", help="Your own SQLite query on the Chinook tables.")
    tr.set_defaults(fn=cmd_try)
    w = sub.add_parser("why", help="Show the tests and runs behind a rule, trap, or gate.")
    w.add_argument("id")
    w.set_defaults(fn=cmd_why)
    args = ap.parse_args(argv)
    if _sink.get() is None:
        engines.install_signal_handlers()  # not from MCP tool calls, which run off the main thread
    try:
        return args.fn(args)
    except KeyboardInterrupt:
        return _emit({"error": {"code": "INTERRUPTED", "message": "Interrupted.", "fix": "Run the command again."}}, 130)


if __name__ == "__main__":
    sys.exit(main())
