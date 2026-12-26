"""The result of one evaluation, with terminal, JSON and Markdown renderings.

A report holds no timestamp, so the same inputs give byte-identical exports. Retrieved text,
producer error messages, producer settings and metadata are never copied into it. It cannot
be modified after scoring.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import statistics
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import uuid4

from kernvix.errors import KernvixError, _printable
from kernvix.evaluation.diagnostics import Diagnostic, diagnose
from kernvix.evaluation.metrics import Outcome, State
from kernvix.evaluation.schema import _hash

REPORT_VERSION = 4
_NOT_PASSED = (State.FAIL, State.UNKNOWN, State.ERROR, State.NEEDS_REVIEW)


class _FrozenDict(dict[Any, Any]):
    """A dict that refuses changes, and still serialises, compares and pickles as one."""

    def _refuse(self, *args: object, **kwargs: object) -> None:
        raise TypeError("a report cannot be modified")

    __setitem__ = __delitem__ = __ior__ = _refuse  # type: ignore[assignment]
    clear = pop = popitem = setdefault = update = _refuse  # type: ignore[assignment]

    def __reduce__(self) -> tuple[type, tuple[dict[Any, Any]]]:
        return type(self), (dict(self),)


def _freeze(value: Any) -> Any:
    if isinstance(value, dict):
        return _FrozenDict({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, list | tuple):
        return tuple(_freeze(item) for item in value)
    return value


def _thaw(value: Any) -> Any:
    """A detached copy made of ordinary dicts and lists."""
    if isinstance(value, dict):
        return {key: _thaw(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_thaw(item) for item in value]
    return value


def _seal(instance: Any) -> None:
    for name in instance.__dataclass_fields__:
        object.__setattr__(instance, name, _freeze(getattr(instance, name)))


@dataclass(frozen=True)
class Tally:
    """Counts for one metric.

    ``applicable`` is every state except ``not_applicable``. ``pass_rate`` is
    ``passed / applicable`` and is None, never zero or one, when nothing applies.
    ``mean_score`` averages only the ``scored`` cases that passed or failed.

    For a metric that records scores, ``score_type`` says what the mean is of
    (``mean_score`` or ``mean_count``), ``direction`` which way is better, and
    ``scoring_coverage`` is ``scored / applicable``: below 1, the mean leaves cases out.
    All three are None for a metric that only passes or fails.
    """

    counts: dict[State, int]
    applicable: int
    pass_rate: float | None
    mean_score: float | None
    scored: int
    score_type: str | None = None
    direction: str | None = None
    scoring_coverage: float | None = None

    def __post_init__(self) -> None:
        _seal(self)

    @property
    def incomplete(self) -> bool:
        return self.score_type is not None and self.scored < self.applicable

    @classmethod
    def of(cls, outcomes: Iterable[Outcome], scoring: tuple[str, str] | None = None) -> Tally:
        outcomes = list(outcomes)
        counts = {state: sum(o.state is state for o in outcomes) for state in State}
        applicable = len(outcomes) - counts[State.NOT_APPLICABLE]
        scores = [
            o.score for o in outcomes if o.score is not None and o.state in (State.PASS, State.FAIL)
        ]
        score_type, direction = scoring or (None, None)
        return cls(
            counts=counts,
            applicable=applicable,
            pass_rate=counts[State.PASS] / applicable if applicable else None,
            # Exact summation: adding large finite scores must not overflow to infinity.
            mean_score=float(statistics.mean(scores)) if scores else None,
            scored=len(scores),
            score_type=score_type,
            direction=direction,
            scoring_coverage=len(scores) / applicable if scoring and applicable else None,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            **{state.value: count for state, count in self.counts.items()},
            "applicable": self.applicable,
            "pass_rate": self.pass_rate,
            "mean_score": self.mean_score,
            "scored": self.scored,
            "unscored": None if self.score_type is None else self.applicable - self.scored,
            "scoring_coverage": self.scoring_coverage,
            "score_type": self.score_type,
            "direction": self.direction,
        }


@dataclass(frozen=True)
class CaseReport:
    case_id: str
    scenario: str
    split: str
    query: str
    expected: dict[str, Any]
    observed: dict[str, Any] | None  # None when the system returned no result
    outcomes: dict[str, Outcome]
    review: dict[str, State]  # correctness and grounding, which only a person can judge
    review_subject: str | None  # what a review must name; None when there is nothing to judge

    def __post_init__(self) -> None:
        _seal(self)


@dataclass(frozen=True)
class Failure:
    case_id: str
    metric: str
    outcome: Outcome


def _number(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.2f}"


def _mean_of(tally: Tally) -> str:
    return "" if tally.score_type is None else tally.score_type.removeprefix("mean_")


def _better(tally: Tally) -> str:
    return (tally.direction or "").removesuffix("_is_better")


def _scored(tally: Tally) -> str:
    return "" if tally.score_type is None else f"{tally.scored}/{tally.applicable}"


def _replace(path: Path, content: bytes) -> None:
    """Put a new file at ``path`` instead of writing into the old one, which another name
    (a hard link) may share. A failure leaves the old file as it was.
    """
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        with open(temporary, "xb") as stream:
            if os.name == "posix":  # keep a mode someone tightened
                with contextlib.suppress(FileNotFoundError):
                    shutil.copymode(path, temporary)
            stream.write(content)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _write_files(directory: str | os.PathLike[str], files: dict[str, str]) -> None:
    target = Path(directory)
    try:
        target.mkdir(parents=True, exist_ok=True)
        for name, content in files.items():
            _replace(target / name, content.encode("utf-8"))
    except (OSError, ValueError) as error:
        reason = getattr(error, "strerror", None) or "not a usable path"
        message = f"cannot write report to {os.fspath(directory)}: {reason}"
        raise KernvixError(_printable(message)) from None


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n"


def _code(value: object) -> str:
    """Untrusted text as a Markdown code span: no HTML, links or formatting."""
    text = _printable(value if isinstance(value, str) else json.dumps(value, ensure_ascii=False))
    if not text:
        return "(empty)"
    fence = "`" * (max((len(run) for run in re.findall("`+", text)), default=0) + 1)
    pad = " " if text.startswith("`") or text.endswith("`") else ""
    return f"{fence}{pad}{text}{pad}{fence}"


@dataclass(frozen=True)
class Report:
    k: int
    evaluator_version: str
    metric_versions: dict[str, str]
    scoring: dict[str, tuple[str, str]]  # metric -> (score_type, direction)
    dataset: dict[str, Any]
    results: dict[str, Any]
    compatibility: dict[str, Any]
    corpus: dict[str, Any] | None
    cases: tuple[CaseReport, ...]
    selection: tuple[str, ...] | None  # the case IDs the evaluator was asked to score
    reviews: dict[str, Any] | None  # which human reviews applied and which were stale
    # The console command in rerun steps. Only load_report changes it, for an older report.
    _command: str = field(default="kernvix", repr=False, compare=False)

    def __post_init__(self) -> None:
        _seal(self)

    @property
    def partial(self) -> bool:
        """Only some cases were scored or run. Never a release result."""
        return self.selection is not None or self.results["subset"] is not None

    def diagnostics(self) -> list[Diagnostic]:
        """Likely causes of what went wrong, by case. Derived from the report alone."""
        inventory = None if self.corpus is None else frozenset(self.corpus["ids"])
        found = (diagnose(case, self.k, inventory, self._command) for case in self.cases)
        return [item for items in found for item in items]

    def metrics(self, scenario: str | None = None) -> dict[str, Tally]:
        chosen = [case for case in self.cases if scenario in (None, case.scenario)]
        return {
            name: Tally.of((case.outcomes[name] for case in chosen), self.scoring.get(name))
            for name in self.metric_versions
        }

    def scenarios(self) -> list[str]:
        return sorted({case.scenario for case in self.cases})

    def review(self) -> dict[str, dict[str, int]]:
        return {
            kind: {state.value: sum(c.review[kind] is state for c in self.cases) for state in State}
            for kind in ("correctness", "grounding")
        }

    def abstention_failures(self) -> dict[str, list[str]]:
        failed = [c for c in self.cases if c.outcomes["abstention"].state is State.FAIL]
        return {
            "guessed": [c.case_id for c in failed if c.expected["behavior"] == "abstain"],
            "over_abstained": [c.case_id for c in failed if c.expected["behavior"] == "answer"],
        }

    def failures(self) -> list[Failure]:
        """Every applicable outcome that did not pass."""
        return [
            Failure(case.case_id, name, case.outcomes[name])
            for case in self.cases
            for name in self.metric_versions
            if case.outcomes[name].state in _NOT_PASSED
        ]

    def _label(self, name: str) -> str:
        return f"{name}@{self.k}" if name == "evidence_recall" else name

    def _notices(self) -> list[str]:
        notices = []
        status = self.compatibility["status"]
        if status != "verified":
            notices.append(f"{status.upper()}: {'; '.join(self.compatibility['problems'])}")
        if not self.compatibility["granularity_checked"]:
            notices.append("evidence granularity not checked: not declared on both sides")
        if self.compatibility["rescored"]:
            notices.append(
                f"RESCORED: results were produced for dataset version "
                f"{self.compatibility['source_version']}, scored against {self.dataset['version']}"
            )
        missing = set(self.compatibility["missing_case_ids"])
        subset, total = self.results["subset"], len(self.cases)
        if self.selection is not None:
            notices.append(
                f"PARTIAL EVALUATION: only {total} selected case(s) were scored; "
                f"never a release result"
            )
        if self.reviews is not None and self.reviews["stale"]:
            stale = ", ".join(self.reviews["stale"])
            notices.append(f"STALE REVIEWS: not applied, the result or labels changed: {stale}")
        if subset is not None and self.selection is not None:
            notices.append(f"PARTIAL RUN: the producer selected {len(subset)} case(s)")
        elif subset is not None:  # always a proper subset: anything else is incompatible
            notices.append(
                f"PARTIAL RUN: the producer selected {len(subset)} of {total} cases; "
                f"the rest have no result and count as errors where they apply"
            )
            gap = len(missing.intersection(subset))
            if gap:
                notices.append(
                    f"INCOMPLETE RUN: {gap} of {len(subset)} selected cases have no result"
                )
        elif missing:
            notices.append(f"INCOMPLETE RUN: {len(missing)} of {total} cases have no result")
        return notices

    def _informational(self, case: CaseReport, name: str) -> bool:
        """A measurement that is reported but neither passes nor fails."""
        outcome = case.outcomes[name]
        measured = outcome.score is not None and outcome.detail != ""
        return outcome.state is State.NOT_APPLICABLE and measured

    def _ranked(self, case_id: str, ids: tuple[str, ...]) -> list[str]:
        [case] = [case for case in self.cases if case.case_id == case_id]
        assert case.observed is not None  # it retrieved these
        ranks = {item["id"]: item["rank"] for item in reversed(case.observed["retrieved"])}
        return [f"{item} (rank {ranks[item]})" for item in ids]

    def _corpus_lines(self) -> list[str]:
        if self.corpus is None:
            return []
        lines = [f"corpus inventory: {len(self.corpus['ids'])} IDs"]
        for kind in ("expected_evidence", "retrieved", "cited"):
            for case_id, ids in self.corpus["not_in_corpus"][kind].items():
                what = kind.replace("_", " ")
                shown = self._ranked(case_id, ids) if kind == "retrieved" else ids
                lines.append(f"{case_id}: {what} not in inventory: {', '.join(shown)}")
        return lines

    def summary(self) -> str:
        """Plain text for a terminal."""
        header = [
            f"dataset {self.dataset['id']} version {self.dataset['version']}: "
            f"{len(self.cases)} cases",
            f"system {self.results['system']['name']} version {self.results['system']['version']}",
            f"compatibility: {self.compatibility['status']}",
            *self._notices(),
            "",
        ]
        columns = ("pass", "fail", "unknown", "error", "review", "n/a")
        table = [
            f"{'metric':<24}"
            + "".join(f"{column:>8}" for column in columns)
            + f"{'pass rate':>11}{'mean':>8}{'scored':>8}{'mean of':>9}  better"
        ]
        incomplete = []
        for name, tally in self.metrics().items():
            table.append(
                f"{self._label(name):<24}"
                + "".join(f"{count:>8}" for count in tally.counts.values())
                + f"{_number(tally.pass_rate):>11}{_number(tally.mean_score):>8}"
                + f"{_scored(tally):>8}{_mean_of(tally):>9}  {_better(tally)}"
            )
            if tally.incomplete:
                incomplete.append(
                    f"INCOMPLETE SCORING: {self._label(name)} scored {tally.scored} of "
                    f"{tally.applicable} applicable cases; the mean leaves out the rest"
                )
        table += ["pass rate = pass / applicable cases; mean = over scored cases only"]
        table += incomplete
        abstention = self.abstention_failures()
        review = self.review()
        tail = [
            "",
            f"abstention failures: guessed {len(abstention['guessed'])}, "
            f"over-abstained {len(abstention['over_abstained'])}",
            f"human review needed: correctness {review['correctness']['needs_review']}, "
            f"grounding {review['grounding']['needs_review']}",
            *self._corpus_lines(),
        ]
        for failure in self.failures():
            tail.append(
                f"{failure.outcome.state.upper()} {failure.case_id} "
                f"{self._label(failure.metric)}: {failure.outcome.detail}"
            )
        for case in self.cases:
            for kind, state in case.review.items():
                if state is State.FAIL:
                    tail.append(f"FAIL {case.case_id} {kind}: human review")
        for case in self.cases:
            for name in self.metric_versions:
                if self._informational(case, name):
                    tail.append(
                        f"INFO {case.case_id} {self._label(name)}: informational, not pass or "
                        f"fail: {case.outcomes[name].detail}"
                    )
        diagnostics = self.diagnostics()
        if diagnostics:
            tail += ["", "diagnostics (likely causes, not proof):"]
        for item in diagnostics:
            tail.append(
                f"{item.case_id} {item.code} ({item.certainty}): {item.explanation} "
                f"Next: {item.next_experiment}"
            )
            if self.selection is not None:  # a focused look: show the evidence too
                tail += [f"  - {fact}" for fact in item.facts]
                tail += [f"  rerun: {step}" for step in item.reproduce]
        return "\n".join(_printable(line).rstrip() for line in [*header, *table, *tail])

    def content_sha256(self) -> str:
        """A checksum of everything exported. It detects edits; it authenticates nobody."""
        return _hash(self._content())

    def to_dict(self) -> dict[str, Any]:
        content = self._content()
        return {**content, "content_sha256": _hash(content)}

    def _content(self) -> dict[str, Any]:
        def tallies(metrics: dict[str, Tally]) -> dict[str, Any]:
            return {name: tally.to_dict() for name, tally in metrics.items()}

        return {
            "report_version": REPORT_VERSION,
            "evaluator_version": self.evaluator_version,
            "k": self.k,
            "metric_versions": _thaw(self.metric_versions),
            "dataset": _thaw(self.dataset),
            "results": _thaw(self.results),
            "compatibility": _thaw(self.compatibility),
            "corpus": _thaw(self.corpus),
            "metrics": tallies(self.metrics()),
            "scenarios": {name: tallies(self.metrics(name)) for name in self.scenarios()},
            "abstention_failures": self.abstention_failures(),
            "review": self.review(),
            "scoring": _thaw(self.scoring),
            "selection": _thaw(self.selection),
            "reviews": _thaw(self.reviews),
            "diagnostics": [item.to_dict() for item in self.diagnostics()],
            "cases": [
                {
                    "case_id": case.case_id,
                    "scenario": case.scenario,
                    "split": case.split,
                    "query": case.query,
                    "expected": _thaw(case.expected),
                    "observed": _thaw(case.observed),
                    "outcomes": {
                        name: {"state": o.state.value, "score": o.score, "detail": o.detail}
                        for name, o in case.outcomes.items()
                    },
                    "review": {kind: state.value for kind, state in case.review.items()},
                    "review_subject": case.review_subject,
                }
                for case in self.cases
            ],
        }

    def to_json(self) -> str:
        return _json(self.to_dict())

    def _table(self, metrics: dict[str, Tally]) -> list[str]:
        lines = [
            "| metric | pass | fail | unknown | error | needs review | n/a | applicable "
            "| pass rate | mean | mean of | scored / applicable | better |",
            "|" + "---|" * 13,
        ]
        for name, tally in metrics.items():
            scored = _scored(tally) + (" (incomplete)" if tally.incomplete else "")
            values = [self._label(name), *map(str, tally.counts.values())]
            values += [str(tally.applicable), _number(tally.pass_rate), _number(tally.mean_score)]
            values += [_mean_of(tally), scored, _better(tally)]
            lines.append("| " + " | ".join(values) + " |")
        return lines

    def to_markdown(self) -> str:
        abstention = self.abstention_failures()
        review = self.review()
        lines = [
            "# Evaluation report",
            "",
            f"- Dataset: {_code(self.dataset['id'])} version {_code(self.dataset['version'])}",
            f"- System: {_code(self.results['system']['name'])} version "
            f"{_code(self.results['system']['version'])}",
            f"- Cases: {len(self.cases)}, k = {self.k}",
            f"- Compatibility: {self.compatibility['status']}",
            f"- Input fingerprint: {_code(self.dataset['input_fingerprint'])}",
            f"- Label fingerprint: {_code(self.dataset['label_fingerprint'])}",
            *[f"- **Notice:** {_code(notice)}" for notice in self._notices()],
            "",
            "## Metrics",
            "",
            *self._table(self.metrics()),
            "",
            "Pass rate is pass / applicable cases. A mean covers only the scored cases: a case "
            "without a score is left out of it, not counted as zero. `score` means a fraction "
            "or a custom value; `count` means a number of items per case.",
            "",
            "`answer_checks` is a whole-phrase check against labels, not a judgment of "
            "correctness.",
            "",
            f"Abstention failures: guessed {len(abstention['guessed'])}, "
            f"over-abstained {len(abstention['over_abstained'])}.",
            "",
            "## Human review",
            "",
            *[
                f"{kind.title()}: {counts['pass']} passed, {counts['fail']} failed, "
                f"{counts['needs_review']} need review."
                for kind, counts in review.items()
            ],
            "",
            "## By scenario",
        ]
        for name in self.scenarios():
            lines += ["", f"### {_code(name)}", "", *self._table(self.metrics(name))]
        if self.corpus is not None:
            lines += ["", "## Corpus inventory", ""]
            lines += [f"- {_code(line)}" for line in self._corpus_lines()]
        lines += ["", "## Cases"]
        diagnostics = self.diagnostics()
        for case in self.cases:
            lines += ["", f"### {_code(case.case_id)}", "", f"- Query: {_code(case.query)}"]
            labels = {name: value for name, value in case.expected.items() if value is not None}
            lines.append(f"- expected: {_code(labels)}" if labels else "- expected: not labelled")
            if case.observed is None:
                lines.append("- No result")
            else:
                for key, value in case.observed.items():
                    lines.append(f"- {key}: {'not recorded' if value is None else _code(value)}")
            for metric in self.metric_versions:
                outcome = case.outcomes[metric]
                detail = f" {_code(outcome.detail)}" if outcome.detail else ""
                if outcome.state is not State.NOT_APPLICABLE:
                    lines.append(f"- {self._label(metric)}: **{outcome.state.value}**{detail}")
                elif self._informational(case, metric):
                    label = self._label(metric)
                    lines.append(f"- {label}: informational, not pass or fail{detail}")
            judged = [
                f"{kind} **{state.value}**"
                for kind, state in case.review.items()
                if state in (State.PASS, State.FAIL, State.NEEDS_REVIEW)
            ]
            if judged:
                subject = _code(case.review_subject)
                lines.append(f"- review: {', '.join(judged)}; review_subject {subject}")
            for item in diagnostics:
                if item.case_id != case.case_id:
                    continue
                lines.append(f"- diagnosis **{item.code}** ({item.certainty}): {item.explanation}")
                lines += [f"  - observed: {_code(fact)}" for fact in item.facts]
                lines.append(f"  - next: {item.next_experiment}")
                lines += [f"  - rerun: {_code(step)}" for step in item.reproduce]
        return "\n".join(lines) + "\n"

    def save(self, directory: str | os.PathLike[str]) -> None:
        """Write ``report.json`` and ``report.md``, replacing earlier ones."""
        _write_files(directory, {"report.json": self.to_json(), "report.md": self.to_markdown()})
