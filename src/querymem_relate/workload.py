"""Run a query workload on one pair and measure what plain transpile gets wrong (LLD-03).

A workload directory holds the fixture (`<directory name>.<suffix>.sql`, or `.sql.gz` for a large
one) and the queries (`queries.<suffix>.sql`). Each query has a `-- name:` line and an `-- intent:`
line.

Every query runs twice in the same loaded sessions: the plain `sqlglot.transpile` output, and the
QueryMem conversion. Each is compared with the source engine, and the pair of results decides the
query's bucket.
"""

from __future__ import annotations

import datetime
import gzip
import os
import re
import uuid
from dataclasses import dataclass
from pathlib import Path

from querymem_relate import engines, graph
from querymem_relate.convert import convert, parse, tie_probe
from querymem_relate.differential import MISMATCH, PASS, SOURCE_ERROR, TARGET_ERROR, DiffResult, differential_check, only_ties
from querymem_relate.knowledge import Pair

SUFFIX = {"sqlite": "sqlite", "postgres": "pg"}
NAME = re.compile(r"^--\s*name:\s*(\S+)\s*$", re.MULTILINE)


def fixture(workload: Path, source: str) -> Path:
    """The workload's fixture for a source dialect: `<directory name>.<suffix>.sql`, or the same
    name with `.gz`. Raises FileNotFoundError naming the expected file."""
    w = Path(workload).resolve()
    plain = w / f"{w.name}.{SUFFIX[source]}.sql"
    for f in (plain, plain.with_name(plain.name + ".gz")):
        if f.is_file():
            return f
    raise FileNotFoundError(f"workload fixture {plain} (or {plain.name}.gz) not found")


def read_fixture(workload: Path, source: str) -> str:
    f = fixture(workload, source)
    return gzip.decompress(f.read_bytes()).decode("utf-8") if f.suffix == ".gz" else f.read_text()


def read_target_fixture(workload: Path, target: str) -> str | None:
    """The workload's own schema and data for the target (`<dir>.<target>.sql[.gz]`), or None to
    transpile the source fixture. A migration chooses target types; Spider's are derived from the data."""
    w = Path(workload).resolve()
    plain = w / f"{w.name}.{target}.sql"
    for f in (plain, plain.with_name(plain.name + ".gz")):
        if f.is_file():
            return gzip.decompress(f.read_bytes()).decode("utf-8") if f.suffix == ".gz" else f.read_text()
    return None


@dataclass
class Query:
    name: str
    intent: str
    sql: str


def parse_queries(text: str) -> list[Query]:
    """Split a query file on `-- name:` lines. The SQL is everything up to the next name, without
    comment lines and the trailing semicolon."""
    out = []
    starts = list(NAME.finditer(text))
    for i, m in enumerate(starts):
        block = text[m.end(): starts[i + 1].start() if i + 1 < len(starts) else len(text)]
        lines = block.strip().splitlines()
        intent = next((ln.split(":", 1)[1].strip() for ln in lines if ln.strip().startswith("-- intent:")), "")
        sql = "\n".join(ln for ln in lines if not ln.strip().startswith("--")).strip().rstrip(";").strip()
        out.append(Query(m.group(1), intent, sql))
    return out


def ddl_only(setup: str, dialect: str) -> str:
    """The CREATE and ALTER statements of a fixture. Conversion needs only the column types and
    primary keys, and parsing thousands of INSERTs for every query would dominate the run."""
    return ";\n".join(s.sql(dialect=dialect) for s in parse(setup, dialect) if s.key in ("create", "alter"))


BUCKETS = (
    "correct",
    "silent_drift_fixed_by_rule",
    "silent_drift_fixed_by_types",
    "silent_drift_explained",
    "silent_drift_unexplained",
    "loud_failure_fixed_by_rule",
    "loud_failure_fixed_by_types",
    "loud_failure_explained",
    "loud_failure_unexplained",
    "broken_by_querymem",
    "invalid_query",
)


