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


def is_type(node: exp.Expression, types: set) -> bool:
    return isinstance(node, exp.Expression) and node.type is not None and node.type.this in types


def is_func(node: exp.Expression, *names: str) -> bool:
    """A function sqlglot does not model, by name."""
    return isinstance(node, exp.Anonymous) and node.name.upper() in names


@dataclass
class Test:
    __test__ = False  # not a pytest test class
    sql: str
    setup: str = ""


@dataclass
class Rule:
    id: str
    summary: str
    match: Callable[[exp.Expression], bool]
    rewrite: Callable[[exp.Expression], exp.Expression]
    tests: list[Test]
    warns: list[str] = field(default_factory=list)  # trap ids that still apply after the rewrite
    # Tests the rule must not fire on, because the input is already correct. Seed rejects a rule
    # that fires on any of them or whose untouched conversion fails there.
    ignores: list[Test] = field(default_factory=list)


@dataclass
class Trap:
    id: str
    summary: str
    match: Callable[[exp.Expression], bool]
    tests: list[Test]
    ddl: bool = False  # also matched against --setup DDL, for column types the query reads


@dataclass
class Gate:
    id: str
    summary: str
    suggestion: str
    match: Callable[[exp.Expression], bool]  # matched on the parsed AST, never on raw text
    tests: list[Test]


@dataclass
class Pair:
    source: str
    target: str
    rules: list[Rule]
    traps: list[Trap]
    gates: list[Gate]
    # Both engines have real bool, date, timestamp, and bytes types, so results compare them strictly.
    strict_types: bool = False

    @property
    def name(self) -> str:
        return f"{self.source}->{self.target}"
