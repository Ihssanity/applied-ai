"""Load a saved ``report.json`` without trusting it.

Everything that can be derived is derived again from the per-case data and must match:
built-in metric outcomes from expected and observed values, the label fingerprint from the
labels, then every count, rate and diagnostic. A custom metric's outcome and a human judgment
cannot be recomputed, and a report is not signed: this catches edits and damage, not a
carefully forged file.
"""

from __future__ import annotations

import json
import os
from dataclasses import replace
from typing import Literal

from pydantic import Field, JsonValue, ValidationError

from kernvix.errors import SchemaError
from kernvix.evaluation.io import StrPath, _parse_object, _read
from kernvix.evaluation.metrics import (
    BUILTIN_METRICS,
    BUILTIN_SCORES,
    REVIEW_KINDS,
    Outcome,
    State,
    observed,
)
from kernvix.evaluation.report import REPORT_VERSION, CaseReport, Report
from kernvix.evaluation.runner import _DIRECTIONS, _METRIC_NAME, _corpus_differences, _review
from kernvix.evaluation.schema import (
    Amount,
    Case,
    Corpus,
    DatasetRef,
    Expected,
    Fingerprint,
    Granularity,
    Id,
    Result,
    SystemInfo,
    Text,
    Usage,
    _label_fingerprint,
    _Model,
    _schema_error,
)


class _Outcome(_Model):
    state: State
    detail: str
    score: int | float | None


class _Retrieved(_Model):
    id: Id
    rank: int = Field(ge=1)
    score: float | None


class _Observed(_Model):
    answer: str | None
    abstained: bool | None
    escalated: bool | None
    citations: list[Id] | None
    latency_ms: Amount | None
    usage: Usage | None
    retrieved: list[_Retrieved] | None
    error: Id | None


class _Case(_Model):
    case_id: Id
    scenario: Id
    split: Literal["dev", "heldout"]
    query: Text
    expected: Expected
    observed: _Observed | None
    outcomes: dict[str, _Outcome]
    review: dict[Literal["correctness", "grounding"], State]
    review_subject: Fingerprint | None


class _Dataset(_Model):
    id: Id
    version: Id
    evidence_granularity: Granularity | None
    input_fingerprint: Fingerprint
    label_fingerprint: Fingerprint


class _Results(_Model):
    system: SystemInfo
    dataset: DatasetRef | None
    evidence_granularity: Granularity | None
    subset: list[Id] | None
    sha256: Fingerprint


class _Compatibility(_Model):
    status: Literal["verified", "unverified"]
    problems: list[str]
    granularity_checked: bool
    missing_case_ids: list[Id]
    rescored: bool
    source_version: Id | None


class _Corpus(_Model):
    corpus_version: Id | None
    ids: list[Id]
    not_in_corpus: dict[str, dict[str, list[str]]]


class _Reviews(_Model):
    sha256: Fingerprint
    applied: dict[Id, Id]
    stale: list[Id]


class _Report(_Model):
    report_version: int
    evaluator_version: str
    k: int = Field(ge=1)
    metric_versions: dict[str, str]
    scoring: dict[str, list[str]]
    dataset: _Dataset
    results: _Results
    compatibility: _Compatibility
    corpus: _Corpus | None
    selection: list[Id] | None
    reviews: _Reviews | None
    cases: list[_Case] = Field(min_length=1)
    # Derived: recomputed and compared, never read.
    metrics: JsonValue
    scenarios: JsonValue
    abstention_failures: JsonValue
    review: JsonValue
    diagnostics: JsonValue
    content_sha256: JsonValue


class _Inconsistent(ValueError):
    pass


# Before the rename, version 4 reports printed this command in their rerun steps.
_FORMER_COMMAND = "applied-ai"