def bucket(plain: DiffResult, ours: DiffResult, rules: list[str], traps: list[str], gates: list[str]) -> str:
    """A fix is credited to a rule only when a verified rule applied. Otherwise the converter's
    typed conversion (sqlglot with the setup schema) did it. An explanation is a confirmed trap or
    gate that fired. That is a correlation, so the report lists the rows for a person to check.
    A trap predicts different rows, not an error, so it explains a conversion that runs and returns
    different rows (even if plain transpile had failed), and only a gate explains an error."""
    if plain.verdict == SOURCE_ERROR:
        return "invalid_query"
    if plain.verdict == PASS:
        return "correct" if ours.verdict == PASS else "broken_by_querymem"
    kind = "silent_drift" if plain.verdict == MISMATCH else "loud_failure"
    if ours.verdict == PASS:
        return f"{kind}_fixed_by_rule" if rules else f"{kind}_fixed_by_types"
    explains = traps or gates if ours.verdict == MISMATCH else gates
    return f"{kind}_explained" if explains else f"{kind}_unexplained"


def _root(store: Path) -> Path:
    """The repo root, taken as the parent of the store's directory (data/querymem.rl)."""
    return Path(store).resolve().parent.parent


def stored_path(workload: Path, store: Path) -> str:
    """Workload path as recorded in the graph: relative to the repo root when inside it, so the
    committed store holds no machine-specific path and works from any working directory."""
    w, root = Path(workload).resolve(), _root(store)
    return os.path.relpath(w, root) if w.is_relative_to(root) else str(w)


PACKAGE_ROOT = Path(__file__).resolve().parents[2]  # the checkout this package runs from


def resolve_path(path: str, store: Path) -> Path:
    """Find a recorded workload path: relative to the store's repo, the working directory, or the
    checkout this package runs from. A store copied elsewhere (the README demo uses /tmp) still
    finds the workload."""
    p = Path(path)
    if p.is_absolute():
        return p
    for base in (_root(store), Path.cwd(), PACKAGE_ROOT):
        if (base / p).is_dir():
            return base / p
    return _root(store) / p


def _ties(src, sql: str, pair: Pair, result: DiffResult) -> bool:
    """True if a MISMATCH is only ties under ORDER BY (differential.only_ties)."""
    probe = tie_probe(sql, pair.source)
    # Same row count first: only_ties checks which rows, and an empty answer is a prefix of anything.
    if probe is None or not isinstance(result.target, list) or len(result.target) != len(result.source):
        return False
    try:
        full = src(probe[0])
    except Exception:  # noqa: BLE001 - no probe, no tie verdict
        return False
    width = probe[1]
    if probe[3] and len({tuple(r[:width]) for r in full}) != len(full):
        return False  # DISTINCT, and an output row has more than one sort key: no defined order to check
    return only_ties(full, width, probe[2], result.target, pair.strict_types)


