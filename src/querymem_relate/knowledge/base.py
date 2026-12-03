"""Types and helpers shared by every dialect pair's knowledge.

Nothing in a knowledge module is trusted as written. `querymem seed` runs every test on both
engines and writes the outcome to the graph. A rule is trusted only if its rewrite passes and the
converter without it fails at least one test. A trap is confirmed only if the engines really
disagree. A gate is confirmed only if the plain transpile fails on the target.

Classification (from QueryMem): a deterministic rewrite that is always correct is a rule. A
construct with no target equivalent is a gate. A difference that depends on the data is a trap.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from sqlglot import exp

INT_TYPES = {exp.DataType.Type.INT, exp.DataType.Type.BIGINT, exp.DataType.Type.SMALLINT, exp.DataType.Type.TINYINT}
FRACTIONAL_TYPES = {exp.DataType.Type.DOUBLE, exp.DataType.Type.FLOAT, exp.DataType.Type.DECIMAL}


def _is(node: exp.Expression, types: set) -> bool:
    return node.type is not None and node.type.this in types


def _func(node: exp.Expression, name: str) -> bool:
    return isinstance(node, exp.Anonymous) and node.name.upper() == name


@dataclass
class Test:
    __test__ = False  # not a pytest test class
    sql: str
    setup: str = ""
    ordered: bool = False


@dataclass
class Rule:
    id: str
    summary: str
    match: Callable[[exp.Expression], bool]
    rewrite: Callable[[exp.Expression], exp.Expression]
    tests: list[Test]
    warns: list[str] = field(default_factory=list)  # trap ids that still apply after the rewrite


@dataclass
class Trap:
    id: str
    summary: str
    match: Callable[[exp.Expression], bool]
    tests: list[Test]


@dataclass
class Gate:
    id: str
    summary: str
    suggestion: str
    keyword: str  # upper-case token in the source SQL
    tests: list[Test]




@dataclass
class Pair:
    source: str
    target: str
    rules: list[Rule]
    traps: list[Trap]
    gates: list[Gate]

    @property
    def name(self) -> str:
        return f"{self.source}->{self.target}"
