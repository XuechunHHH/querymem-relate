from querymem_relate.knowledge import postgres_duckdb, sqlite_duckdb
from querymem_relate.knowledge.base import Gate, Pair, Rule, Test, Trap

PAIRS: dict[str, Pair] = {p.name: p for p in (sqlite_duckdb.PAIR, postgres_duckdb.PAIR)}


def pair(source: str, target: str) -> Pair | None:
    return PAIRS.get(f"{source}->{target}")


__all__ = ["PAIRS", "Gate", "Pair", "Rule", "Test", "Trap", "pair"]
