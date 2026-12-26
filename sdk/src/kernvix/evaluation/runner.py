"""Score saved results against a dataset. Offline: no provider, runtime or server."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Sequence

from kernvix import __version__
from kernvix.errors import IncompatibleError, SchemaError
from kernvix.evaluation.capturing import _selected
from kernvix.evaluation.metrics import (
    BUILTIN_METRICS,
    BUILTIN_SCORES,
    REVIEW_KINDS,
    Metric,
    Outcome,
    State,
    observed,
)
from kernvix.evaluation.report import CaseReport, Report
from kernvix.evaluation.schema import (
    Case,
    Compatibility,
    Corpus,
    Dataset,
    Result,
    ResultSet,
    Review,
    _compatibility,
    _hash,
    _review_subject,
    _snapshot,
)

_METRIC_NAME = re.compile(r"[a-z][a-z0-9_]*")
_DIRECTIONS = ("higher_is_better", "lower_is_better", "unspecified")


def evaluate(
    dataset: Dataset,
    results: ResultSet,
    *,
    corpus: Corpus | None = None,
    k: int = 5,
    extra_metrics: Sequence[Metric] = (),
    allow_version_mismatch: bool = False,
    case_ids: Sequence[str] | None = None,
    reviews: Sequence[Review] | None = None,
) -> Report:
    """Score every case of ``dataset``; a case without a result counts as an error.

    Inputs are validated once as detached copies, which are what gets scored and
    reported. Incompatible results raise ``IncompatibleError``. With
    ``allow_version_mismatch``, results for another dataset version are rescored if the
    dataset ID and input fingerprint match and nothing else differs.

    ``case_ids`` scores only those cases and marks the report as partial: it can never pass
    a gate. ``reviews`` are human judgments; one made for a different query, label, answer,
    citation or evidence is stale and is not applied.
    """
    if type(k) is not int or k < 1:
        raise ValueError("k must be a positive integer")
    if type(allow_version_mismatch) is not bool:  # "false" is truthy
        raise ValueError("allow_version_mismatch must be True or False")
    dataset = _snapshot(dataset, "<dataset>")
    results = _snapshot(results, "<results>")
    corpus = None if corpus is None else _snapshot(corpus, "<corpus>")
    custom = _named(extra_metrics)
    compatibility, source_version = _accept(dataset, results, allow_version_mismatch)

    wanted = None if case_ids is None else _selected(case_ids, dataset)
    judged = None if reviews is None else _by_case(reviews, dataset)
    by_case = {result.case_id: result for result in results.results}
    granularity = dataset.evidence_granularity or results.evidence_granularity
    cases = tuple(
        _score(granularity, case, by_case.get(case.id), k, custom, (judged or {}).get(case.id))
        for case in sorted(dataset.cases, key=lambda case: case.id)
        if wanted is None or case.id in wanted
    )
    versions = {name: version for name, (version, _) in BUILTIN_METRICS.items()}
    versions |= {name: metric.version for name, metric in custom.items()}
    # A custom metric's direction is its author's to declare; never assume one.
    scoring = BUILTIN_SCORES | {
        name: ("mean_score", _direction(metric))
        for name, metric in custom.items()
        if _direction(metric) != "unspecified"
        or any(case.outcomes[name].score is not None for case in cases)
    }
    declared = results.dataset
    return Report(
        k=k,
        evaluator_version=__version__,
        metric_versions=versions,
        scoring=scoring,
        dataset={
            "id": dataset.dataset_id,
            "version": dataset.dataset_version,
            "evidence_granularity": dataset.evidence_granularity,
            "input_fingerprint": dataset.fingerprint,
            "label_fingerprint": dataset.label_fingerprint,
        },
        results={
            "system": results.system.model_dump(),
            "dataset": None if declared is None else declared.model_dump(),
            "evidence_granularity": results.evidence_granularity,
            "subset": results.subset,
            "sha256": _digest(results),
        },
        compatibility={
            "status": compatibility.status,
            "problems": list(compatibility.problems),
            "granularity_checked": compatibility.granularity_checked,
            "missing_case_ids": sorted(
                case_id
                for case_id in compatibility.missing_case_ids
                if wanted is None or case_id in wanted
            ),
            "rescored": source_version is not None,
            "source_version": source_version,
        },
        corpus=None if corpus is None else _corpus_differences(corpus, cases),
        cases=cases,
        selection=None if wanted is None else tuple(sorted(wanted)),
        reviews=None if judged is None else _review_record(judged, cases),
    )


def _by_case(reviews: Sequence[Review], dataset: Dataset) -> dict[str, Review]:
    judged: dict[str, Review] = {}
    for review in reviews:
        review = _snapshot(review, "<reviews>")
        if review.case_id in judged:
            raise SchemaError("<reviews>", f"two reviews for case {review.case_id}")
        judged[review.case_id] = review
    unknown = sorted(set(judged) - {case.id for case in dataset.cases})
    if unknown:
        raise IncompatibleError(
            f"reviews name cases that the dataset does not have: {', '.join(unknown)}"
        )
    return judged


def _review_record(judged: dict[str, Review], cases: tuple[CaseReport, ...]) -> dict[str, object]:
    seen = {case.case_id: case.review_subject for case in cases if case.case_id in judged}
    return {
        "sha256": _hash([judged[case_id].model_dump(mode="json") for case_id in sorted(judged)]),
        "applied": {
            case_id: judged[case_id].reviewer
            for case_id, subject in seen.items()
            if judged[case_id].subject_sha256 == subject
        },
        "stale": [
            case_id
            for case_id, subject in seen.items()
            if judged[case_id].subject_sha256 != subject
        ],
    }


def _accept(
    dataset: Dataset, results: ResultSet, allow_version_mismatch: bool
) -> tuple[Compatibility, str | None]:
    """The compatibility to report, and the producer's version if this is a rescore."""
    compatibility = _compatibility(dataset, results)
    if compatibility.status != "incompatible":
        return compatibility, None
    declared = results.dataset
    hint = ""
    if declared is not None and declared.version not in (None, dataset.dataset_version):
        current = declared.model_copy(update={"version": dataset.dataset_version})
        # "verified" proves ID, input fingerprint, case IDs and granularity all agree.
        without_version = _compatibility(dataset, results.model_copy(update={"dataset": current}))
        if without_version.status == "verified":
            if allow_version_mismatch:
                return without_version, declared.version
            hint = " (only the version differs: rescoring can be allowed explicitly)"
    raise IncompatibleError("; ".join(compatibility.problems) + hint)


