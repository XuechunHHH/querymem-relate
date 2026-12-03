"""Run source SQL on the source engine and target SQL on the target engine, then compare rows.

Ported from QueryMem (MIT, QueryMem Team), validation/differential.py. A conversion is correct
when both engines return the same rows. Engines never return byte-identical values (SQLite
returns 1 where DuckDB returns True, 3.0 where DuckDB returns Decimal('3')), so normalize_value
folds representation differences away and only semantic differences count as a mismatch.
"""

from __future__ import annotations

import datetime
import decimal
from dataclasses import dataclass
from typing import Any, Callable

PASS = "PASS"
MISMATCH = "MISMATCH"
SOURCE_ERROR = "SOURCE_ERROR"
TARGET_ERROR = "TARGET_ERROR"

Executor = Callable[[str], list[tuple]]


def normalize_value(v: Any) -> Any:
    """Map same-meaning values from different engines to one form.

    bool and the ints 0/1 become bool. Other numbers become Decimal, so 64-bit ids stay exact.
    Dates become ISO strings, with a midnight time trimmed. Bytes become UTF-8 text when valid.
    """
    if v is None or isinstance(v, bool):
        return v
    if isinstance(v, (int, decimal.Decimal)) and v in (0, 1):
        # Decimal too: Postgres returns extract(dow ...) as Decimal('0') where DuckDB returns 0.
        return bool(v)
    if isinstance(v, float):
        return decimal.Decimal(str(v))
    if isinstance(v, (int, decimal.Decimal)):
        return decimal.Decimal(v)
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


def rows_match(source_rows: list[tuple], target_rows: list[tuple], *, ordered: bool = False) -> bool:
    """True if both result sets are equal after normalization. Unordered compares as multisets."""
    if len(source_rows) != len(target_rows):
        return False
    norm_s = [tuple(normalize_value(c) for c in row) for row in source_rows]
    norm_t = [tuple(normalize_value(c) for c in row) for row in target_rows]
    if ordered:
        return norm_s == norm_t
    return sorted(norm_s, key=repr) == sorted(norm_t, key=repr)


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
    ordered: bool = False,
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
    return DiffResult(PASS if rows_match(src, tgt, ordered=ordered) else MISMATCH, source=src, target=tgt)
