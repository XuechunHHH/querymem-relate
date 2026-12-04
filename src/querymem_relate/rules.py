"""Which rules and traps apply, read from the graph. Needs only a connection with execute(), so the
browser playground can pass one backed by Relate WASM."""

from __future__ import annotations

from querymem_relate import graph
from querymem_relate.knowledge import Pair, Rule
from querymem_relate.knowledge.learned import learned_trap
from querymem_relate.knowledge.template import template_rule


def trusted_rules(conn, pair: Pair) -> list[Rule]:
    """Every rule `check` and `eval` may apply: trusted code rules and trusted proposed rules."""
    status = graph.statuses(conn, pair.source, pair.target)
    rules = [r for r in pair.rules if status.get(r.id) == "trusted"]
    for r in graph.proposed_rules(conn, pair.source, pair.target):
        if r["status"] == "trusted":
            rules.append(template_rule(r["id"], r["summary"], r["match"], r["rewrite"], pair.source, pair.target, []))
    return rules


def known_traps(conn, pair: Pair) -> list:
    """Learned traps from the graph, to pass to convert() next to the pair's code traps."""
    return [learned_trap(t["id"], t["summary"], t["matcher"], t["repro"] or "") for t in graph.learned_traps(conn, pair.source, pair.target)]
