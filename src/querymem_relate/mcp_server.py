"""`querymem mcp`: a stdio MCP server so a coding agent can use the graph (LLD-06).

Every tool returns exactly the JSON the CLI command prints, because it runs the same command
through `cli.call`. By default the tools are read-only. With `--write`, the agent can also teach
the memory: counterexample, audit, propose_rule, and learn. It still cannot make anything trusted
by saying so. Each of those commands runs the engines, and only what they confirm is trusted.
`--write` refuses the committed store, so the agent works on its own copy.

Add it to Claude Code from the repo root:

    claude mcp add querymem -- uv run --extra mcp querymem mcp
    cp data/querymem.rl work.rl
    claude mcp add querymem-learn -- uv run --extra mcp querymem --store work.rl mcp --write
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from mcp.server.mcpserver import MCPServer

from querymem_relate import cli, workload

INSTRUCTIONS = (
    "QueryMem checks SQL migrations (SQLite or PostgreSQL to DuckDB) against real engines and keeps "
    "proof-carrying knowledge in a Relate graph. Before you hand back migrated SQL, call `check` on it. "
    "Trust its verdict: rewrite or safe means the rows matched on both engines; warn, mismatch, block, "
    "or unverified means look at the traps, gates, and verification fields. Call `why` on any id to see "
    "the tests and runs behind it, and `impact` on a rule to see every report that relied on it."
)
WRITE_INSTRUCTIONS = (
    " You can also teach it. If `check` shows a mismatch that no trap explains, find a minimal repro and "
    "call `learn` with a matcher. If a trusted rule is wrong for some input, call `counterexample` and then "
    "`audit`, then `impact` to see what broke, then `propose_rule` with a SQL template that replaces it. "
    "The engines verify every proposal; a rejected one is recorded, not applied."
)


def build(store: str, write: bool = False) -> MCPServer:
    server = MCPServer("querymem", instructions=INSTRUCTIONS + (WRITE_INSTRUCTIONS if write else ""))

    def run(argv: list[str]) -> dict:
        code, out = cli.call(["--store", store, *argv])
        return {"exit_code": code, **out}

    def run_with_setup(argv: list[str], setup_sql: str) -> dict:
        if not setup_sql.strip():
            return run(argv)
        with tempfile.TemporaryDirectory(prefix="querymem-mcp-") as tmp:
            f = Path(tmp) / "setup.sql"
            f.write_text(setup_sql)
            return run([*argv, "--setup", str(f)])

    @server.tool()
    def check(sql: str, source: str = "sqlite", setup_sql: str = "") -> dict:
        """Convert one query to DuckDB and verify it on both engines.

        source is "sqlite" or "postgres". setup_sql holds the CREATE TABLE and INSERT statements the
        query reads, in the source dialect. The result has a verdict, the DuckDB SQL, every rule, trap,
        and gate that applied with its evidence, and the rows both engines returned.
        """
        return run_with_setup(["check", sql, "--from", source], setup_sql)

    @server.tool()
    def why(id: str) -> dict:  # noqa: A002 - matches the CLI's argument name
        """Every test and engine run behind one rule, trap, or gate id, for example R-LIKE-ILIKE."""
        return run(["why", id])

    @server.tool()
    def impact(rule: str) -> dict:
        """Every workload query whose conversion used the rule, with each query's verdict history
        across re-checks (for example PASS -> MISMATCH -> PASS)."""
        return run(["impact", rule])

    @server.tool()
    def results() -> dict:
        """The measured Chinook results per dialect pair: how often plain transpile returns different
        rows or fails, and how many QueryMem fixes, explains, or breaks."""
        out = {}
        for suffix in ("sqlite", "pg"):
            f = workload.PACKAGE_ROOT / "workload" / "chinook" / f"report.{suffix}.json"
            if f.is_file():
                r = json.loads(f.read_text())
                out[r["pair"]] = {"headline": r["headline"], "totals": r["totals"]}
        return out

    if not write:
        return server

    @server.tool()
    def counterexample(rule: str, sql: str, setup_sql: str = "") -> dict:
        """Add a test that a rule must pass: source SQL where you think the rule gives wrong rows.
        Nothing changes status until you call `audit` on the rule."""
        return run_with_setup(["counterexample", rule, sql], setup_sql)

    @server.tool()
    def audit(rule: str) -> dict:
        """Re-run every test of a rule on both engines. If one fails, the rule is quarantined and every
        recorded conversion that used it is re-checked without it."""
        return run(["audit", rule])

    @server.tool()
    def propose_rule(rule: str, match: str, rewrite: str, replaces: str = "", summary: str = "",
                     tests: list[str] | None = None, source: str = "sqlite") -> dict:
        """Propose a rewrite rule as a SQL template, for example match "{x} LIKE {p}" and rewrite
        "lower({x}) LIKE lower({p})". With replaces, it must pass every test of that rule, counterexamples
        included, and then deprecates it. Otherwise pass tests. It is trusted only if the engines agree."""
        argv = ["propose-rule", rule, "--match", match, "--rewrite", rewrite, "--from", source]
        if replaces:
            argv += ["--replaces", replaces]
        if summary:
            argv += ["--summary", summary]
        for sql in tests or []:
            argv += ["--test", sql]
        return run(argv)

    @server.tool()
    def learn(trap: str, matcher: str, repro: str, summary: str, query: str = "", source: str = "sqlite",
              setup_sql: str = "") -> dict:
        """Record a trap for a mismatch no trap explains. matcher is node:<sqlglot class> (node:Mod for %),
        func:<NAME> (func:HEX), or type:<declared type> (type:TIMESTAMP, needs setup_sql). repro is minimal source SQL where the engines disagree. query is the
        workload query id it came from, if any. It is confirmed only if the repro mismatches twice and the
        matcher fires on the repro and on the query."""
        argv = ["learn", trap, "--matcher", matcher, "--repro", repro, "--summary", summary, "--from", source]
        if query:
            argv += ["--query", query]
        return run_with_setup(argv, setup_sql)

    return server


def serve(store: str, write: bool = False) -> None:
    import logging

    logging.getLogger("pgserver").setLevel(logging.WARNING)  # its INFO lines would flood the client's stderr
    build(str(Path(store).resolve()), write).run("stdio")
