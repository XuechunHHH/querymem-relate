"""`querymem mcp`: a stdio MCP server so a coding agent can use the graph (LLD-06).

Every tool is read-only and returns exactly the JSON the CLI command prints, because it runs the
same command through `cli.call`. Commands that change trust (counterexample, audit, propose-rule)
are not exposed, so an agent cannot change what is trusted without a person.

Add it to Claude Code from the repo root:

    claude mcp add querymem -- uv run --extra mcp querymem mcp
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


def build(store: str) -> MCPServer:
    server = MCPServer("querymem", instructions=INSTRUCTIONS)

    def run(argv: list[str]) -> dict:
        code, out = cli.call(["--store", store, *argv])
        return {"exit_code": code, **out}

    @server.tool()
    def check(sql: str, source: str = "sqlite", setup_sql: str = "") -> dict:
        """Convert one query to DuckDB and verify it on both engines.

        source is "sqlite" or "postgres". setup_sql holds the CREATE TABLE and INSERT statements the
        query reads, in the source dialect. The result has a verdict, the DuckDB SQL, every rule, trap,
        and gate that applied with its evidence, and the rows both engines returned.
        """
        argv = ["check", sql, "--from", source]
        if not setup_sql.strip():
            return run(argv)
        with tempfile.TemporaryDirectory(prefix="querymem-mcp-") as tmp:
            f = Path(tmp) / "setup.sql"
            f.write_text(setup_sql)
            return run([*argv, "--setup", str(f)])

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

    return server


def serve(store: str) -> None:
    import logging

    logging.getLogger("pgserver").setLevel(logging.WARNING)  # its INFO lines would flood the client's stderr
    build(str(Path(store).resolve())).run("stdio")