def run(workload: Path, pair: Pair, store: Path = graph.DEFAULT_STORE, *, record: bool = True) -> dict:
    """Run the workload. With `record`, write the workload, its queries, and one conversion per
    query to the graph, replacing the previous eval's conversions for this pair (LLD-04)."""
    suffix = SUFFIX[pair.source]
    setup = read_fixture(workload, pair.source)
    queries = parse_queries((workload / f"queries.{suffix}.sql").read_text())
    ddl = ddl_only(setup, pair.source)

    conn = graph.connect(store, read_only=not record)
    from querymem_relate.memory import known_traps, trusted_rules  # memory imports this module

    status = graph.statuses(conn, pair.source, pair.target)
    trusted = trusted_rules(conn, pair)
    learned = known_traps(conn, pair)
    at = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    versions = engines.engine_versions(pair.source, pair.target)

    rows = []
    # One loaded session for the whole workload, with a budget sized for every query.
    budget = engines.CHECK_TIMEOUT_S * (2 * len(queries) + 1)
    target_setup = read_target_fixture(workload, pair.target)
    target_ddl = ddl_only(target_setup, pair.target) if target_setup is not None else None
    with engines.executors(pair.source, pair.target, setup, check_timeout=budget, target_setup=target_setup) as (src, tgt):
        for q in queries:
            conv = convert(q.sql, pair, ddl, rules=trusted, traps=learned, target_setup=target_ddl)
            # With a target fixture, the setup is not converted, so what its DDL matched does not apply.
            skip = set(conv.from_setup) if target_setup is not None else set()
            traps = [t for t in conv.traps if status.get(t) == "confirmed" and t not in skip]
            gates = [g for g in conv.gates if status.get(g) == "confirmed" and g not in skip]
            kw = {"order_keys": conv.order_keys, "strict": pair.strict_types}
            plain = differential_check(src, tgt, q.sql, conv.naive_sql, **kw)
            ours = differential_check(src, tgt, q.sql, conv.target_sql, **kw)
            ties = [r for r in (plain, ours) if r.verdict == MISMATCH and _ties(src, q.sql, pair, r)]
            for r in ties:
                r.verdict = PASS  # the engines kept different tied rows; both answers are valid
            rows.append({
                "name": q.name,
                "intent": q.intent,
                "bucket": bucket(plain, ours, conv.rules, traps, gates),
                **({"ties": True} if ties else {}),
                "plain": plain.verdict,
                "querymem": ours.verdict,
                "rules": conv.rules,
                "traps": traps,
                "gates": gates,
                "plain_sql": conv.naive_sql,
                "target_sql": conv.target_sql,
                **({"source_error": engines.sanitize(plain.source)} if plain.verdict == SOURCE_ERROR else {}),
                **({"plain_error": engines.sanitize(plain.target)} if plain.verdict == TARGET_ERROR else {}),
                "_run": {"verdict": ours.verdict, "source": ours.source, "target": ours.target, "engines": versions},
            })

    if record:
        wid = workload.name
        graph.add_workload(conn, wid, stored_path(workload, store))
        for q, r in zip(queries, rows, strict=True):
            qid = f"{wid}:{pair.name}:{q.name}"
            graph.add_query(conn, wid, qid, q.name, q.intent, q.sql, pair.name)
            previous = graph.current_conversion(conn, qid)
            new_id = f"{qid}@{at}#{uuid.uuid4().hex[:8]}"
            graph.add_conversion(
                conn, new_id, qid, pair.name, r["target_sql"], r["querymem"], r["bucket"], at,
                r["rules"], r["traps"] + r["gates"], r["_run"],
            )
            if previous:
                # Keep history: a re-run revises the last result, so a quarantine's blast radius survives it.
                graph.revise(conn, previous, new_id)
    conn.close()
    for r in rows:
        del r["_run"]

    totals = {b: sum(r["bucket"] == b for r in rows) for b in BUCKETS}
    valid = len(rows) - totals["invalid_query"]

    def sum_of(*suffixes: str) -> int:
        return sum(totals[f"{k}_{s}"] for k in ("silent_drift", "loud_failure") for s in suffixes)

    drift = sum(totals[b] for b in BUCKETS if b.startswith("silent_drift"))
    loud = sum(totals[b] for b in BUCKETS if b.startswith("loud_failure"))
    headline = (
        f"{valid} queries on {pair.name}. Plain transpile: {drift} run but return different rows, {loud} fail. "
        f"QueryMem fixes {sum_of('fixed_by_rule')} with verified rules and {sum_of('fixed_by_types')} by typed conversion, "
        f"explains {sum_of('explained')} with a confirmed trap or gate, leaves {sum_of('unexplained')} unexplained, "
        f"and breaks {totals['broken_by_querymem']}."
    )
    return {"pair": pair.name, "workload": workload.name, "headline": headline, "totals": totals, "queries": rows}
