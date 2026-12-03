"""Template rules: rewrites written as SQL with {name} placeholders, so a proposal is data, not code.

    match:   "{x} LIKE {p}"                       (source dialect)
    rewrite: "translate({x}, 'A..Z', 'a..z') LIKE translate({p}, 'A..Z', 'a..z')"   (target dialect)

A node matches when it has the template's structure. A placeholder binds any subexpression, and a
placeholder used twice must bind equal expressions. The rewrite substitutes copies of the bound
subexpressions.

A template for a negatable predicate (LIKE, ILIKE, IN, BETWEEN) also covers its NOT form, which
sqlglot keeps as the same node with negate=True. The rewrite is then wrapped in NOT (...). That is
equivalent, NULL included: NOT NULL is NULL.
"""

from __future__ import annotations

import re

import sqlglot
from sqlglot import exp

from querymem_relate.knowledge.base import Rule, Test

_PLACEHOLDER = re.compile(r"\{([a-z][a-z0-9_]*)\}")
_MARK = "__qm_{}__"
_UNMARK = re.compile(r"^__qm_([a-z][a-z0-9_]*)__$")


class TemplateError(ValueError):
    pass


def parse_template(text: str, dialect: str) -> exp.Expression:
    sql = _PLACEHOLDER.sub(lambda m: _MARK.format(m.group(1)), text)
    try:
        tree = sqlglot.parse_one(sql, read=dialect)
    except sqlglot.errors.SqlglotError as e:
        raise TemplateError(f"template does not parse as {dialect}: {e}") from None
    # A bare expression parses as itself; unwrap a SELECT that sqlglot may add around it.
    if isinstance(tree, exp.Select) and len(tree.expressions) == 1 and not tree.args.get("from_"):
        tree = tree.expressions[0]
    return tree


def _placeholder(node: exp.Expression) -> str | None:
    if isinstance(node, exp.Column) and not node.table:
        m = _UNMARK.match(node.name)
        return m.group(1) if m else None
    return None


def _same(a: exp.Expression, b: exp.Expression) -> bool:
    return a.sql() == b.sql()


def match(node: exp.Expression, template: exp.Expression, bound: dict | None = None) -> dict | None:
    """Bindings if `node` has the template's structure, else None. Only the root may differ in
    `negate`, and the caller handles that."""
    if bound is None:
        bound = {"__root__": template}
    name = _placeholder(template)
    if name is not None:
        if name in bound:
            return bound if _same(bound[name], node) else None
        bound[name] = node
        return bound
    if type(node) is not type(template):
        return None
    keys = ({k for k, v in template.args.items() if v not in (None, [], False)} | {
        k for k, v in node.args.items() if v not in (None, [], False)
    }) - ({"negate"} if bound.get("__root__") is template else set())
    for k in keys:
        tv, nv = template.args.get(k), node.args.get(k)
        if isinstance(tv, exp.Expression) or isinstance(nv, exp.Expression):
            if not (isinstance(tv, exp.Expression) and isinstance(nv, exp.Expression)) or match(nv, tv, bound) is None:
                return None
        elif isinstance(tv, list) or isinstance(nv, list):
            tl, nl = tv or [], nv or []
            if len(tl) != len(nl):
                return None
            for t, n in zip(tl, nl, strict=True):
                if isinstance(t, exp.Expression) and isinstance(n, exp.Expression):
                    if match(n, t, bound) is None:
                        return None
                elif t != n:
                    return None
        elif tv != nv:
            return None
    return bound


def substitute(template: exp.Expression, bound: dict) -> exp.Expression:
    bound = {k: v for k, v in bound.items() if k != "__root__"}

    def fill(n: exp.Expression) -> exp.Expression:
        name = _placeholder(n)
        if name is not None:
            if name not in bound:
                raise TemplateError(f"rewrite uses {{{name}}}, which the match template does not bind")
            return bound[name].copy()
        return n

    return template.copy().transform(fill)


def template_rule(
    rule_id: str, summary: str, match_template: str, rewrite_template: str, source: str, target: str, tests: list[Test]
) -> Rule:
    m = parse_template(match_template, source)
    r = parse_template(rewrite_template, target)
    unbound = {_placeholder(n) for n in r.walk() if _placeholder(n)} - {_placeholder(n) for n in m.walk() if _placeholder(n)}
    if unbound:
        raise TemplateError(f"rewrite uses placeholders the match does not bind: {sorted(unbound)}")
    def rewrite(n: exp.Expression) -> exp.Expression:
        out = substitute(r, match(n, m))
        if n.args.get("negate") and not m.args.get("negate"):
            return exp.Not(this=exp.Paren(this=out))
        return out

    return Rule(rule_id, summary, lambda n: match(n, m) is not None, rewrite, tests)
