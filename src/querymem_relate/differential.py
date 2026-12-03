"""Run source SQL on the source engine and target SQL on the target engine, then compare rows.

Ported from QueryMem (MIT, QueryMem Team), validation/differential.py. A conversion is correct
when both engines return the same rows. Engines never return byte-identical values, so
normalize_value folds representation differences away and only semantic differences count:

- Numbers: bool, int, Decimal, and float become one canonical Decimal (True == 1 == 1.0 == 1.000).
  A value that came from a float is approximate: it equals the other side when both agree to 15
  significant digits, so Postgres numeric avg() matches DuckDB's double. Two exact values (int,
  Decimal) must be equal, so DECIMAL(18,3) rounding is still caught.
- NaN and infinities become strings, since NaN != NaN and JSON cannot carry them.
- JSON objects and arrays become canonical text (sorted keys), whether the driver returned a dict
  or a string.
- Dates become ISO strings, with a midnight time trimmed. Bytes become UTF-8 text when valid.
"""

from __future__ import annotations

import datetime
import decimal
import json
import math
from dataclasses import dataclass
from typing import Any, Callable

PASS = "PASS"
MISMATCH = "MISMATCH"
SOURCE_ERROR = "SOURCE_ERROR"
TARGET_ERROR = "TARGET_ERROR"

FLOAT_DIGITS = 15  # a double carries 15 to 17 significant digits; 15 always round-trips

Executor = Callable[[str], list[tuple]]


@dataclass(frozen=True)
class Approx:
    """A number that came from a float."""

    value: decimal.Decimal


def _canon(d: decimal.Decimal) -> decimal.Decimal:
    return decimal.Decimal(0) if d == 0 else d.normalize()


def _round(d: decimal.Decimal) -> decimal.Decimal:
    with decimal.localcontext() as ctx:
        ctx.prec = FLOAT_DIGITS
        return _canon(+d)


def normalize_value(v: Any) -> Any:
    if v is None:
        return None
    if isinstance(v, bool):
        return decimal.Decimal(int(v))
    if isinstance(v, float):
        if math.isnan(v):
            return "NaN"
        if math.isinf(v):
            return "Infinity" if v > 0 else "-Infinity"
        return Approx(_canon(decimal.Decimal(repr(v))))
    if isinstance(v, (int, decimal.Decimal)):
        d = decimal.Decimal(v)
        if d.is_nan():
            return "NaN"
        if d.is_infinite():
            return "Infinity" if d > 0 else "-Infinity"
        return _canon(d)
    if isinstance(v, (dict, list)):
        return json.dumps(v, sort_keys=True, separators=(",", ":"), default=str)
    if isinstance(v, datetime.datetime):
        s = v.isoformat(sep=" ")
        return s[:-9] if s.endswith(" 00:00:00") else s
    if isinstance(v, datetime.date):
        return v.isoformat()
    if isinstance(v, bytes):
        try:
            return v.decode("utf-8")
        except UnicodeDecodeError:
            return v
    return str(v)


def cells_equal(a: Any, b: Any) -> bool:
    if isinstance(a, Approx) or isinstance(b, Approx):
        num = (decimal.Decimal, Approx)
        if not (isinstance(a, num) and isinstance(b, num)):
            return False
        da = a.value if isinstance(a, Approx) else a
        db = b.value if isinstance(b, Approx) else b
        return _round(da) == _round(db)
    return a == b


def _sort_key(cell: Any) -> tuple:
    """Rows are sorted before pairing, so equal cells must sort the same even when one is Approx."""
    if isinstance(cell, Approx):
        return ("n", str(_round(cell.value)))
    if isinstance(cell, decimal.Decimal):
        return ("n", str(_round(cell)))
    return (type(cell).__name__, repr(cell))


def _rows_equal(a: list[tuple], b: list[tuple]) -> bool:
    return all(len(x) == len(y) and all(cells_equal(p, q) for p, q in zip(x, y, strict=True)) for x, y in zip(a, b, strict=True))


def rows_match(source_rows: list[tuple], target_rows: list[tuple], *, order_keys: list[int] | None = None) -> bool:
    """True if both result sets hold the same rows, compared as multisets.

    `order_keys` lists the result columns of a top-level ORDER BY. When given, the sequence of
    those columns must also match. Tied rows may come back in any order, so only the key columns
    are compared in sequence.
    """
    if len(source_rows) != len(target_rows):
        return False
    norm_s = [tuple(normalize_value(c) for c in row) for row in source_rows]
    norm_t = [tuple(normalize_value(c) for c in row) for row in target_rows]
    key = lambda row: tuple(_sort_key(c) for c in row)  # noqa: E731
    if not _rows_equal(sorted(norm_s, key=key), sorted(norm_t, key=key)):
        return False
    if order_keys:
        pick = lambda rows: [tuple(r[i] for i in order_keys) for r in rows]  # noqa: E731
        return _rows_equal(pick(norm_s), pick(norm_t))
    return True


@dataclass
class DiffResult:
    verdict: str
    source: Any = None
    target: Any = None


def differential_check(
    source_exec: Executor,
    target_exec: Executor,
    source_sql: str,
    target_sql: str,
    *,
    order_keys: list[int] | None = None,
    execute_only: bool = False,
) -> DiffResult:
    """Errors become verdicts, so one broken test never aborts a seed run."""
    try:
        src = source_exec(source_sql)
    except Exception as e:  # noqa: BLE001
        return DiffResult(SOURCE_ERROR, source=str(e))
    try:
        tgt = target_exec(target_sql)
    except Exception as e:  # noqa: BLE001
        return DiffResult(TARGET_ERROR, source=src, target=str(e))
    if execute_only:
        return DiffResult(PASS, source=src, target=tgt)
    return DiffResult(PASS if rows_match(src, tgt, order_keys=order_keys) else MISMATCH, source=src, target=tgt)


def jsonable(v: Any) -> Any:
    """Make engine values safe for strict JSON: NaN and infinities become strings."""
    if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
        return normalize_value(v)
    if isinstance(v, decimal.Decimal) and not v.is_finite():
        return normalize_value(v)
    if isinstance(v, (list, tuple)):
        return [jsonable(x) for x in v]
    if isinstance(v, dict):
        return {k: jsonable(x) for k, x in v.items()}
    return v