def load_report(path: StrPath) -> Report:
    """Read a version 4 ``report.json`` and check that it agrees with itself."""
    name = os.fspath(path)
    text = _read(name)
    data = _parse_object(name, text, None)
    version = data.get("report_version")
    if type(version) is not int or version != REPORT_VERSION:
        reason = (
            f"unsupported report version; this release reads version {REPORT_VERSION}. "
            "Score the saved results again"
        )
        raise SchemaError(name, reason, field="report_version")
    try:
        saved = _Report.model_validate_json(text)
    except ValidationError as error:
        raise _schema_error(name, error) from None
    try:
        report = _rebuild(saved)
        if json.loads(report.to_json()) != data:
            # The whole document must match one rendering; nothing supplied is taken over.
            report = replace(report, _command=_FORMER_COMMAND)
            if json.loads(report.to_json()) != data:
                raise _Inconsistent("its totals, diagnostics or checksum do not match its contents")
    except _Inconsistent as error:
        raise SchemaError(name, f"inconsistent report: {error}") from None
    return report


def _require(condition: bool, problem: str) -> None:
    if not condition:
        raise _Inconsistent(problem)


def _rebuild(saved: _Report) -> Report:
    _check_metrics(saved)
    ids = [case.case_id for case in saved.cases]
    _require(ids == sorted(set(ids)), "cases must be unique and ordered by ID")
    _require(saved.selection in (None, ids), "the selection does not match the cases")
    applied = {} if saved.reviews is None else saved.reviews.applied

    cases = tuple(_case(case, saved, case.case_id in applied) for case in saved.cases)
    _require(set(applied) <= set(ids), "a review applies to a case that is not in the report")
    _check_identity(saved, cases)

    if saved.corpus is not None:
        _require(saved.corpus.ids == sorted(set(saved.corpus.ids)), "corpus IDs are not a set")
        inventory = Corpus(corpus_version=saved.corpus.corpus_version, ids=saved.corpus.ids)
        differences = _corpus_differences(inventory, cases)["not_in_corpus"]
        _require(
            saved.corpus.not_in_corpus == differences,
            "the corpus differences do not match the cases",
        )
    return Report(
        k=saved.k,
        evaluator_version=saved.evaluator_version,
        metric_versions=saved.metric_versions,
        scoring={name: (value[0], value[1]) for name, value in saved.scoring.items()},
        dataset=saved.dataset.model_dump(),
        results=saved.results.model_dump(),
        compatibility=saved.compatibility.model_dump(),
        corpus=None if saved.corpus is None else saved.corpus.model_dump(),
        cases=cases,
        selection=None if saved.selection is None else tuple(saved.selection),
        reviews=None if saved.reviews is None else saved.reviews.model_dump(),
    )


def _check_metrics(saved: _Report) -> None:
    versions = saved.metric_versions
    for name, (version, _) in BUILTIN_METRICS.items():
        _require(
            versions.get(name) == version,
            f"metric {name} has another version; score the saved results again",
        )
    _require(
        all(_METRIC_NAME.fullmatch(name) and name not in REVIEW_KINDS for name in versions),
        "a metric name is invalid",
    )
    for name, value in saved.scoring.items():
        if name in BUILTIN_METRICS:
            valid = tuple(value) == BUILTIN_SCORES.get(name)
        else:
            valid = name in versions and len(value) == 2 and value[0] == "mean_score"
            valid = valid and value[1] in _DIRECTIONS
        _require(valid, f"the scoring of {name} is not valid")
    _require(set(BUILTIN_SCORES) <= set(saved.scoring), "a built-in scoring rule is missing")


