"""The strict JSON rules for text from outside the process, shared by files and HTTP."""

from __future__ import annotations

import math


class BadJson(ValueError):
    pass


def unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    record = dict(pairs)
    if len(record) != len(pairs):
        raise BadJson("an object repeats a key")
    return record


def finite(token: str) -> float:
    number = float(token)
    if not math.isfinite(number):
        raise BadJson("NaN and infinite numbers are not allowed")
    return number
