"""Release gates. Everything that cannot be shown to pass, fails. There is no override.

Counts are recomputed from the case outcomes; no summary in a report is read.
"""

from __future__ import annotations

import os
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal, Self

from pydantic import Field, ValidationError, model_validator

from kernvix.errors import ConfigError, IncompatibleError, SchemaError, _printable
from kernvix.evaluation.compare import Comparison, compare
from kernvix.evaluation.io import StrPath, _read
from kernvix.evaluation.metrics import REVIEW_KINDS, State
from kernvix.evaluation.report import CaseReport, Report, _code, _json, _number, _write_files
from kernvix.evaluation.schema import Id, _hash, _Model, _schema_error, _snapshot

GATES_VERSION = 2


class Gate(_Model):
    """One rule. Filters narrow the cases; at least one threshold is required.

    ``min_pass_rate`` and ``max_failures`` need a ``metric``: pooling metrics would be a
    composite score. ``max_regressions`` needs a baseline and may cover every metric.
    """

    metric: Id | None = None
    split: Literal["dev", "heldout"] | None = None
    scenario: Id | None = None
    expected_behavior: Literal["answer", "abstain"] | None = None
    min_pass_rate: float | None = Field(default=None, ge=0, le=1)
    max_failures: int | None = Field(default=None, ge=0)
    max_regressions: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _complete(self) -> Self:
        rates = self.min_pass_rate is not None or self.max_failures is not None
        if not rates and self.max_regressions is None:
            raise ValueError("needs min_pass_rate, max_failures or max_regressions")
        if rates and self.metric is None:
            raise ValueError("min_pass_rate and max_failures need a metric")
        return self


class _GateFile(_Model):
    gate: list[Gate] = Field(min_length=1)


def load_gates(path: StrPath) -> tuple[Gate, ...]:
    """Gates from a TOML file of ``[[gate]]`` tables. Unknown keys are rejected."""
    name = os.fspath(path)
    try:
        content = tomllib.loads(_read(name))
    except (ValueError, RecursionError) as error:  # TOMLDecodeError is a ValueError
        raise SchemaError(name, f"malformed TOML: {error}") from None
    try:
        return tuple(_GateFile.model_validate(content).gate)
    except ValidationError as error:
        raise _schema_error(name, error) from None


@dataclass(frozen=True)
class GateOutcome:
    gate: Gate
    cases: int  # matched by the filters
    applicable: int  # (case, check) pairs that were judged
    passed: int
    regressions: int | None  # None when the gate does not count them
    reasons: tuple[str, ...]  # why it failed; empty when it passed

    @property
    def ok(self) -> bool:
        return not self.reasons

    def rule(self) -> str:
        return ", ".join(
            f"{key}={value}" for key, value in self.gate.model_dump(exclude_none=True).items()
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule": self.gate.model_dump(exclude_none=True),
            "passed": self.ok,
            "cases": self.cases,
            "applicable": self.applicable,
            "passed_checks": self.passed,
            "failed_checks": self.applicable - self.passed,
            "pass_rate": self.passed / self.applicable if self.applicable else None,
            "regressions": self.regressions,
            "reasons": list(self.reasons),
        }


