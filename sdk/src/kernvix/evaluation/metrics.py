"""Outcome states, the metric interface and the eight built-in metrics.

``E`` is the expected evidence, ``C*`` the expected citations and ``C`` the actual ones.
Missing labels give ``not_applicable``; a missing observation gives ``unknown``; a missing
or failed result gives ``error``.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Literal, Protocol

from kernvix.evaluation.schema import (
    Case,
    Expected,
    Result,
    _contains,
    _normalize,
    _require_utf8,
)

# Judged by a person. They share the namespace of metrics in comparisons and gates.
REVIEW_KINDS: tuple[Literal["correctness", "grounding"], ...] = ("correctness", "grounding")


class State(StrEnum):
    PASS = "pass"
    FAIL = "fail"
    UNKNOWN = "unknown"
    ERROR = "error"
    NEEDS_REVIEW = "needs_review"
    NOT_APPLICABLE = "not_applicable"


def _finite(value: object) -> bool:
    try:
        return type(value) in (int, float) and math.isfinite(value)  # type: ignore[arg-type]
    except OverflowError:  # an integer too large for a float
        return False


@dataclass(frozen=True)
class Outcome:
    """One metric on one case. ``score`` is a measurement, separate from pass or fail."""

    state: State
    detail: str = ""
    score: float | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.state, State):
            raise TypeError("state must be a State")
        if not isinstance(self.detail, str):
            raise TypeError("detail must be a string")
        _require_utf8(self.detail)
        if self.score is not None and not _finite(self.score):
            raise ValueError("score must be a finite number")

    @classmethod
    def from_bool(cls, passed: bool, detail: str = "", score: float | None = None) -> Outcome:
        if type(passed) is not bool:  # "false" is truthy
            raise TypeError("passed must be True or False")
        return cls(State.PASS if passed else State.FAIL, detail, score)

    @classmethod
    def unknown(cls, detail: str) -> Outcome:
        return cls(State.UNKNOWN, detail)

    @classmethod
    def error(cls, detail: str) -> Outcome:
        return cls(State.ERROR, detail)

    @classmethod
    def needs_review(cls, detail: str = "") -> Outcome:
        return cls(State.NEEDS_REVIEW, detail)

    @classmethod
    def not_applicable(cls, detail: str = "", score: float | None = None) -> Outcome:
        return cls(State.NOT_APPLICABLE, detail, score)


class Metric(Protocol):
    """A custom metric. It receives copies, and only for cases with a successful result.

    It may also set ``direction`` to ``higher_is_better`` or ``lower_is_better``, so that
    ``compare`` can say whether a change in its score is an improvement.
    """

    name: str
    version: str

    def score(self, case: Case, result: Result) -> Outcome: ...


def observed(result: Result | None) -> Result | Outcome:
    """The result if the system produced one, otherwise the error outcome."""
    if result is None:
        return Outcome.error("no result for this case")
    if result.error is not None:
        return Outcome.error(f"system error: {result.error.type}")
    return result


def _listed(ids: list[str]) -> str:
    return ", ".join(ids) or "none"


def _exhaustive(expected: Expected) -> bool:
    return expected.citations == [] or expected.citations_exhaustive is True


def _overlap(wanted: list[str], got: set[str], missing_label: str) -> Outcome:
    missing = [item for item in wanted if item not in got]
    score = (len(wanted) - len(missing)) / len(wanted)
    detail = f"{missing_label}: {_listed(missing)}" if missing else ""
    return Outcome.from_bool(not missing, detail, score)


def _evidence_recall(case: Case, result: Result | None, k: int) -> Outcome:
    expected = case.expected.evidence
    if not expected:
        return Outcome.not_applicable()
    seen = observed(result)
    if isinstance(seen, Outcome):
        return seen
    if seen.retrieved is None:
        return Outcome.unknown("retrieved evidence not recorded")
    # A set, so an ID retrieved at several ranks counts once.
    top = {item.id for item in seen.retrieved if item.rank <= k}
    return _overlap(expected, top, f"not in top {k}")


def _citation_coverage(case: Case, result: Result | None, k: int) -> Outcome:
    expected = case.expected.citations
    if not expected:
        return Outcome.not_applicable()
    seen = observed(result)
    if isinstance(seen, Outcome):
        return seen
    if seen.citations is None:
        return Outcome.unknown("citations not recorded")
    return _overlap(expected, set(seen.citations), "expected but not cited")


def _unexpected_citations(case: Case, result: Result | None, k: int) -> Outcome:
    expected = case.expected.citations
    if expected is None:
        return Outcome.not_applicable()
    judged = _exhaustive(case.expected)
    seen = observed(result)
    if isinstance(seen, Outcome):
        return seen if judged else Outcome.not_applicable()
    if seen.citations is None:
        return Outcome.unknown("citations not recorded") if judged else Outcome.not_applicable()
    extra = [item for item in seen.citations if item not in expected]
    detail = f"cited but not expected: {_listed(extra)}" if extra else ""
    if not judged:
        return Outcome.not_applicable(detail, score=len(extra))
    return Outcome.from_bool(not extra, detail, len(extra))


def _citation_precision(case: Case, result: Result | None, k: int) -> Outcome:
    expected = case.expected.citations
    if not expected or not _exhaustive(case.expected):
        return Outcome.not_applicable()
    seen = observed(result)
    if isinstance(seen, Outcome):
        return seen
    if seen.citations is None:
        return Outcome.unknown("citations not recorded")
    if not seen.citations:
        return Outcome.not_applicable("nothing cited")
    return _overlap(seen.citations, set(expected), "cited but not expected")


def _citations_retrieved(case: Case, result: Result | None, k: int) -> Outcome:
    seen = observed(result)
    if isinstance(seen, Outcome):
        return seen
    if seen.citations is None:
        return Outcome.unknown("citations not recorded")
    if not seen.citations:
        return Outcome.not_applicable("nothing cited")
    if seen.retrieved is None:
        return Outcome.unknown("retrieved evidence not recorded")
    return _overlap(
        seen.citations, {item.id for item in seen.retrieved}, "cited but never retrieved"
    )


def _flag(
    case_value: bool | None, result: Result | None, field: str, got: Callable[[Result], bool | None]
) -> Outcome:
    if case_value is None:
        return Outcome.not_applicable()
    seen = observed(result)
    if isinstance(seen, Outcome):
        return seen
    value = got(seen)
    if value is None:
        return Outcome.unknown(f"{field} not recorded")
    return Outcome.from_bool(value == case_value, f"expected {field}={case_value}, got {value}")


def _abstention(case: Case, result: Result | None, k: int) -> Outcome:
    behavior = case.expected.behavior
    wanted = None if behavior is None else behavior == "abstain"
    return _flag(wanted, result, "abstained", lambda seen: seen.abstained)


def _escalation(case: Case, result: Result | None, k: int) -> Outcome:
    return _flag(case.expected.escalate, result, "escalated", lambda seen: seen.escalated)


def _answer_checks(case: Case, result: Result | None, k: int) -> Outcome:
    checks = case.expected.answer_checks
    if checks is None:
        return Outcome.not_applicable()
    seen = observed(result)
    if isinstance(seen, Outcome):
        return seen
    if seen.answer is None:
        return Outcome.unknown("answer not recorded")
    answer = _normalize(seen.answer)
    include, exclude = checks.must_include, checks.must_not_include
    problems = [f"missing {v!r}" for v in include if not _contains(answer, _normalize(v))]
    problems += [f"contains {v!r}" for v in exclude if _contains(answer, _normalize(v))]
    return Outcome.from_bool(not problems, "; ".join(problems))


# name -> (version, scorer). Bump a version when its definition changes.
BUILTIN_METRICS: dict[str, tuple[str, Callable[[Case, Result | None, int], Outcome]]] = {
    "evidence_recall": ("1", _evidence_recall),
    "citation_coverage": ("1", _citation_coverage),
    "unexpected_citations": ("1", _unexpected_citations),
    "citation_precision": ("1", _citation_precision),
    "citations_retrieved": ("1", _citations_retrieved),
    "abstention": ("1", _abstention),
    "escalation": ("1", _escalation),
    "answer_checks": ("2", _answer_checks),
}

# How to read the metrics that record a score: (score_type, direction). The others only pass
# or fail.
BUILTIN_SCORES: dict[str, tuple[str, str]] = {
    "evidence_recall": ("mean_score", "higher_is_better"),
    "citation_coverage": ("mean_score", "higher_is_better"),
    "unexpected_citations": ("mean_count", "lower_is_better"),
    "citation_precision": ("mean_score", "higher_is_better"),
    "citations_retrieved": ("mean_score", "higher_is_better"),
}
