"""Learned traps: a matcher from a fixed vocabulary, never code (LLD-05).

A matcher is a string a person or a model can write and a reviewer can read:

    node:Mod          any sqlglot node of that class (here: the % operator)
    node:Hex          a modeled function, by its sqlglot class
    func:JULIANDAY    a function sqlglot does not model, by name
    type:TIMESTAMP    a column whose declared type (from the setup schema) starts with that name

Classes are checked against sqlglot's expression classes, so a typo is an error, not a silent no-op.
"""

from __future__ import annotations

import re
from typing import Callable

from sqlglot import exp

from querymem_relate.knowledge.base import Test, Trap, is_func

_SPEC = re.compile(r"^(node|func|type):([A-Za-z_][A-Za-z0-9_]*)$")


class MatcherError(ValueError):
    pass


def compile_matcher(spec: str) -> Callable[[exp.Expression], bool]:
    m = _SPEC.match(spec.strip())
    if not m:
        raise MatcherError(f"matcher must be node:<sqlglot class>, func:<NAME>, or type:<NAME>, got {spec!r}")
    kind, name = m.groups()
    if kind == "func":
        return lambda n, name=name.upper(): is_func(n, name)
    if kind == "type":
        return lambda n, name=name.upper(): isinstance(n, exp.Column) and str(n.meta.get("declared_type", "")).upper().startswith(name)
    cls = getattr(exp, name, None)
    if not (isinstance(cls, type) and issubclass(cls, exp.Expression)):
        raise MatcherError(f"sqlglot has no expression class {name!r}")
    return lambda n, cls=cls: isinstance(n, cls)


def learned_trap(trap_id: str, summary: str, matcher: str, repro: str, setup: str = "") -> Trap:
    return Trap(trap_id, summary, compile_matcher(matcher), [Test(repro, setup)])
