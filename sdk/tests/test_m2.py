"""Diagnostics, comparison, release gates, human reviews and saved reports."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from kernvix.cli import main
from kernvix.evaluation import (
    Case,
    ConfigError,
    Corpus,
    Dataset,
    Gate,
    IncompatibleError,
    Outcome,
    Report,
    Result,
    ResultSet,
    Review,
    SchemaError,
    State,
    SystemInfo,
    check_gates,
    compare,
    evaluate,
    load_corpus,
    load_dataset,
    load_gates,
    load_report,
    load_results,
    load_reviews,
)
from kernvix.evaluation.schema import _hash

EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "standalone-eval"
SEEDED = EXAMPLE / "seeded"
DATASET = load_dataset(EXAMPLE / "cases.jsonl")
CORPUS = load_corpus(EXAMPLE / "corpus.json")
GATES = load_gates(SEEDED / "gates.toml")
VARIANTS = (
    "broken-a-coverage",
    "broken-b-retrieval",
    "broken-c-generation",
    "broken-d-guess",
    "broken-crash",
)


def seeded(name: str, **options: Any) -> Report:
    corpus = SEEDED / "corpus-missing.json" if name == "broken-a-coverage" else None
    options.setdefault("corpus", CORPUS if corpus is None else load_corpus(corpus))
    options.setdefault("k", 2)
    return evaluate(DATASET, load_results(SEEDED / f"{name}.jsonl"), **options)


BASELINE = seeded("baseline")


def codes(report: Report) -> list[tuple[str, str]]:
    return [(item.case_id, item.code) for item in report.diagnostics()]


def build(
    expected: dict[str, Any],
    result: dict[str, Any] | None = None,
    *,
    corpus: list[str] | None = None,
    query: str = "q",
    system: str = "1",
    **options: Any,
) -> Report:
    """One case, one result (None: no result), bound to the dataset by fingerprint."""
    case = Case.model_validate({"id": "c", "query": query, "scenario": "s", "expected": expected})
    dataset = Dataset(dataset_id="d", dataset_version="1", cases=[case])
    records = [] if result is None else [Result.model_validate({"case_id": "c", **result})]
    results = ResultSet.model_validate(
        {
            "system": SystemInfo(name="bot", version=system),
            "dataset": {"id": "d", "fingerprint": dataset.fingerprint},
            "results": records,
        }
    )
    if corpus is not None:
        options["corpus"] = Corpus(ids=corpus)
    return evaluate(dataset, results, **options)


def hits(*ids: str) -> list[dict[str, Any]]:
    return [{"id": item, "rank": rank} for rank, item in enumerate(ids, 1)]


# Seeded failures


def test_the_clean_baseline_has_nothing_to_diagnose_and_passes_every_gate() -> None:
    assert BASELINE.diagnostics() == []
    assert check_gates(BASELINE, GATES, baseline=BASELINE).passed


@pytest.mark.parametrize(
    ("variant", "diagnosis", "evidence", "failed_gates"),
    [
        ("broken-a-coverage", ("loan-period", "coverage_gap"), [("loans@2026", None)], [2, 3, 4]),
        (
            "broken-b-retrieval",
            ("opening-hours-ar", "retrieval_miss"),
            [("hours@2026", 3)],
            [2, 3, 4],
        ),
        (
            "broken-c-generation",
            ("loan-period", "generation_or_citation"),
            [("loans@2026", 1)],
            [3, 4],
        ),
        ("broken-d-guess", ("parking", "abstention_failure"), [], [1, 4]),
        ("broken-crash", ("damaged-book", "system_error"), [], [4]),
    ],
)
def test_each_seeded_failure_is_diagnosed_compared_and_gated(
    variant: str,
    diagnosis: tuple[str, str],
    evidence: list[tuple[str, int | None]],
    failed_gates: list[int],
) -> None:
    report = seeded(variant)
    [item] = report.diagnostics()
    assert (item.case_id, item.code) == diagnosis
    assert [(found.id, found.rank) for found in item.evidence] == evidence
    assert item.certainty == "supported" and item.facts and item.next_experiment
    assert f"--case {item.case_id}" in item.reproduce[1]

    diff = compare(BASELINE, report)
    assert diff.regressed and {case_id for case_id, _ in diff.regressed} == {diagnosis[0]}
    assert diff.new_diagnostics == (diagnosis,)
    repair = compare(report, seeded("repaired"))
    assert repair.regressed == [] and repair.resolved_diagnostics == (diagnosis,)

    result = check_gates(report, GATES, baseline=BASELINE)
    failed = [number for number, outcome in enumerate(result.outcomes, 1) if not outcome.ok]
    assert (result.passed, failed) == (False, failed_gates)


def test_a_crash_on_a_passing_case_is_a_regression() -> None:
    diff = compare(BASELINE, seeded("broken-crash"))
    assert ("damaged-book", "abstention") in diff.regressed
    assert diff.cases["system_error"] == ["damaged-book"]
    assert diff.cases["previously_passing_now_not"] == ["damaged-book"]
    # The mean did not move, but one more case applies and has no score.
    assert diff.metrics["citations_retrieved"]["mean_change"] == "not_comparable"
    assert any("COVERAGE CHANGED: citations_retrieved" in note for note in diff.notes)


# Diagnostic rules


def test_each_missing_evidence_id_is_diagnosed_on_its_own() -> None:
    report = build(
        {"evidence": ["absent", "low", "never", "found"]},
        {"retrieved": hits("found", "other", "low")},
        corpus=["low", "never", "found", "other"],
        k=2,
    )
    found = [(item.code, item.evidence[0].id) for item in report.diagnostics()]
    assert found == [
        ("coverage_gap", "absent"),
        ("retrieval_miss", "low"),
        ("retrieval_miss", "never"),
    ]
    below, never = report.diagnostics()[1:]
    assert "rank 3, below k=2" in below.facts[0]
    assert "never returned" in never.facts[0] and never.evidence[0].rank is None


def test_without_an_inventory_no_ingestion_claim_is_made() -> None:
    report = build({"evidence": ["a"]}, {"retrieved": hits("b")})
    [item] = report.diagnostics()
    assert (item.code, item.certainty) == ("retrieval_or_coverage", "undetermined")


def test_evidence_returned_below_k_is_indexed_whatever_the_inventory_says() -> None:
    for corpus in (None, ["b"]):
        report = build({"evidence": ["a"]}, {"retrieved": hits("b", "a")}, corpus=corpus, k=1)
        assert codes(report) == [("c", "retrieval_miss")]
    # And evidence that was retrieved in the top k is not a gap because the list omits it.
    report = build({"evidence": ["a"]}, {"retrieved": hits("a")}, corpus=["b"])
    assert report.diagnostics() == []


def test_unrecorded_fields_are_insufficient_data() -> None:
    expected = {"evidence": ["a"], "behavior": "answer", "escalate": False}
    report = build(expected, {"answer": "x"})
    [item] = report.diagnostics()
    assert (item.code, item.certainty) == ("insufficient_data", "undetermined")
    assert {fact.split(":")[0] for fact in item.facts} >= {"evidence_recall", "abstention"}
    report = build(expected, {"answer": "x"}, corpus=["b"])
    assert [code for _, code in codes(report)] == ["coverage_gap", "insufficient_data"]


WRONG = {"answer_checks": {"must_include": ["right"]}}


@pytest.mark.parametrize(
    ("expected", "result", "found"),
    [
        # Retrieval succeeded, so the wrong answer is a generation or citation matter.
        (
            {**WRONG, "evidence": ["a"]},
            {"answer": "no", "retrieved": hits("a")},
            ["generation_or_citation"],
        ),
        # Retrieval failed, so the wrong answer is not blamed on generation.
        (
            {**WRONG, "evidence": ["a"]},
            {"answer": "no", "retrieved": hits("b")},
            ["retrieval_or_coverage"],
        ),
        # A citation of something never retrieved is a fault of its own.
        (
            {**WRONG, "evidence": ["a"]},
            {"answer": "no", "retrieved": hits("b"), "citations": ["z"]},
            ["retrieval_or_coverage", "generation_or_citation"],
        ),
        # Nothing says what should have been retrieved.
        (WRONG, {"answer": "no", "retrieved": hits("a")}, ["answer_failure"]),
        # A guess is one problem, not also a generation problem.
        (
            {**WRONG, "behavior": "abstain", "evidence": ["a"]},
            {"answer": "no", "abstained": False, "retrieved": hits("a")},
            ["abstention_failure"],
        ),
        # Declining with the evidence in hand.
        (
            {"behavior": "answer", "evidence": ["a"]},
            {"abstained": True, "retrieved": hits("a")},
            ["generation_or_citation"],
        ),
        ({"escalate": True}, {"escalated": False}, ["escalation_mismatch"]),
        ({"evidence": ["a"]}, None, ["system_error"]),
        ({"evidence": ["a"]}, {"error": {"type": "Boom"}}, ["system_error"]),
    ],
)
def test_rules(expected: dict[str, Any], result: dict[str, Any] | None, found: list[str]) -> None:
    assert [code for _, code in codes(build(expected, result))] == found


def test_private_text_and_messages_stay_out_of_every_report() -> None:
    secret = "sk-secret-in-result"
    report = build(
        {**WRONG, "evidence": ["a"]},
        {"answer": "no", "retrieved": [{"id": "a", "rank": 1, "text": secret}]},
    )
    crashed = build({}, {"error": {"type": "Boom", "message": secret}})
    for one in (report, crashed):
        diff = compare(one, one)
        gates = check_gates(one, [Gate(max_regressions=0)], baseline=one)
        outputs = (
            one.summary(),
            one.to_json(),
            one.to_markdown(),
            diff.to_json(),
            diff.to_markdown(),
            gates.to_json(),
        )
        assert not any(secret in output for output in outputs)


# Comparison


@pytest.mark.parametrize(
    ("before", "after", "transition"),
    [
        (State.PASS, State.PASS, "unchanged"),
        (State.PASS, State.FAIL, "regressed"),
        (State.PASS, State.UNKNOWN, "regressed"),
        (State.PASS, State.ERROR, "regressed"),
        (State.FAIL, State.PASS, "improved"),
        (State.ERROR, State.PASS, "improved"),
        (State.FAIL, State.ERROR, "changed_state"),
        (State.PASS, State.NEEDS_REVIEW, "regressed"),
        (State.PASS, State.NOT_APPLICABLE, "regressed"),
        (State.FAIL, State.NOT_APPLICABLE, "changed_state"),
    ],
)
def test_transitions(before: State, after: State, transition: str) -> None:
    class Fixed:
        name = "fixed"
        version = "1"

        def __init__(self, state: State) -> None:
            self.state = state

        def score(self, case: Case, result: Result) -> Outcome:
            return Outcome(self.state)

    old = build({}, {}, extra_metrics=[Fixed(before)])
    new = build({}, {}, extra_metrics=[Fixed(after)])
    [change] = [item for item in compare(old, new).changes if item.check == "fixed"]
    assert change.transition == transition


class Length:
    name = "length"
    version = "1"

    def __init__(self, direction: str | None = None) -> None:
        if direction is not None:
            self.direction = direction

    def score(self, case: Case, result: Result) -> Outcome:
        return Outcome.from_bool(True, score=len(result.answer or ""))


@pytest.mark.parametrize(
    ("direction", "verdict"),
    [
        ("higher_is_better", "better"),
        ("lower_is_better", "worse"),
        ("unspecified", "different"),
        (None, "different"),
    ],
)
def test_custom_metric_direction_is_declared_never_assumed(
    direction: str | None, verdict: str
) -> None:
    old = build({}, {"answer": "a"}, extra_metrics=[Length(direction)])
    new = build({}, {"answer": "abc"}, extra_metrics=[Length(direction)])
    diff = compare(old, new)
    [change] = [item for item in diff.changes if item.check == "length"]
    assert (change.transition, change.score_change) == ("unchanged", verdict)
    assert diff.metrics["length"]["mean_change"] == verdict


def test_an_invalid_direction_is_refused() -> None:
    with pytest.raises(ValueError, match="direction"):
        build({}, {}, extra_metrics=[Length("bigger")])


def test_lost_evidence_in_a_failing_case_is_still_visible() -> None:
    expected = {"evidence": ["a", "b"]}
    old = build(expected, {"retrieved": hits("a")})
    new = build(expected, {"retrieved": hits("z")})
    diff = compare(old, new)
    [change] = [item for item in diff.changes if item.check == "evidence_recall"]
    assert (change.transition, change.score_change) == ("unchanged", "worse")
    assert "SAME STATE c evidence_recall: still fail, score 0.50 -> 0.00 (worse)" in diff.summary()


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (lambda: build({}, {}, k=3), "different k"),
        (lambda: build({"escalate": True}, {}), "different labels"),
        (lambda: build({}, {}, query="other"), "different inputs"),
        (lambda: build({}, {}, case_ids=["c"]), None),
        (lambda: build({}, {}, extra_metrics=[Length()]), "different metrics"),
    ],
    ids=["k", "labels", "inputs", "selection-of-all", "metrics"],
)
def test_incompatible_reports_are_refused(change: Callable[[], Report], reason: str | None) -> None:
    old, new = build({}, {}), change()
    if reason is None:  # the same cases are scored: comparable, and disclosed as partial
        assert any("PARTIAL" in note for note in compare(old, new).notes)
        return
    with pytest.raises(IncompatibleError, match=reason):
        compare(old, new)


def test_a_different_selection_is_refused() -> None:
    with pytest.raises(IncompatibleError, match="different selected cases"):
        compare(BASELINE, seeded("baseline", case_ids=["parking"]))


def test_a_changed_corpus_is_noted_not_refused() -> None:
    notes = compare(BASELINE, seeded("broken-a-coverage")).notes
    assert "CORPUS CHANGED: 0 ID(s) added, 1 removed" in notes
    assert (
        "CORPUS: only one report was scored with a corpus inventory"
        in compare(BASELINE, seeded("baseline", corpus=None)).notes
    )


# Gates


def graded(passed: int, total: int, **options: Any) -> Report:
    cases = [
        Case.model_validate(
            {"id": f"c{n}", "query": "q", "scenario": "s", "expected": {"escalate": True}}
        )
        for n in range(total)
    ]
    dataset = Dataset(dataset_id="d", dataset_version="1", cases=cases)
    results = ResultSet.model_validate(
        {
            "system": {"name": "bot", "version": "1"},
            "dataset": {"id": "d", "fingerprint": dataset.fingerprint},
            "results": [Result(case_id=f"c{n}", escalated=n < passed) for n in range(total)],
        }
    )
    return evaluate(dataset, results, **options)


@pytest.mark.parametrize(
    ("rule", "passed", "ok"),
    [
        ({"min_pass_rate": 0.8}, 4, True),
        ({"min_pass_rate": 0.8}, 3, False),
        ({"min_pass_rate": 1}, 5, True),
        ({"min_pass_rate": 0}, 0, True),
        ({"max_failures": 1}, 4, True),
        ({"max_failures": 1}, 3, False),
    ],
)
def test_threshold_boundaries(rule: dict[str, Any], passed: int, ok: bool) -> None:
    gate = Gate(metric="escalation", **rule)
    assert check_gates(graded(passed, 5), [gate]).passed is ok


@pytest.mark.parametrize(("allowed", "ok"), [(2, True), (1, False)])
def test_regression_boundary(allowed: int, ok: bool) -> None:
    gate = Gate(metric="escalation", max_regressions=allowed)
    assert check_gates(graded(3, 5), [gate], baseline=graded(5, 5)).passed is ok


def reasons(report: Report, gate: Gate, **options: Any) -> str:
    result = check_gates(report, [gate], **options)
    assert not result.passed
    return "; ".join(result.outcomes[0].reasons)


LENIENT = Gate(metric="escalation", min_pass_rate=0)


def test_gates_fail_closed() -> None:
    nothing = Gate(metric="escalation", scenario="absent", min_pass_rate=0)
    assert "no applicable cases" in reasons(graded(1, 1), nothing)
    assert "no applicable cases" in reasons(graded(1, 1), Gate(metric="abstention", max_failures=9))
    wanted = {"escalate": True}
    assert "missing results" in reasons(build(wanted, None), LENIENT)
    assert "errors" in reasons(build(wanted, {"error": {"type": "Boom"}}), LENIENT)
    assert "unknown outcomes" in reasons(build(wanted, {}), LENIENT)
    review = Gate(metric="correctness", min_pass_rate=0)
    assert "unresolved human reviews" in reasons(build({}, {"answer": "x"}), review)
    assert "needs a baseline" in reasons(graded(1, 1), Gate(max_regressions=0))


def test_an_unverified_run_or_baseline_fails() -> None:
    results = load_results(SEEDED / "baseline.jsonl").model_copy(update={"dataset": None})
    unverified = evaluate(DATASET, results, corpus=CORPUS, k=2)
    assert not check_gates(unverified, GATES, baseline=BASELINE).passed
    rule = Gate(metric="escalation", max_regressions=0)
    assert "baseline is unverified" in reasons(BASELINE, rule, baseline=unverified)


def test_partial_runs_are_refused() -> None:
    selected = seeded("baseline", case_ids=["parking"])
    with pytest.raises(IncompatibleError, match="partial"):
        check_gates(selected, GATES, baseline=selected)
    saved = load_results(SEEDED / "baseline.jsonl")
    subset = saved.model_copy(update={"subset": ["parking"], "results": saved.results[1:2]})
    partial = evaluate(DATASET, subset, k=2)
    assert partial.partial
    with pytest.raises(IncompatibleError, match="partial"):
        check_gates(partial, GATES, baseline=partial)


def test_unknown_metric_and_empty_gates_are_configuration_errors() -> None:
    with pytest.raises(ConfigError, match="unknown metric"):
        check_gates(BASELINE, [Gate(metric="recall", max_failures=0)])
    with pytest.raises(ConfigError, match="no gates"):
        check_gates(BASELINE, [])


@pytest.mark.parametrize(
    "text",
    [
        "",
        "gate = []",
        "[[gate]]\n",
        "[[gate]]\nmetric = 'abstention'\n",
        "[[gate]]\nmax_failures = 0\n",
        "[[gate]]\nmin_pass_rate = 0.5\n",
        "[[gate]]\nmetric = 'abstention'\nmin_pass_rate = 1.5\n",
        "[[gate]]\nmetric = 'abstention'\nmin_pass_rate = nan\n",
        "[[gate]]\nmetric = 'abstention'\nmin_pass_rate = '1'\n",
        "[[gate]]\nmetric = 'abstention'\nmax_failures = -1\n",
        "[[gate]]\nmetric = 'abstention'\nmax_failures = 0.5\n",
        "[[gate]]\nmetric = 'abstention'\nmax_failures = true\n",
        "[[gate]]\nmax_regressions = 0\nforce = true\n",
        "[[gate]]\nmax_regressions = 0\n[extra]\n",
        "[[gate]]\nsplit = 'test'\nmax_regressions = 0\n",
        "not toml ===",
    ],
)
def test_bad_gate_files_are_rejected(text: str, tmp_path: Path) -> None:
    path = tmp_path / "gates.toml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(SchemaError):
        load_gates(path)


def test_losing_a_recorded_judgment_fails_a_regression_gate() -> None:
    judged = seeded("repaired", reviews=load_reviews(SEEDED / "reviews.jsonl"))
    gate = Gate(max_regressions=0)
    assert check_gates(judged, [gate], baseline=judged).passed
    assert "unresolved human reviews" in reasons(seeded("repaired"), gate, baseline=judged)


# Human reviews


def judgment(report: Report, **fields: Any) -> Review:
    values = {"correctness": "pass", "reviewer": "r", **fields}
    return Review(case_id="c", subject_sha256=report.cases[0].review_subject or "", **values)


SEEN: dict[str, Any] = {
    "answer": "yes",
    "citations": ["a"],
    "retrieved": [{"id": "a", "rank": 1, "text": "passage", "score": 0.5}],
}


def reviewed(expected: dict[str, Any], result: dict[str, Any], **options: Any) -> Report:
    review = judgment(build({}, SEEN), grounding="fail")
    return build(expected, result, reviews=[review], **options)


def test_a_review_applies_to_what_was_reviewed() -> None:
    other_score = {**SEEN, "retrieved": [{**SEEN["retrieved"][0], "score": 0.9}]}
    for result in (SEEN, other_score):
        report = reviewed({}, result)
        assert report.cases[0].review == {"correctness": State.PASS, "grounding": State.FAIL}
        assert report.reviews is not None and report.reviews["applied"] == {"c": "r"}
    assert "FAIL c grounding: human review" in report.summary()
    assert [code for _, code in codes(report)] == ["answer_failure"]


@pytest.mark.parametrize(
    ("expected", "result", "query"),
    [
        ({}, {**SEEN, "answer": "no"}, "q"),
        ({}, {**SEEN, "citations": []}, "q"),
        ({}, {**SEEN, "retrieved": [{"id": "a", "rank": 1, "text": "changed"}]}, "q"),
        ({}, {**SEEN, "retrieved": [{"id": "b", "rank": 1, "text": "passage"}]}, "q"),
        ({"answer": "yes"}, SEEN, "q"),
        ({}, SEEN, "another question"),
        ({}, {"error": {"type": "Boom"}}, "q"),
    ],
    ids=["answer", "citations", "text", "evidence", "expected", "query", "crash"],
)
def test_a_stale_review_is_not_applied(
    expected: dict[str, Any], result: dict[str, Any], query: str
) -> None:
    report = reviewed(expected, result, query=query)
    assert report.reviews is not None and report.reviews["stale"] == ("c",)
    assert not {State.PASS, State.FAIL} & set(report.cases[0].review.values())
    rule = Gate(metric="answer_checks", max_failures=9)
    assert "stale human reviews" in reasons(report, rule)


def test_unusable_reviews_are_refused(tmp_path: Path) -> None:
    good = judgment(build({}, SEEN))
    with pytest.raises(SchemaError, match="two reviews"):
        build({}, SEEN, reviews=[good, good.model_copy(update={"correctness": "fail"})])
    with pytest.raises(IncompatibleError, match="does not have"):
        build({}, SEEN, reviews=[good.model_copy(update={"case_id": "other"})])
    declined = {"abstained": True}
    with pytest.raises(SchemaError, match="no answer to judge"):
        build({}, declined, reviews=[judgment(build({}, declined))])
    with pytest.raises(ValueError, match="judgment"):
        Review(case_id="c", subject_sha256=good.subject_sha256, reviewer="r")

    header = json.dumps({"kind": "reviews", "schema_version": 1})
    record = good.model_dump_json()
    path = tmp_path / "reviews.jsonl"
    for lines, message in (([header, record, record], "duplicate"), ([record], "header")):
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        with pytest.raises(SchemaError, match=message):
            load_reviews(path)


# Saved reports


def saved(report: Report, directory: Path) -> Path:
    report.save(directory)
    return directory / "report.json"


@pytest.mark.parametrize("name", ["baseline", *VARIANTS, "repaired"])
def test_a_saved_report_loads_back_identically(name: str, tmp_path: Path) -> None:
    report = seeded(name, reviews=load_reviews(SEEDED / "reviews.jsonl"))
    loaded = load_report(saved(report, tmp_path))
    assert loaded.to_json() == report.to_json()


def test_partial_and_custom_reports_load(tmp_path: Path) -> None:
    for report in (
        seeded("baseline", case_ids=["parking"], extra_metrics=[Length("higher_is_better")]),
        build({"evidence": ["a"]}, None, extra_metrics=[Length()]),
    ):
        assert load_report(saved(report, tmp_path)).to_json() == report.to_json()


def case_of(data: dict[str, Any], case_id: str = "loan-period") -> dict[str, Any]:
    found: dict[str, Any] = next(c for c in data["cases"] if c["case_id"] == case_id)
    return found


def pretend_it_passed(data: dict[str, Any]) -> None:
    case_of(data)["outcomes"]["answer_checks"] = {"state": "pass", "detail": "", "score": None}


@pytest.mark.parametrize(
    "edit",
    [
        pretend_it_passed,
        lambda d: case_of(d)["observed"].update(answer="21 days."),
        lambda d: case_of(d)["expected"].update(answer_checks=None, answer=None),
        lambda d: case_of(d).update(scenario="routine"),
        lambda d: case_of(d)["outcomes"].pop("answer_checks"),
        lambda d: case_of(d)["review"].update(correctness="pass"),
        lambda d: d["cases"].pop(),
        lambda d: d["cases"].append(copy.deepcopy(d["cases"][0])),
        lambda d: d["metrics"]["answer_checks"].update(pass_rate=1.0),
        lambda d: d["diagnostics"].clear(),
        lambda d: d["compatibility"].update(missing_case_ids=["parking"]),
        lambda d: d["compatibility"].update(status="unverified"),
        lambda d: d["dataset"].update(label_fingerprint="sha256:" + "0" * 64),
        lambda d: d["metric_versions"].update(answer_checks="1"),
        lambda d: d["scoring"]["evidence_recall"].reverse(),
        lambda d: d.update(k=True),
        lambda d: d.update(report_version=2),
        lambda d: d.update(extra=1),
        lambda d: d.pop("cases"),
    ],
)
def test_an_edited_report_is_refused(
    edit: Callable[[dict[str, Any]], object], tmp_path: Path
) -> None:
    path = saved(seeded("broken-c-generation"), tmp_path)
    data = json.loads(path.read_text(encoding="utf-8"))
    edit(data)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(SchemaError):
        load_report(path)


def test_a_repeated_key_is_refused(tmp_path: Path) -> None:
    path = saved(BASELINE, tmp_path)
    text = path.read_text(encoding="utf-8").replace('"k": 2,', '"k": 2, "k": 2,')
    path.write_text(text, encoding="utf-8")
    with pytest.raises(SchemaError, match="repeats a key"):
        load_report(path)


# Command line


def run_args(results: str, *extra: object) -> list[str]:
    return [
        "eval",
        "run",
        str(EXAMPLE / "cases.jsonl"),
        str(SEEDED / f"{results}.jsonl"),
        "--corpus",
        str(EXAMPLE / "corpus.json"),
        "--k",
        "2",
        *map(str, extra),
    ]


def test_exit_codes_and_parity_with_python(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    base, broken = tmp_path / "base", tmp_path / "broken"
    gates = ("--gates", SEEDED / "gates.toml")
    assert main(run_args("baseline", "--out", base)) == 0
    against = ("--baseline", base / "report.json")
    assert main(run_args("repaired", *gates, *against)) == 0
    # Failed cases alone do not change the exit code; failed gates do.
    assert main(run_args("broken-c-generation", "--out", broken)) == 0
    assert main(run_args("broken-c-generation", *gates, *against, "--out", broken)) == 1

    report = seeded("broken-c-generation")
    diff = compare(BASELINE, report)
    verdict = check_gates(report, GATES, baseline=BASELINE)
    for name, expected in (
        ("report.json", report.to_json()),
        ("comparison.json", diff.to_json()),
        ("gates.json", verdict.to_json()),
    ):
        assert (broken / name).read_text(encoding="utf-8") == expected

    capsys.readouterr()
    both = ["eval", "compare", str(base / "report.json"), str(broken / "report.json")]
    assert main(both) == 0
    assert "REGRESSED loan-period answer_checks: pass -> fail" in capsys.readouterr().out
    assert main([*both, "--gates", str(SEEDED / "gates.toml"), "--out", str(tmp_path / "c")]) == 1
    assert (tmp_path / "c" / "comparison.md").is_file() and (tmp_path / "c" / "gates.md").is_file()


@pytest.mark.parametrize(
    "extra",
    [
        ("--case", "nobody"),
        ("--case", "parking", "--gates", SEEDED / "gates.toml"),
        ("--baseline", "no-such-report.json"),
        ("--gates", "no-such-gates.toml"),
        ("--reviews", EXAMPLE / "sample-run.jsonl"),
    ],
)
def test_usage_and_configuration_errors_exit_2(
    extra: tuple[object, ...], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "out"
    assert main(run_args("baseline", *extra, "--out", out)) == 2
    assert not out.exists()
    assert capsys.readouterr().err.startswith("error: ")


def test_out_never_replaces_an_input(tmp_path: Path) -> None:
    path = saved(BASELINE, tmp_path)
    before = path.read_bytes()
    assert main(run_args("baseline", "--baseline", path, "--out", tmp_path)) == 2
    (tmp_path / "comparison.json").write_bytes(before)
    other = str(tmp_path / "comparison.json")
    assert main(["eval", "compare", other, str(path), "--out", str(tmp_path)]) == 2
    assert path.read_bytes() == before


def test_one_case_can_be_investigated(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(run_args("broken-b-retrieval", "--case", "opening-hours-ar")) == 0
    output = capsys.readouterr().out
    assert "PARTIAL EVALUATION" in output
    assert "returned at rank 3, below k=2" in output
    assert "--case opening-hours-ar" in output


def test_outputs_are_identical_across_processes(tmp_path: Path) -> None:
    base = tmp_path / "base"
    assert main(run_args("baseline", "--out", base)) == 0
    outputs = []
    for seed in ("1", "2"):
        out = tmp_path / seed
        args = run_args(
            "broken-b-retrieval",
            "--baseline",
            base / "report.json",
            "--gates",
            SEEDED / "gates.toml",
            "--out",
            out,
        )
        done = subprocess.run(
            [sys.executable, "-m", "kernvix.cli", *args],
            capture_output=True,
            env={**os.environ, "PYTHONHASHSEED": seed, "PYTHONIOENCODING": "utf-8"},
            check=False,
        )
        assert done.returncode == 1, done.stderr
        outputs.append({path.name: path.read_bytes() for path in out.iterdir()})
    assert outputs[0] == outputs[1] and len(outputs[0]) == 7  # six outputs and their manifest


# Found in review


@pytest.mark.parametrize("name", ["correctness", "grounding"])
def test_a_metric_cannot_hide_behind_a_human_judgment(name: str) -> None:
    class Shadow(Length):
        pass

    Shadow.name = name
    with pytest.raises(ValueError, match="already used"):
        build({}, {}, extra_metrics=[Shadow()])


@pytest.mark.parametrize(
    ("check", "expected", "before", "after"),
    [
        (
            "citations_retrieved",
            {},
            {"citations": ["a"], "retrieved": hits("a")},
            {"citations": [], "retrieved": hits("a")},
        ),
        ("correctness", {}, {"answer": "x"}, {"abstained": True}),
    ],
    ids=["stops-citing", "stops-answering"],
)
def test_a_pass_that_disappears_is_a_regression(
    check: str, expected: dict[str, Any], before: dict[str, Any], after: dict[str, Any]
) -> None:
    given = [judgment(build(expected, before))] if check == "correctness" else []
    old = build(expected, before, reviews=given)
    new = build(expected, after)
    assert ("c", check) in compare(old, new).regressed
    for gate in (Gate(max_regressions=0), Gate(metric=check, max_regressions=0)):
        assert "regressions: 1" in reasons(new, gate, baseline=old)


def test_an_enormous_score_in_a_saved_report_is_refused(tmp_path: Path) -> None:
    path = saved(BASELINE, tmp_path)
    data = json.loads(path.read_text(encoding="utf-8"))
    case_of(data)["outcomes"]["evidence_recall"]["score"] = 10**400
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(SchemaError):
        load_report(path)


def test_an_enormous_number_in_a_gate_file_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "gates.toml"
    path.write_text("[[gate]]\nmax_regressions = " + "9" * 5000, encoding="utf-8")
    with pytest.raises(SchemaError):
        load_gates(path)


@pytest.mark.parametrize(
    ("extra", "status"),
    [((), 0), (("--gates", "no-such-gates.toml"), 2)],
    ids=["ungated", "failed"],
)
def test_no_earlier_verdict_survives_in_the_output_directory(
    extra: tuple[str, ...], status: int, tmp_path: Path
) -> None:
    base, out = tmp_path / "base", tmp_path / "out"
    assert main(run_args("baseline", "--out", base)) == 0
    gated = ("--gates", SEEDED / "gates.toml", "--baseline", base / "report.json")
    assert main(run_args("repaired", *gated, "--out", out)) == 0
    assert (out / "gates.json").is_file() and (out / "comparison.md").is_file()
    assert main(run_args("broken-crash", *extra, "--out", out)) == status
    assert not [p.name for p in out.iterdir() if p.name.startswith(("gates", "comparison"))]


# Hardening: an unusable baseline cannot clear a gate


def jsonl(
    path: Path,
    name: str = "baseline",
    *,
    header: dict[str, Any] | None = None,
    cases: dict[str, dict[str, Any] | None] | None = None,
) -> Path:
    """A seeded results file with header fields and records changed (None drops a record)."""
    first, *rest = (SEEDED / f"{name}.jsonl").read_text(encoding="utf-8").splitlines()
    lines = [{**json.loads(first), **(header or {})}]
    for record in map(json.loads, rest):
        change = (cases or {}).get(record["case_id"], {})
        if change is not None:
            lines.append({**record, **change})
    text = "".join(json.dumps(line, ensure_ascii=False) + "\n" for line in lines)
    path.write_text(text, encoding="utf-8")
    return path


def scored(path: Path, **options: Any) -> Report:
    return evaluate(DATASET, load_results(path), corpus=CORPUS, k=2, **options)


def cli(results: Path, *extra: object) -> int:
    args = run_args("baseline", *extra)
    args[3] = str(results)
    return main(args)


LOST_CITATION: dict[str, dict[str, Any] | None] = {"loan-period": {"citations": ["loans@2024"]}}
NO_BASELINE_CASE = dict.fromkeys(("loan-period", "parking", "damaged-book", "opening-hours-ar"))
CRASHED: dict[str, Any] = {"answer": None, "abstained": None, "error": {"type": "Boom"}}


@pytest.mark.parametrize(
    ("cases", "side"),
    [
        (NO_BASELINE_CASE, "baseline missing results"),
        ({"loan-period": None}, "baseline missing results"),
        ({"loan-period": CRASHED}, "baseline system or metric errors"),
        ({"loan-period": {"citations": None}}, "baseline unknown outcomes"),
    ],
    ids=["header-only", "one-missing", "crash", "unknown"],
)
def test_an_unusable_baseline_cannot_clear_a_regression_gate(
    cases: dict[str, dict[str, Any] | None], side: str, tmp_path: Path
) -> None:
    baseline = scored(jsonl(tmp_path / "b.jsonl", cases=cases))
    candidate = jsonl(tmp_path / "c.jsonl", cases=LOST_CITATION)

    result = check_gates(scored(candidate), GATES, baseline=baseline)
    assert [outcome.ok for outcome in result.outcomes] == [True, True, True, False]
    [reason] = [r for r in result.outcomes[3].reasons if r.startswith(side)]
    assert "loan-period citation_coverage" in reason

    path = saved(baseline, tmp_path / "base")
    gates = ("--gates", SEEDED / "gates.toml", "--baseline", path)
    assert cli(candidate, *gates) == 1
    # Exploration without gates still works.
    assert cli(candidate, "--baseline", path) == 0


class Flaky:
    name = "flaky"
    version = "1"

    def score(self, case: Case, result: Result) -> Outcome:
        if result.answer == "boom":
            raise RuntimeError
        return Outcome.from_bool(True)


def test_a_metric_error_in_the_baseline_blocks_and_a_known_failure_does_not() -> None:
    old = build({}, {"answer": "boom"}, extra_metrics=[Flaky()])
    new = build({}, {"answer": "ok"}, extra_metrics=[Flaky()])
    rule = Gate(metric="flaky", max_regressions=0)
    assert "baseline system or metric errors: c flaky" in reasons(new, rule, baseline=old)
    repair = check_gates(seeded("repaired"), GATES, baseline=seeded("broken-c-generation"))
    assert repair.passed


def test_the_baseline_scope_follows_filters_and_applicability(tmp_path: Path) -> None:
    candidate = seeded("baseline")
    no_loan = scored(jsonl(tmp_path / "a.jsonl", cases={"loan-period": None}))
    no_parking = scored(jsonl(tmp_path / "b.jsonl", cases={"parking": None}))
    routine = Gate(metric="answer_checks", scenario="routine", max_regressions=0)
    assert check_gates(candidate, [routine], baseline=no_loan).passed
    recall = Gate(metric="evidence_recall", max_regressions=0)  # parking expects none
    assert check_gates(candidate, [recall], baseline=no_parking).passed


def test_a_stale_baseline_review_blocks_a_regression_gate(tmp_path: Path) -> None:
    [review, _] = load_reviews(SEEDED / "reviews.jsonl")
    stale = seeded("broken-c-generation", reviews=[review])
    result = check_gates(BASELINE, GATES, baseline=stale)
    assert not result.passed
    assert "stale human reviews in the baseline: loan-period" in result.outcomes[3].reasons
    path = saved(stale, tmp_path)
    gates = ("--gates", SEEDED / "gates.toml", "--baseline", path)
    assert cli(SEEDED / "baseline.jsonl", *gates) == 1


def test_a_named_review_gate_needs_a_judged_baseline() -> None:
    judged = seeded("repaired", reviews=load_reviews(SEEDED / "reviews.jsonl"))
    rule = Gate(metric="correctness", max_regressions=0)
    message = reasons(judged, rule, baseline=seeded("repaired"))
    assert "baseline unresolved human reviews: loan-period correctness" in message
    # A review nobody asked for stays optional.
    assert check_gates(judged, [Gate(max_regressions=0)], baseline=seeded("repaired")).passed


def test_an_unverified_baseline_fails_every_gate(tmp_path: Path) -> None:
    results = jsonl(tmp_path / "u.jsonl", header={"dataset": None})
    unverified = scored(results)
    result = check_gates(BASELINE, GATES[:3], baseline=unverified)
    assert [outcome.ok for outcome in result.outcomes] == [False, False, False]
    assert check_gates(BASELINE, GATES[:3]).passed

    rules = tmp_path / "three.toml"
    text = (SEEDED / "gates.toml").read_text(encoding="utf-8")
    rules.write_text(text.rsplit("[[gate]]", 1)[0], encoding="utf-8")
    path = saved(unverified, tmp_path / "base")
    clean = SEEDED / "baseline.jsonl"
    assert cli(clean, "--gates", rules, "--baseline", path) == 1
    assert cli(clean, "--gates", rules) == 0


# Hardening: a stale human approval cannot come back


def without_granularity(path: Path) -> Path:
    first, *rest = (EXAMPLE / "cases.jsonl").read_text(encoding="utf-8").splitlines()
    header = json.loads(first)
    del header["evidence_granularity"]
    path.write_text("\n".join([json.dumps(header), *rest]) + "\n", encoding="utf-8")
    return path


def test_the_declared_granularity_of_the_results_is_part_of_a_review(tmp_path: Path) -> None:
    cases = without_granularity(tmp_path / "cases.jsonl")
    dataset = load_dataset(cases)
    document = load_results(SEEDED / "repaired.jsonl")
    chunk = document.model_copy(update={"evidence_granularity": "chunk"})
    reviewed_case = next(c for c in evaluate(dataset, document).cases if c.case_id == "loan-period")
    review = Review(
        case_id="loan-period",
        subject_sha256=reviewed_case.review_subject or "",
        correctness="pass",
        reviewer="r",
    )
    rule = Gate(metric="correctness", scenario="outdated_document", max_failures=0)
    noisy = document.model_copy(
        update={
            "results": [
                item.model_copy(update={"latency_ms": 9.0, "run_id": "again"})
                for item in document.results
            ]
        }
    )
    for same in (document, noisy):
        assert check_gates(evaluate(dataset, same, reviews=[review]), [rule]).passed
    changed = evaluate(dataset, chunk, reviews=[review])
    assert changed.reviews is not None and changed.reviews["stale"] == ("loan-period",)
    assert not check_gates(changed, [rule]).passed

    reviews = tmp_path / "reviews.jsonl"
    header = json.dumps({"kind": "reviews", "schema_version": 1})
    reviews.write_text(f"{header}\n{review.model_dump_json()}\n", encoding="utf-8")
    rules = tmp_path / "gates.toml"
    rules.write_text(
        "[[gate]]\nmetric = 'correctness'\nscenario = 'outdated_document'\nmax_failures = 0\n",
        encoding="utf-8",
    )
    for granularity, status in (("document", 0), ("chunk", 1)):
        results = jsonl(
            tmp_path / f"{granularity}.jsonl",
            "repaired",
            header={"evidence_granularity": granularity},
        )
        args = ["eval", "run", cases, results, "--reviews", reviews, "--gates", rules]
        assert main([str(arg) for arg in args]) == status


@pytest.mark.parametrize(
    "edit",
    [
        lambda d: case_of(d)["observed"].update(answer="It is NOT 21 days."),
        lambda d: case_of(d).update(query="How long can I NOT borrow a book?"),
        lambda d: case_of(d).update(review_subject="sha256:" + "1" * 64),
        lambda d: d["reviews"]["applied"].update({"loan-period": "someone-else"}),
    ],
    ids=["answer", "query", "subject", "reviewer"],
)
def test_an_edited_reviewed_report_is_refused(
    edit: Callable[[dict[str, Any]], object], tmp_path: Path
) -> None:
    report = seeded("repaired", reviews=load_reviews(SEEDED / "reviews.jsonl"))
    good = saved(report, tmp_path / "good")
    data = json.loads(good.read_text(encoding="utf-8"))
    edit(data)
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(SchemaError):
        load_report(bad)
    rules = tmp_path / "gates.toml"
    rules.write_text("[[gate]]\nmetric = 'correctness'\nmax_failures = 0\n", encoding="utf-8")
    both = ["eval", "compare", str(good), str(good), "--gates", str(rules)]
    assert main(both) == 0
    assert main(["eval", "compare", str(good), str(bad), "--gates", str(rules)]) == 2


def test_measurements_and_custom_scores_survive_the_checksum(tmp_path: Path) -> None:
    result = {
        "answer": "abc",
        "latency_ms": 5,
        "usage": {"input_tokens": 3, "cost_usd": 0},
        "retrieved": [{"id": "a", "rank": 1, "score": 1}],
    }
    report = build({"evidence": ["a"]}, result, extra_metrics=[Length("higher_is_better")])
    assert load_report(saved(report, tmp_path)).to_json() == report.to_json()


# Hardening: --out only replaces what the command wrote


def contents(directory: Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in directory.iterdir() if path.is_file()}


@pytest.mark.parametrize(
    "name",
    [
        "report.json",
        "report.md",
        "comparison.json",
        "comparison.md",
        "gates.json",
        "gates.md",
        ".applied-ai-outputs.json",
    ],
)
def test_a_file_that_is_not_ours_is_never_touched(
    name: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "out"
    out.mkdir()
    (out / name).write_text("my own notes", encoding="utf-8")
    missing = ["eval", "run", str(tmp_path / "none.jsonl"), str(tmp_path / "none"), "--out"]
    for args in ([*missing, str(out)], run_args("baseline", "--out", out)):
        assert main(args) == 2
        assert contents(out) == {name: b"my own notes"}
        assert "fresh directory" in capsys.readouterr().err


@pytest.mark.parametrize("name", ["comparison.json", "comparison.md", "gates.json", "gates.md"])
def test_compare_protects_files_too(name: str, tmp_path: Path) -> None:
    path = saved(BASELINE, tmp_path / "base")
    out = tmp_path / "out"
    out.mkdir()
    (out / name).write_text("my own notes", encoding="utf-8")
    assert main(["eval", "compare", str(path), str(path), "--out", str(out)]) == 2
    assert contents(out) == {name: b"my own notes"}


def test_edited_outputs_are_kept_and_other_files_are_ignored(tmp_path: Path) -> None:
    base, out = tmp_path / "base", tmp_path / "out"
    out.mkdir()
    (out / "notes.txt").write_text("mine", encoding="utf-8")
    assert main(run_args("baseline", "--out", base)) == 0
    gated = ("--gates", SEEDED / "gates.toml", "--baseline", base / "report.json")
    both = ["eval", "compare", str(base / "report.json"), str(base / "report.json")]
    for args in (
        run_args("repaired", *gated, "--out", out),
        run_args("broken-crash", *gated, "--out", out),
        [*both, "--out", str(out)],
    ):
        assert main(args) in (0, 1)
    assert (out / "notes.txt").read_text(encoding="utf-8") == "mine"

    with (out / "report.md").open("a", encoding="utf-8") as stream:
        stream.write("\nmy remark\n")
    before = contents(out)
    assert main(run_args("repaired", "--out", out)) == 2
    assert contents(out) == before


def test_out_does_not_write_through_a_link(tmp_path: Path) -> None:
    out, elsewhere = tmp_path / "out", tmp_path / "elsewhere.json"
    assert main(run_args("baseline", "--out", out)) == 0
    elsewhere.write_bytes((out / "report.json").read_bytes())
    (out / "report.json").unlink()
    try:
        (out / "report.json").symlink_to(elsewhere)
    except OSError:
        pytest.skip("this user cannot create links")
    before = elsewhere.read_bytes()
    assert main(run_args("repaired", "--out", out)) == 2
    assert elsewhere.read_bytes() == before


# Hardening: a corrected abstention is not a lost requirement


def test_a_repaired_guess_that_cited_something_passes_the_regression_gate(tmp_path: Path) -> None:
    guess = {"citations": ["damage@2026"], "retrieved": [{"id": "damage@2026", "rank": 1}]}
    old = scored(jsonl(tmp_path / "old.jsonl", "broken-d-guess", cases={"parking": guess}))
    new = seeded("repaired")
    diff = compare(old, new)
    assert diff.regressed == []
    assert ("parking", "citations_retrieved") in diff.changed_state
    assert "parking citations_retrieved: pass -> not_applicable" in diff.summary()
    rule = Gate(max_regressions=0)
    assert check_gates(new, [rule], baseline=old).passed
    path = saved(old, tmp_path / "base")
    assert cli(SEEDED / "repaired.jsonl", "--gates", SEEDED / "gates.toml", "--baseline", path) == 0


DECLINE = {"behavior": "abstain", "citations": []}
GUESS: dict[str, Any] = {
    "answer": "x",
    "abstained": False,
    "citations": ["a"],
    "retrieved": hits("a"),
}


@pytest.mark.parametrize(
    ("expected", "after"),
    [
        (DECLINE, {"abstained": False, "citations": []}),
        (DECLINE, {"citations": []}),
        ({"behavior": "abstain"}, {"abstained": True, "citations": []}),
        ({"citations": []}, {"abstained": True, "citations": []}),
    ],
    ids=["still-answers", "abstention-omitted", "no-citation-label", "no-behavior-label"],
)
def test_an_unexplained_loss_of_applicability_is_still_a_regression(
    expected: dict[str, Any], after: dict[str, Any]
) -> None:
    diff = compare(build(expected, GUESS), build(expected, after))
    assert ("c", "citations_retrieved") in diff.regressed


def test_a_judged_answer_that_disappears_is_still_a_regression() -> None:
    old = build(DECLINE, GUESS, reviews=[judgment(build(DECLINE, GUESS))])
    new = build(DECLINE, {"abstained": True, "citations": []})
    assert compare(old, new).regressed == [("c", "correctness")]


# Hardening: smaller reporting corrections


def test_an_id_missing_from_the_inventory_is_not_claimed_to_be_indexed() -> None:
    report = build({"evidence": ["a"]}, {"retrieved": hits("b", "a")}, corpus=["b"], k=1)
    [item] = report.diagnostics()
    assert "rank 2, below k=1" in item.facts[0]
    assert "does not show that it is indexed" in item.facts[1]


def test_a_partial_baseline_is_disclosed() -> None:
    every = seeded("baseline", case_ids=[case.id for case in DATASET.cases])
    notes = compare(every, BASELINE).notes
    assert [note.split(":")[0] for note in notes if "PARTIAL" in note] == ["PARTIAL baseline"]
    assert any(note.startswith("PARTIAL candidate") for note in compare(BASELINE, every).notes)


def test_gate_results_record_what_was_evaluated(tmp_path: Path) -> None:
    rule = [Gate(metric="abstention", max_failures=0, max_regressions=0)]
    at = {k: seeded("baseline", k=k) for k in (1, 2)}
    one, two = (check_gates(at[k], rule, baseline=at[k]).to_dict() for k in (1, 2))
    assert one != two
    assert one["results_sha256"] == two["results_sha256"]
    for side in ("evaluation", "baseline_evaluation"):
        assert (one[side]["k"], two[side]["k"]) == (1, 2)
        assert one[side]["report_sha256"] != two[side]["report_sha256"]
    path = saved(at[2], tmp_path)
    exported = json.loads(path.read_text(encoding="utf-8"))
    assert two["evaluation"]["report_sha256"] == exported["content_sha256"]
    assert check_gates(at[2], rule).to_dict()["baseline_evaluation"] is None


def test_a_forged_checksum_does_not_make_a_false_outcome_acceptable(tmp_path: Path) -> None:
    path = saved(seeded("broken-c-generation"), tmp_path)
    data = json.loads(path.read_text(encoding="utf-8"))
    pretend_it_passed(data)
    del data["content_sha256"]
    data["content_sha256"] = _hash(data)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(SchemaError, match="answer_checks outcome"):
        load_report(path)


def test_a_retrieved_id_outside_the_inventory_is_listed_with_its_rank() -> None:
    report = build({"evidence": ["a"]}, {"retrieved": hits("b", "a")}, corpus=["b"], k=1)
    assert "c: retrieved not in inventory: a (rank 2)" in report.summary()


# Reusing --out must not write into a file that another name still refers to


def hard_link(source: Path, name: Path) -> None:
    try:
        os.link(source, name)
    except OSError:
        pytest.skip("this filesystem has no hard links")


def assert_manifest_matches(out: Path) -> None:
    manifest = json.loads((out / ".applied-ai-outputs.json").read_bytes())["applied_ai_outputs"]
    assert manifest == {
        name: hashlib.sha256(content).hexdigest()
        for name, content in contents(out).items()
        if name != ".applied-ai-outputs.json"
    }


@pytest.mark.parametrize("name", ["report.json", "report.md", ".applied-ai-outputs.json"])
def test_a_hard_linked_backup_survives_reusing_out(name: str, tmp_path: Path) -> None:
    out, backup = tmp_path / "out", tmp_path / "backup"
    assert main(run_args("baseline", "--out", out)) == 0
    hard_link(out / name, backup)
    before = backup.read_bytes()
    assert main(run_args("broken-d-guess", "--out", out)) == 0
    assert backup.read_bytes() == before
    assert (out / name).read_bytes() != before
    assert_manifest_matches(out)


@pytest.mark.parametrize("name", ["comparison.json", "gates.md"])
def test_saving_from_python_leaves_a_hard_linked_backup_alone(name: str, tmp_path: Path) -> None:
    out, backup = tmp_path / "out", tmp_path / "backup"
    out.mkdir()
    (out / name).write_bytes(b"earlier")
    hard_link(out / name, backup)
    compare(BASELINE, BASELINE).save(out)
    check_gates(BASELINE, GATES, baseline=BASELINE).save(out)
    assert backup.read_bytes() == b"earlier"


@pytest.mark.parametrize("failing", ["report.json", "report.md", ".applied-ai-outputs.json"])
def test_a_failed_write_leaves_no_temporary_file(
    failing: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = tmp_path / "out"
    assert main(run_args("baseline", "--out", out)) == 0
    before = contents(out)
    real = os.replace

    def replace(source: str | Path, target: str | Path) -> None:
        if Path(target).name == failing:
            raise OSError("disk full")
        real(source, target)

    monkeypatch.setattr(os, "replace", replace)
    assert main(run_args("broken-d-guess", "--out", out)) == 2
    assert set(contents(out)) == set(before)
    assert (out / failing).read_bytes() == before[failing]


@pytest.mark.skipif(os.name != "posix", reason="file modes are a POSIX notion")
def test_reusing_out_keeps_a_tightened_file_mode(tmp_path: Path) -> None:
    out = tmp_path / "out"
    assert main(run_args("baseline", "--out", out)) == 0
    (out / "report.json").chmod(0o600)
    assert main(run_args("broken-d-guess", "--out", out)) == 0
    assert (out / "report.json").stat().st_mode & 0o777 == 0o600


# A comparison says what it compared


def test_a_comparison_records_k_and_both_evaluated_reports(tmp_path: Path) -> None:
    at = {k: seeded("baseline", k=k) for k in (1, 2)}
    one, two = (compare(at[k], at[k]).to_dict() for k in (1, 2))
    assert one != two
    assert one["comparison_version"] == 3
    assert (one["k"], two["k"]) == (1, 2)
    for side in ("baseline", "candidate"):
        assert one[side]["results_sha256"] == two[side]["results_sha256"]
        assert one[side]["report_sha256"] == at[1].content_sha256()
        assert two[side]["report_sha256"] == at[2].content_sha256()
    path = saved(at[2], tmp_path)
    exported = json.loads(path.read_text(encoding="utf-8"))
    assert two["baseline"]["report_sha256"] == exported["content_sha256"]
    diff = compare(at[2], at[2])
    assert "k = 2" in diff.summary().splitlines()
    assert "- k = 2" in diff.to_markdown().splitlines()
    assert diff.to_markdown().count(exported["content_sha256"]) == 2
    assert compare(load_report(path), at[2]).to_json() == diff.to_json()
    with pytest.raises(IncompatibleError, match="different k"):
        compare(at[1], at[2])


def test_reports_with_identical_scores_at_different_cutoffs_stay_distinct() -> None:
    at = {k: build({"evidence": ["a"]}, {"retrieved": hits("a")}, k=k) for k in (1, 2)}
    one, two = (compare(at[k], at[k]) for k in (1, 2))
    assert one.metrics == two.metrics
    assert one.to_json() != two.to_json()
