"""Run source SQL on the source engine and target SQL on the target engine, then compare rows.

Ported from QueryMem (MIT, QueryMem Team), validation/differential.py. A conversion is correct
when both engines return the same rows. Engines never return byte-identical values, so
normalize_value folds representation differences away and only semantic differences count:

- Numbers: bool, int, Decimal, and float become one canonical Decimal (True == 1 == 1.0 == 1.000).
  A value that came from a float is approximate. Against a fractional exact value it matches at 15
  significant digits, so Postgres numeric avg() matches DuckDB's double. Against an integer it must
  be exactly equal, so a bigint that turns into a lossy double above 2^53 is caught. Two exact
  values must be equal, so DECIMAL(18,3) rounding is still caught.
- NaN and infinities become tagged values, since NaN != NaN. Text 'NaN' stays text.
- JSON values (JsonText from the engines) become canonical text: sorted keys, integers exact,
  floats at 15 digits. They are tagged, so JSON null is not SQL NULL and JSON "a" is not text 'a'.
- Loose mode (the default, for SQLite, which has no bool, date, or blob types): bool folds into
  numbers, a midnight timestamp equals its date, and bytes equal their UTF-8 text.
- Strict mode (`strict=True`, for pairs where both engines have those types): bool, date,
  timestamp, time, interval, uuid, bytes, lists, and dicts (DuckDB structs and maps) stay distinct
  from each other and from text, so a conversion that changes the result type is caught. Both
  drivers load an interval as a timedelta, which counts a month as 30 days.
"""

from __future__ import annotations

import datetime
import decimal
import json
import math
import uuid
from dataclasses import dataclass
from typing import Any, Callable

PASS = "PASS"
MISMATCH = "MISMATCH"
SOURCE_ERROR = "SOURCE_ERROR"
TARGET_ERROR = "TARGET_ERROR"

FLOAT_DIGITS = 15  # a double carries 15 to 17 significant digits; 15 always round-trips
REL_TOL = decimal.Decimal(10) ** (1 - FLOAT_DIGITS)
COARSE_DIGITS = 10  # _coarse groups numbers this coarsely, so close values share a group


class JsonText(str):
    """A json or jsonb value, kept as text so it stays distinct from SQL NULL and from plain text."""


class StatementTimeout(Exception):
    """A statement or a whole check ran past its deadline."""


class ResourceLimit(Exception):
    """Checked SQL hit a statement-count or result-size limit."""


class RowLimit(ResourceLimit):
    """The last statement returned more rows than the cap."""


LIMIT_ERRORS = (StatementTimeout, ResourceLimit)

Executor = Callable[[str], list[tuple]]


@dataclass(frozen=True)
class Approx:
    """A number that came from a float."""

    value: decimal.Decimal


def _canon(d: decimal.Decimal) -> decimal.Decimal:
    """Strip trailing zeros without rounding: normalize() rounds to the context precision (28
    digits by default), which would make 10**30 + 1 equal 10**30."""
    if d == 0:
        return decimal.Decimal(0)
    with decimal.localcontext() as ctx:
        ctx.prec = max(len(d.as_tuple().digits), 1)
        return d.normalize()


def _round(d: decimal.Decimal, digits: int = FLOAT_DIGITS) -> decimal.Decimal:
    with decimal.localcontext() as ctx:
        ctx.prec = digits
        return _canon(+d)


@dataclass(frozen=True)
class NonFinite:
    """NaN or an infinity, from any numeric type."""

    name: str  # "NaN", "Infinity", or "-Infinity"


def _nonfinite(v: float | decimal.Decimal) -> NonFinite | None:
    if isinstance(v, float):
        if math.isnan(v):
            return NonFinite("NaN")
        if math.isinf(v):
            return NonFinite("Infinity" if v > 0 else "-Infinity")
    elif not v.is_finite():
        return NonFinite("NaN" if v.is_nan() else ("Infinity" if v > 0 else "-Infinity"))
    return None


