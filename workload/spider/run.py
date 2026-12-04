"""Evaluate QueryMem on a prepared Spider split and write workload/spider/report.<split>.json.

    uv run python workload/spider/prepare.py --split dev
    uv run python workload/spider/run.py --split dev [--out report.dev.json]

Each database is one workload, run like `querymem eval` but without recording conversions, so the
committed store stays Chinook only. The report has the totals, the totals per database, and every
query with its bucket, the rules, traps, and gates that applied, and both SQL texts.
"""

from __future__ import annotations

import argparse
import collections
import json
import time
from pathlib import Path

from querymem_relate import graph, workload
from querymem_relate.knowledge import PAIRS

HERE = Path(__file__).parent
CACHE = Path.home() / ".cache" / "querymem-spider"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--split", default="dev")
    ap.add_argument("--out")
    ap.add_argument("--store", default=str(graph.DEFAULT_STORE))
    args = ap.parse_args()
    pair = PAIRS["sqlite->duckdb"]
    dbs = sorted(p for p in (CACHE / args.split).iterdir() if p.is_dir())
    if not dbs:
        raise SystemExit(f"run workload/spider/prepare.py --split {args.split} first")
    t0 = time.time()
    totals, per_db, queries = collections.Counter(), {}, []
    skipped = {}
    for d in dbs:
        try:
            r = workload.run(d, pair, Path(args.store), record=False)
        except Exception as e:  # noqa: BLE001 - a schema the converter cannot read is a finding, not a crash
            n = (d / "queries.sqlite.sql").read_text().count("-- name:")
            skipped[d.name] = {"queries": n, "error": str(e).splitlines()[0][:200]}
            print(f"skipped {d.name}: {skipped[d.name]['error']}")
            continue
        totals.update(r["totals"])
        per_db[d.name] = r["totals"]
        queries += [{"db": d.name, **q} for q in r["queries"]]
    t = {b: totals.get(b, 0) for b in workload.BUCKETS}
    valid = len(queries) - t["invalid_query"]
    drift = sum(v for k, v in t.items() if k.startswith("silent_drift"))
    loud = sum(v for k, v in t.items() if k.startswith("loud_failure"))

    def s(*suf):
        return sum(t[f"{k}_{x}"] for k in ("silent_drift", "loud_failure") for x in suf)

    lost = sum(v["queries"] for v in skipped.values())
    headline = (
        f"{valid} Spider {args.split} queries on {len(dbs) - len(skipped)} databases ({t['invalid_query']} more do not run on SQLite). "
        f"Plain transpile: {drift} run but return different rows, {loud} fail. QueryMem fixes {s('fixed_by_rule')} with verified rules "
        f"and {s('fixed_by_types')} by typed conversion, explains {s('explained')}, leaves {s('unexplained')} unexplained, "
        f"and breaks {t['broken_by_querymem']}."
    )
    if skipped:
        headline += f" {len(skipped)} databases ({lost} queries) were skipped: their fixture did not load (see skipped in the report)."
    ties = sum(1 for q in queries if q.get("ties"))
    headline += (f" {ties} count as the same because the engines kept different rows that tie under ORDER BY, "
                 "which SQL allows; the source engine checks each one.")
    used = collections.Counter(x for q in queries for x in q["rules"] + q["traps"] + q["gates"])
    report = {"split": args.split, "pair": pair.name, "headline": headline, "totals": t, "ties": ties,
              "used": dict(used.most_common()), "databases": per_db, "skipped": skipped, "seconds": round(time.time() - t0), "queries": queries}
    out = Path(args.out) if args.out else HERE / f"report.{args.split}.json"
    out.write_text(json.dumps(report, indent=1, ensure_ascii=False, default=str))
    print(headline)
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