def _named(extra_metrics: Sequence[Metric]) -> dict[str, Metric]:
    named: dict[str, Metric] = {}
    for metric in extra_metrics:
        name, version = metric.name, metric.version
        if not (isinstance(name, str) and _METRIC_NAME.fullmatch(name)):
            raise ValueError("a metric name uses lower-case letters, digits and underscores")
        if name in BUILTIN_METRICS or name in named or name in REVIEW_KINDS:
            raise ValueError(f"metric name '{name}' is already used")
        if not (isinstance(version, str) and version):
            raise ValueError(f"metric '{name}' needs a version string")
        if _direction(metric) not in _DIRECTIONS:
            raise ValueError(f"metric '{name}' direction must be one of {', '.join(_DIRECTIONS)}")
        named[name] = metric
    return named


def _direction(metric: Metric) -> str:
    """The optional ``direction`` attribute of a custom metric."""
    declared = getattr(metric, "direction", None)
    return "unspecified" if declared is None else declared


def _custom(metric: Metric, case: Case, result: Result | None) -> Outcome:
    seen = observed(result)
    if isinstance(seen, Outcome):
        return seen
    try:
        # Copies, so a metric cannot change what other metrics or the report see.
        outcome = metric.score(case.model_copy(deep=True), seen.model_copy(deep=True))
    except Exception as error:  # one broken metric must not end the run
        return Outcome.error(f"metric raised {type(error).__name__}")
    if not isinstance(outcome, Outcome):
        return Outcome.error("metric did not return an Outcome")
    return outcome


def _review(result: Result | None) -> State:
    if result is None or result.error is not None:
        return State.ERROR
    if result.abstained:
        return State.NOT_APPLICABLE
    return State.UNKNOWN if result.answer is None else State.NEEDS_REVIEW


def _score(
    granularity: str | None,
    case: Case,
    result: Result | None,
    k: int,
    custom: dict[str, Metric],
    review: Review | None,
) -> CaseReport:
    outcomes = {name: score(case, result, k) for name, (_, score) in BUILTIN_METRICS.items()}
    outcomes |= {name: _custom(metric, case, result) for name, metric in custom.items()}
    seen = None
    if result is not None:
        seen = result.model_dump(
            include={"answer", "abstained", "escalated", "citations", "latency_ms", "usage"}
        )
        seen["retrieved"] = (
            None
            if result.retrieved is None
            else [
                item.model_dump(include={"id", "rank", "score"})
                for item in sorted(result.retrieved, key=lambda item: item.rank)
            ]
        )
        seen["error"] = None if result.error is None else result.error.type
    state = _review(result)
    judgments = {"correctness": state, "grounding": state}
    subject = None
    if result is not None and result.error is None:
        subject = _review_subject(granularity, case, result)
    if review is not None and review.subject_sha256 == subject:
        for kind in judgments:
            judgment = getattr(review, kind)
            if judgment is None:
                continue
            if state is not State.NEEDS_REVIEW:
                raise SchemaError("<reviews>", f"case {case.id} has no answer to judge for {kind}")
            judgments[kind] = State(judgment)
    return CaseReport(
        case_id=case.id,
        scenario=case.scenario,
        split=case.split,
        query=case.query,
        expected=case.expected.model_dump(),
        observed=seen,
        outcomes=outcomes,
        review=judgments,
        review_subject=subject,
    )


def _digest(results: ResultSet) -> str:
    content = results.model_dump(mode="json")
    content["results"].sort(key=lambda record: record["case_id"])
    payload = json.dumps(content, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _corpus_differences(corpus: Corpus, cases: tuple[CaseReport, ...]) -> dict[str, object]:
    """Facts only: a label may name a missing document on purpose."""
    known = set(corpus.ids)

    def unknown(ids: list[str]) -> list[str]:
        return sorted(set(ids) - known)

    found: dict[str, dict[str, list[str]]] = {"expected_evidence": {}, "retrieved": {}, "cited": {}}
    for case in cases:
        seen = case.observed or {}
        for kind, ids in (
            ("expected_evidence", case.expected["evidence"] or []),
            ("retrieved", [item["id"] for item in seen.get("retrieved") or []]),
            ("cited", seen.get("citations") or []),
        ):
            if unknown(ids):
                found[kind][case.case_id] = unknown(ids)
    return {
        "corpus_version": corpus.corpus_version,
        "ids": sorted(known),
        "not_in_corpus": found,
    }