def _json_canon(v: Any) -> Any:
    """Numbers inside JSON in one form: integers exact, floats at 15 digits. So 2 matches 2.0, but
    a 17-digit id that turned into a lossy double does not."""
    if isinstance(v, dict):
        return {k: _json_canon(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_json_canon(x) for x in v]
    if isinstance(v, bool) or v is None or isinstance(v, str):
        return v
    if isinstance(v, (int, float, decimal.Decimal)):
        nf = _nonfinite(v) if not isinstance(v, int) else None
        if nf:
            return nf.name
        if isinstance(v, float):
            d = decimal.Decimal(repr(v))
            return {"$num": str(_round(d)) if d != d.to_integral_value() else str(_canon(d))}
        return {"$num": str(_canon(decimal.Decimal(v)))}
    return str(v)


@dataclass(frozen=True)
class Tagged:
    """A value whose type must match too: JSON always, and the strict-mode types otherwise."""

    kind: str
    value: Any


def normalize_value(v: Any, strict: bool = False) -> Any:
    if v is None:
        return None
    if isinstance(v, JsonText):
        try:
            return Tagged("json", json.dumps(_json_canon(json.loads(v)), sort_keys=True, separators=(",", ":")))
        except ValueError:
            return Tagged("json", str(v))
    if isinstance(v, bool):
        return Tagged("bool", v) if strict else decimal.Decimal(int(v))
    if isinstance(v, float):
        return _nonfinite(v) or Approx(_canon(decimal.Decimal(repr(v))))
    if isinstance(v, (int, decimal.Decimal)):
        d = decimal.Decimal(v)
        return _nonfinite(d) or _canon(d)
    if isinstance(v, (dict, list)):
        text = json.dumps(_json_canon(v), sort_keys=True, separators=(",", ":"), default=str)
        return Tagged(type(v).__name__, text) if strict else text
    if isinstance(v, datetime.datetime):
        s = v.isoformat(sep=" ")
        if strict:
            return Tagged("timestamp", s)
        return s[:-9] if s.endswith(" 00:00:00") else s
    if isinstance(v, datetime.date):
        return Tagged("date", v.isoformat()) if strict else v.isoformat()
    if isinstance(v, (bytes, memoryview)):
        v = bytes(v)
        if strict:
            return Tagged("bytes", v.hex())
        try:
            return v.decode("utf-8")
        except UnicodeDecodeError:
            return v
    if strict and isinstance(v, (datetime.time, datetime.timedelta, uuid.UUID)):
        return Tagged(type(v).__name__, str(v))
    return str(v)


def cells_equal(a: Any, b: Any) -> bool:
    if isinstance(a, Approx) or isinstance(b, Approx):
        num = (decimal.Decimal, Approx)
        if not (isinstance(a, num) and isinstance(b, num)):
            return False
        if isinstance(a, Approx) and isinstance(b, Approx):
            return _close(a.value, b.value)
        exact, approx = (b, a.value) if isinstance(a, Approx) else (a, b.value)
        if exact == exact.to_integral_value():
            return approx == exact  # an integer must survive exactly
        return _close(approx, exact)
    return a == b


def _close(x: decimal.Decimal, y: decimal.Decimal) -> bool:
    """Equal to FLOAT_DIGITS significant digits, as a relative difference, so two doubles one unit
    apart in the last place are equal even where rounding each would split them (…385 and …386)."""
    return x == y or abs(x - y) <= REL_TOL * max(abs(x), abs(y))


def _coarse(cell: Any) -> tuple:
    """A grouping key that equal cells always share, even when one side is Approx."""
    # Two close values can still round apart here (a 1e-14 change can cross a 10-digit rounding
    # boundary), which fails safe as a false mismatch.
    if isinstance(cell, Approx):
        return ("n", str(_round(cell.value, COARSE_DIGITS)))
    if isinstance(cell, decimal.Decimal):
        return ("n", str(_round(cell, COARSE_DIGITS)))
    return (type(cell).__name__, repr(cell))


def _row_equal(x: tuple, y: tuple) -> bool:
    return len(x) == len(y) and all(cells_equal(p, q) for p, q in zip(x, y, strict=True))


def _rows_equal(a: list[tuple], b: list[tuple]) -> bool:
    return len(a) == len(b) and all(_row_equal(x, y) for x, y in zip(a, b, strict=True))


def _multiset_equal(a: list[tuple], b: list[tuple]) -> bool:
    """Group rows by their coarse key, then match each source row to an unused equal target row in
    its group. Distinct exact values can share a coarse key (two 16-digit ids), so the match inside
    a group compares exactly instead of by position."""
    groups: dict[tuple, list[tuple]] = {}
    for row in b:
        groups.setdefault(tuple(_coarse(c) for c in row), []).append(row)
    for row in a:
        bucket = groups.get(tuple(_coarse(c) for c in row))
        if not bucket:
            return False
        # Prefer an identical row, so a tolerant (Approx) match does not take a row that only an
        # exact value could match. Greedy, so a rare valid pairing can still be missed; that fails
        # safe as a false mismatch.
        i = next((i for i, c in enumerate(bucket) if c == row), None)
        if i is None:
            i = next((i for i, c in enumerate(bucket) if _row_equal(row, c)), None)
        if i is None:
            return False
        bucket.pop(i)
    return True


def _pick(rows: list[tuple], keys: list[int]) -> list[tuple]:
    return [tuple(r[i] for i in keys) for r in rows]


def rows_match(
    source_rows: list[tuple], target_rows: list[tuple], *, order_keys: list[int] | None = None, strict: bool = False
) -> bool:
    """True if both result sets hold the same rows, compared as multisets.

    `order_keys` is None when the query has no top-level ORDER BY. Otherwise it lists the result
    columns the ORDER BY sorts on, whose sequence must also match, so tied rows may come back in
    any order. An empty list means the sort columns are unknown, so whole rows must match in
    sequence. That fails safe: ties can then give a false mismatch, never a false pass.
    """
    if len(source_rows) != len(target_rows):
        return False
    norm_s = [tuple(normalize_value(c, strict) for c in row) for row in source_rows]
    norm_t = [tuple(normalize_value(c, strict) for c in row) for row in target_rows]
    if not _multiset_equal(norm_s, norm_t):
        return False
    if order_keys is None:
        return True
    if not order_keys:
        return _rows_equal(norm_s, norm_t)
    return _rows_equal(_pick(norm_s, order_keys), _pick(norm_t, order_keys))


@dataclass
class DiffResult:
    verdict: str
    source: Any = None
    target: Any = None
    limited: bool = False  # an error side hit a time or size limit, so nothing was compared


def differential_check(
    source_exec: Executor,
    target_exec: Executor,
    source_sql: str,
    target_sql: str,
    *,
    order_keys: list[int] | None = None,
    strict: bool = False,
    execute_only: bool = False,
) -> DiffResult:
    """Errors become verdicts, so one broken test never aborts a seed run."""
    try:
        src = source_exec(source_sql)
    except Exception as e:  # noqa: BLE001
        return DiffResult(SOURCE_ERROR, source=str(e), limited=isinstance(e, LIMIT_ERRORS))
    try:
        tgt = target_exec(target_sql)
    except RowLimit as e:
        # The source fit under the row cap and the target did not, so the row counts differ.
        return DiffResult(MISMATCH, source=src, target=str(e))
    except Exception as e:  # noqa: BLE001
        return DiffResult(TARGET_ERROR, source=src, target=str(e), limited=isinstance(e, LIMIT_ERRORS))
    if execute_only:
        return DiffResult(PASS, source=src, target=tgt)
    return DiffResult(PASS if rows_match(src, tgt, order_keys=order_keys, strict=strict) else MISMATCH, source=src, target=tgt)


def jsonable(v: Any) -> Any:
    """Make engine values safe for strict JSON: NaN and infinities become strings."""
    if isinstance(v, (float, decimal.Decimal)) and (nf := _nonfinite(v)):
        return nf.name
    if isinstance(v, (list, tuple)):
        return [jsonable(x) for x in v]
    if isinstance(v, dict):
        return {k: jsonable(x) for k, x in v.items()}
    return v


def only_ties(full: list[tuple], width: int, keys: list[int], target_rows: list[tuple], strict: bool = False) -> bool:
    """True if `target_rows` is a valid answer to an ORDER BY query whose rows tie on the sort keys.

    `full` is the source engine's result of the same query without LIMIT, with the sort keys as
    extra columns (convert.tie_probe), so its rows come in sort order. The target answer is valid
    if, group of equal keys by group, it holds the same rows in any order, and a LIMIT may cut the
    last group it reaches. Then the engines differ only in which tied rows they kept, or in what
    order, and SQL allows both."""
    full = [tuple(normalize_value(c, strict) for c in r) for r in full]
    rows = [tuple(normalize_value(c, strict) for c in r) for r in target_rows]
    groups: list[tuple[tuple, list[tuple]]] = []
    for r in full:
        k = tuple(r[i] for i in keys)
        if groups and _row_equal(groups[-1][0], k):
            groups[-1][1].append(r[:width])
        else:
            groups.append((k, [r[:width]]))
    pos = 0
    for _, group in groups:
        if pos == len(rows):
            break
        chunk = rows[pos:pos + len(group)]
        if not _multiset_equal(chunk, group):  # every row of the chunk is one of the group's
            return False
        pos += len(chunk)
    return pos == len(rows)