@dataclass(frozen=True)
class GateResult:
    outcomes: tuple[GateOutcome, ...]
    gates_sha256: str
    results_sha256: str
    baseline_sha256: str | None  # of the baseline's saved results
    evaluation: tuple[str, int]  # the checksum of the scored report, and its k
    baseline_evaluation: tuple[str, int] | None

    @property
    def passed(self) -> bool:
        return bool(self.outcomes) and all(outcome.ok for outcome in self.outcomes)

    def summary(self) -> str:
        lines = [f"gates: {'PASSED' if self.passed else 'FAILED'}"]
        for number, outcome in enumerate(self.outcomes, start=1):
            rate = outcome.passed / outcome.applicable if outcome.applicable else None
            verdict = "pass" if outcome.ok else "FAIL"
            lines.append(
                f"gate {number} {verdict}: {outcome.rule()} "
                f"[{outcome.passed}/{outcome.applicable} passed, rate {_number(rate)}]"
            )
            lines += [f"  - {reason}" for reason in outcome.reasons]
        return "\n".join(_printable(line) for line in lines)

    def to_dict(self) -> dict[str, Any]:
        return {
            "gates_version": GATES_VERSION,
            "passed": self.passed,
            "gates_sha256": self.gates_sha256,
            "results_sha256": self.results_sha256,
            "baseline_results_sha256": self.baseline_sha256,
            "evaluation": _context_dict(self.evaluation),
            "baseline_evaluation": None
            if self.baseline_evaluation is None
            else _context_dict(self.baseline_evaluation),
            "gates": [outcome.to_dict() for outcome in self.outcomes],
        }

    def to_json(self) -> str:
        return _json(self.to_dict())

    def to_markdown(self) -> str:
        lines = [
            "# Release gates",
            "",
            f"**{'PASSED' if self.passed else 'FAILED'}**",
            "",
            f"- Gate rules: {_code(self.gates_sha256)}",
            f"- Results: {_code(self.results_sha256)}",
            f"- Baseline results: {_code(self.baseline_sha256 or 'none')}",
        ]
        for side, context in (
            ("Evaluated report", self.evaluation),
            ("Baseline report", self.baseline_evaluation),
        ):
            if context is not None:
                lines.append(f"- {side}: {_code(context[0])}, k = {context[1]}")
        for number, outcome in enumerate(self.outcomes, start=1):
            verdict = "pass" if outcome.ok else "FAIL"
            lines += ["", f"## Gate {number}: {verdict}", "", f"- Rule: {_code(outcome.rule())}"]
            lines.append(f"- Passed {outcome.passed} of {outcome.applicable} applicable checks")
            if outcome.regressions is not None:
                lines.append(f"- Regressions: {outcome.regressions}")
            lines += [f"- {_code(reason)}" for reason in outcome.reasons]
        return "\n".join(lines) + "\n"

    def save(self, directory: str | os.PathLike[str]) -> None:
        """Write ``gates.json`` and ``gates.md``."""
        _write_files(directory, {"gates.json": self.to_json(), "gates.md": self.to_markdown()})


def _context_dict(context: tuple[str, int]) -> dict[str, Any]:
    return {"report_sha256": context[0], "k": context[1]}


def _context(report: Report) -> tuple[str, int]:
    return report.content_sha256(), report.k


def _some(items: Sequence[str]) -> str:
    shown = ", ".join(items[:5])
    return shown if len(items) <= 5 else f"{shown} and {len(items) - 5} more"


def check_gates(
    report: Report, gates: Sequence[Gate], *, baseline: Report | None = None
) -> GateResult:
    """Apply ``gates`` to ``report``, comparing with ``baseline`` when one is given.

    Raises ``ConfigError`` for no gates or an unknown metric, and ``IncompatibleError`` for a
    partial report or a baseline that cannot be compared. A gate that cannot be shown to pass
    fails: see the reasons on each outcome.
    """
    rules = [_snapshot(gate, "<gates>") for gate in gates]
    if not rules:
        raise ConfigError("there are no gates to apply")
    for gate in rules:
        if gate.metric is not None and gate.metric not in (*report.metric_versions, *REVIEW_KINDS):
            raise ConfigError(f"a gate names an unknown metric: {_printable(gate.metric)}")
    if report.partial or (baseline is not None and baseline.partial):
        raise IncompatibleError(
            "gates are refused for a partial evaluation or a selected subset of cases"
        )
    comparison = None if baseline is None else compare(baseline, report)
    return GateResult(
        outcomes=tuple(_apply(gate, report, baseline, comparison) for gate in rules),
        gates_sha256=_hash([gate.model_dump(mode="json") for gate in rules]),
        results_sha256=report.results["sha256"],
        baseline_sha256=None if baseline is None else baseline.results["sha256"],
        evaluation=_context(report),
        baseline_evaluation=None if baseline is None else _context(baseline),
    )


def _matches(gate: Gate, case: CaseReport) -> bool:
    return (
        gate.split in (None, case.split)
        and gate.scenario in (None, case.scenario)
        and gate.expected_behavior in (None, case.expected["behavior"])
    )


def _state(case: CaseReport, check: str) -> State:
    return case.review[check] if check in REVIEW_KINDS else case.outcomes[check].state


_UNRESOLVED = (
    (State.ERROR, "system or metric errors"),
    (State.UNKNOWN, "unknown outcomes"),
    (State.NEEDS_REVIEW, "unresolved human reviews"),
)


def _stale(report: Report, chosen: set[str]) -> list[str]:
    return [] if report.reviews is None else [i for i in report.reviews["stale"] if i in chosen]