def _case(saved: _Case, report: _Report, reviewed: bool) -> CaseReport:
    where = f"case {saved.case_id}"
    _require(set(saved.outcomes) == set(report.metric_versions), f"{where}: metrics differ")
    case = Case(
        id=saved.case_id,
        query=saved.query,
        scenario=saved.scenario,
        split=saved.split,
        expected=saved.expected,
    )
    seen = None if saved.observed is None else saved.observed.model_dump()
    result = None
    if seen is not None:
        error = seen["error"]
        record = {**seen, "case_id": saved.case_id}
        record["error"] = None if error is None else {"type": error}
        try:
            result = Result.model_validate(record)
        except ValidationError:
            raise _Inconsistent(f"{where}: the observed result is not valid") from None

    outcomes = {}
    for name, outcome in saved.outcomes.items():
        try:
            outcomes[name] = Outcome(outcome.state, outcome.detail, outcome.score)
        except ValueError:
            raise _Inconsistent(f"{where}: the {name} outcome is not valid") from None
        if name in BUILTIN_METRICS:
            expected_outcome: object = BUILTIN_METRICS[name][1](case, result, report.k)
        else:
            expected_outcome = observed(result)
            if not isinstance(expected_outcome, Outcome):
                _require(
                    outcome.score is None or name in report.scoring,
                    f"{where}: metric {name} has a score but no scoring rule",
                )
                continue
        _require(
            outcomes[name] == expected_outcome,
            f"{where}: the {name} outcome does not match the recorded data",
        )

    default = _review(result)
    _require(set(saved.review) == set(REVIEW_KINDS), f"{where}: review kinds differ")
    judged = [kind for kind in REVIEW_KINDS if saved.review[kind] is not default]
    _require(
        all(
            default is State.NEEDS_REVIEW and saved.review[kind] in (State.PASS, State.FAIL)
            for kind in judged
        )
        and bool(judged) == reviewed,
        f"{where}: the review states do not match the result and applied reviews",
    )
    _require(
        (saved.review_subject is None) == (result is None or result.error is not None),
        f"{where}: the review subject does not match the result",
    )
    return CaseReport(
        case_id=saved.case_id,
        scenario=saved.scenario,
        split=saved.split,
        query=saved.query,
        expected=saved.expected.model_dump(),
        observed=seen,
        outcomes=outcomes,
        review={kind: saved.review[kind] for kind in REVIEW_KINDS},
        review_subject=saved.review_subject,
    )


def _check_identity(saved: _Report, cases: tuple[CaseReport, ...]) -> None:
    dataset, results, compatibility = saved.dataset, saved.results, saved.compatibility
    if saved.selection is None:  # a selection leaves labels out, so it cannot be checked
        labels = _label_fingerprint(
            (
                (case.case_id, case.expected.model_dump(mode="json"), case.scenario, case.split)
                for case in saved.cases
            ),
            dataset.evidence_granularity,
        )
        _require(labels == dataset.label_fingerprint, "labels do not match their fingerprint")

    declared = results.dataset
    fingerprint = None if declared is None else declared.fingerprint
    _require(
        fingerprint in (None, dataset.input_fingerprint)
        and (declared is None or declared.id == dataset.id),
        "the results belong to another dataset",
    )
    status = "unverified" if fingerprint is None else "verified"
    problems = [] if fingerprint else ["results carry no dataset fingerprint"]
    _require(
        compatibility.status == status and compatibility.problems == problems,
        "the compatibility status does not match the fingerprints",
    )
    source = None if declared is None else declared.version
    if compatibility.rescored:
        rescored_ok = compatibility.source_version == source and source not in (
            None,
            dataset.version,
        )
    else:
        rescored_ok = compatibility.source_version is None and source in (None, dataset.version)
    _require(rescored_ok, "the dataset version does not match")
    granularity = (dataset.evidence_granularity, results.evidence_granularity)
    checked = None not in granularity
    _require(
        compatibility.granularity_checked == checked
        and (not checked or granularity[0] == granularity[1]),
        "the evidence granularity does not match",
    )
    answered = {case.case_id for case in cases if case.observed is not None}
    _require(
        compatibility.missing_case_ids == [case.case_id for case in cases if case.observed is None],
        "the missing cases do not match",
    )
    if results.subset is not None:
        subset = set(results.subset)
        _require(answered <= subset, "a result is outside the declared subset")
        if saved.selection is None:
            _require(subset < {case.case_id for case in cases}, "the subset is not a subset")
