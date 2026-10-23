"""Comparing a submission's JSON result with the expected answer.

* ``exact``          deep equality (ints and floats compare by value, bools never equal numbers)
* ``float``          like exact, numbers within ``tolerance`` (absolute or relative)
* ``unordered``      the top-level list may be in any order
* ``unordered_deep`` every nested list may be in any order (e.g. groups of anagrams)
* ``custom``         ``checker.check(inputs, expected, actual)`` -> bool | (bool, message)
"""

from __future__ import annotations

import json
import math
from typing import Any, Callable

from .problems import Comparator

_MAX_SHOWN = 120


def _short(value: Any) -> str:
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return text if len(text) <= _MAX_SHOWN else text[: _MAX_SHOWN - 3] + "..."


def _num_eq(a: float, b: float, tol: float | None) -> bool:
    if tol is None:
        return a == b
    if math.isnan(a) or math.isnan(b):
        return False
    return abs(a - b) <= tol * max(1.0, abs(a), abs(b))


def first_difference(expected: Any, actual: Any, tol: float | None = None, path: str = "") -> str | None:
    """Human readable description of the first mismatch, or None when equal."""
    where = path or "result"
    if isinstance(expected, bool) or isinstance(actual, bool):
        if type(expected) is not type(actual) or expected != actual:
            return f"{where}: expected {_short(expected)}, got {_short(actual)}"
        return None
    if isinstance(expected, (int, float)) and isinstance(actual, (int, float)):
        return None if _num_eq(expected, actual, tol) else f"{where}: expected {_short(expected)}, got {_short(actual)}"
    if isinstance(expected, list) and isinstance(actual, list):
        for i, (e, a) in enumerate(zip(expected, actual)):
            diff = first_difference(e, a, tol, f"{path}[{i}]")
            if diff:
                if len(expected) != len(actual):
                    diff += f" (and expected {len(expected)} elements, got {len(actual)})"
                return diff
        if len(expected) != len(actual):
            return f"{where}: expected {len(expected)} elements, got {len(actual)}"
        return None
    if isinstance(expected, dict) and isinstance(actual, dict):
        missing = [k for k in expected if k not in actual]
        if missing:
            return f"{where}: missing key {_short(missing[0])}" + (f" (+{len(missing) - 1} more)" if len(missing) > 1 else "")
        extra = [k for k in actual if k not in expected]
        if extra:
            return f"{where}: unexpected key {_short(extra[0])}" + (f" (+{len(extra) - 1} more)" if len(extra) > 1 else "")
        for k in expected:
            diff = first_difference(expected[k], actual[k], tol, f"{path}[{json.dumps(k, ensure_ascii=False)}]")
            if diff:
                return diff
        return None
    if type(expected) is not type(actual) or expected != actual:
        return f"{where}: expected {_short(expected)}, got {_short(actual)}"
    return None


def _sort_key(value: Any) -> tuple:
    if value is None:
        return (0, 0)
    if isinstance(value, bool):
        return (1, int(value))
    if isinstance(value, (int, float)):
        return (2, value)
    if isinstance(value, str):
        return (3, value)
    return (4, json.dumps(value, sort_keys=True, ensure_ascii=False))


def _normalize(value: Any, deep: bool) -> Any:
    if isinstance(value, list):
        items = [_normalize(v, deep) for v in value] if deep else value
        try:
            return sorted(items, key=_sort_key)
        except TypeError:  # mixed incomparable shapes; leave as-is and let equality fail
            return items
    if deep and isinstance(value, dict):
        return {k: _normalize(v, deep) for k, v in value.items()}
    return value


def compare(
    expected: Any,
    actual: Any,
    comparator: Comparator,
    inputs: Callable[[], dict[str, Any]] | None = None,
) -> tuple[bool, str | None]:
    """Return (accepted, message). ``inputs`` lazily provides the test input for checkers."""
    kind = comparator.type
    if kind == "custom":
        assert comparator.checker is not None
        try:
            verdict = comparator.checker(inputs() if inputs else {}, expected, actual)
        except Exception as e:  # a checker crash on malformed output is a wrong answer
            return False, f"output rejected by checker: {type(e).__name__}: {e}"
        if isinstance(verdict, tuple):
            ok, msg = verdict
            return bool(ok), (None if ok else (msg or "wrong answer"))
        return bool(verdict), None if verdict else "wrong answer"
    tol = comparator.tolerance  # None (exact) unless set; `float` defaults it to 1e-6
    if kind in ("unordered", "unordered_deep"):
        deep = kind == "unordered_deep"
        if isinstance(expected, list) and isinstance(actual, list):
            expected, actual = _normalize(expected, deep), _normalize(actual, deep)
    diff = first_difference(expected, actual, tol)
    return diff is None, diff