def _unusable(gate: Gate, report: Report, baseline: Report, chosen: set[str]) -> list[str]:
    """Why regressions cannot be counted against this baseline. A known FAIL is fine.

    Human judgments that no gate names stay optional: a recorded one that is lost shows up as
    a regression or an unresolved review, and a stale one is reported here.
    """
    names = (gate.metric,) if gate.metric else tuple(report.metric_versions)
    scope = [
        (case, name, _state(case, name))
        for case in baseline.cases
        if case.case_id in chosen
        for name in names
    ]
    scope = [item for item in scope if item[2] is not State.NOT_APPLICABLE]
    reasons = []
    missing = [f"{case.case_id} {name}" for case, name, _ in scope if case.observed is None]
    if missing:
        reasons.append(f"baseline missing results: {_some(missing)}")
    for state, what in _UNRESOLVED:
        hit = [
            f"{case.case_id} {name}"
            for case, name, found in scope
            if found is state and case.observed is not None
        ]
        if hit:
            reasons.append(f"baseline {what}: {_some(hit)}")
    stale = _stale(baseline, chosen)
    if stale:
        reasons.append(f"stale human reviews in the baseline: {_some(stale)}")
    return reasons


def _apply(
    gate: Gate, report: Report, baseline: Report | None, comparison: Comparison | None
) -> GateOutcome:
    cases = [case for case in report.cases if _matches(gate, case)]
    chosen = {case.case_id for case in cases}
    checks = [(case, gate.metric) for case in cases] if gate.metric else []
    if gate.metric is None:
        # Every deterministic metric, plus judgments that either report recorded: losing one
        # must not go unnoticed.
        before = {} if baseline is None else {case.case_id: case for case in baseline.cases}
        for case in cases:
            checks += [(case, name) for name in report.metric_versions]
            for kind in REVIEW_KINDS:
                old = before.get(case.case_id)
                recorded = {
                    case.review[kind],
                    case.review[kind] if old is None else old.review[kind],
                }
                if State.PASS in recorded or State.FAIL in recorded:
                    checks.append((case, kind))
    judged = [
        (case, check, _state(case, check))
        for case, check in checks
        if _state(case, check) is not State.NOT_APPLICABLE
    ]

    side = "" if baseline is None else "candidate "
    reasons = []
    if report.compatibility["status"] != "verified":
        reasons.append(f"{side}results are unverified: they carry no dataset fingerprint")
    if baseline is not None and baseline.compatibility["status"] != "verified":
        reasons.append("the baseline is unverified: its results carry no dataset fingerprint")
    if not judged:
        reasons.append("no applicable cases: nothing was checked")
    missing = [f"{case.case_id} {check}" for case, check, _ in judged if case.observed is None]
    if missing:
        reasons.append(f"{side}missing results: {_some(missing)}")
    for state, what in _UNRESOLVED:
        hit = [f"{case.case_id} {check}" for case, check, found in judged if found is state]
        if hit:
            reasons.append(f"{side}{what}: {_some(hit)}")
    stale = _stale(report, chosen)
    if stale:
        reasons.append(f"{side}stale human reviews: {_some(stale)}")

    passed = sum(state is State.PASS for _, _, state in judged)
    failures = [f"{case.case_id} {check}" for case, check, state in judged if state is State.FAIL]
    if gate.min_pass_rate is not None and judged and passed / len(judged) < gate.min_pass_rate:
        reasons.append(
            f"pass rate {passed}/{len(judged)} is below {gate.min_pass_rate}: {_some(failures)}"
        )
    not_passed = len(judged) - passed
    if gate.max_failures is not None and not_passed > gate.max_failures:
        reasons.append(f"checks not passed: {not_passed}; at most {gate.max_failures} allowed")

    regressions = None
    if gate.max_regressions is not None:
        if comparison is None or baseline is None:
            reasons.append("needs a baseline, and none was given")
        else:
            reasons += _unusable(gate, report, baseline, chosen)
            names = {gate.metric} if gate.metric else {*report.metric_versions, *REVIEW_KINDS}
            broken = [
                f"{change.case_id} {change.check}"
                for change in comparison.changes
                if change.transition == "regressed"
                and change.case_id in chosen
                and change.check in names
            ]
            regressions = len(broken)
            if regressions > gate.max_regressions:
                reasons.append(
                    f"regressions: {regressions}; at most {gate.max_regressions} allowed: "
                    f"{_some(broken)}"
                )
    return GateOutcome(
        gate=gate,
        cases=len(cases),
        applicable=len(judged),
        passed=passed,
        regressions=regressions,
        reasons=tuple(reasons),
    )
