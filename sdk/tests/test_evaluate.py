"""Scoring, compatibility and reports. Expected numbers are worked out by hand."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from kernvix.cli import main
from kernvix.evaluation import (
    Case,
    Corpus,
    Dataset,
    Expected,
    IncompatibleError,
    Outcome,
    Report,
    Result,
    ResultError,
    ResultSet,
    RetrievedEvidence,
    SchemaError,
    State,
    SystemInfo,
    evaluate,
    load_corpus,
    load_dataset,
    load_results,
    save_results,
)

EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "standalone-eval"
DATASET = load_dataset(EXAMPLE / "cases.jsonl")
RESULTS = load_results(EXAMPLE / "sample-run.jsonl")

P, F, U, E, NA = State.PASS, State.FAIL, State.UNKNOWN, State.ERROR, State.NOT_APPLICABLE
ORDER = (
    "evidence_recall",
    "citation_coverage",
    "unexpected_citations",
    "citation_precision",
    "citations_retrieved",
    "abstention",
    "escalation",
    "answer_checks",
)


def states(report: Report, case_id: str) -> tuple[State, ...]:
    case = next(case for case in report.cases if case.case_id == case_id)
    return tuple(case.outcomes[name].state for name in ORDER)


def changed(case_id: str, **fields: Any) -> ResultSet:
    """The example results with some fields of one record replaced."""
    records = [
        item.model_copy(update=fields) if item.case_id == case_id else item
        for item in RESULTS.results
    ]
    return RESULTS.model_copy(update={"results": records})


@pytest.mark.parametrize(("k", "recall", "loan"), [(1, 0.5, F), (2, 1.0, P)])
def test_library_fixture(k: int, recall: float, loan: State) -> None:
    report = evaluate(DATASET, RESULTS, k=k)
    assert states(report, "loan-period") == (loan, F, NA, NA, P, P, P, F)
    assert states(report, "parking") == (NA, NA, P, NA, NA, P, NA, NA)
    assert states(report, "damaged-book") == (NA, NA, NA, NA, NA, P, P, NA)
    assert states(report, "opening-hours-ar") == (P, P, NA, NA, P, P, NA, P)

    metrics = report.metrics()
    tally = metrics["evidence_recall"]
    assert (tally.applicable, tally.mean_score, tally.pass_rate) == (2, recall, recall)
    assert (metrics["answer_checks"].applicable, metrics["answer_checks"].pass_rate) == (2, 0.5)
    assert (metrics["abstention"].applicable, metrics["abstention"].pass_rate) == (4, 1.0)
    precision = metrics["citation_precision"]
    assert (precision.applicable, precision.pass_rate, precision.mean_score) == (0, None, None)
    # The outdated document was cited and really was retrieved: two separate facts.
    loan_outcomes = next(c for c in report.cases if c.case_id == "loan-period").outcomes
    assert loan_outcomes["unexpected_citations"].score == 1
    assert loan_outcomes["citations_retrieved"].score == 1.0
    assert report.review()["correctness"] == report.review()["grounding"]
    assert report.review()["correctness"]["needs_review"] == 2


def test_parking_citation_expectation() -> None:
    added = evaluate(DATASET, changed("parking", citations=["hours@2026"]))
    omitted = evaluate(DATASET, changed("parking", citations=None))
    assert states(added, "parking")[2] is F
    assert states(omitted, "parking")[2] is U


def test_escalation_is_assessed_alone() -> None:
    before = states(evaluate(DATASET, RESULTS), "damaged-book")
    after = states(evaluate(DATASET, changed("damaged-book", escalated=False)), "damaged-book")
    assert [name for name, a, b in zip(ORDER, before, after, strict=True) if a != b] == [
        "escalation"
    ]
    assert after[ORDER.index("escalation")] is F


def one(expected: Expected, **result: Any) -> dict[str, Outcome]:
    data = Dataset(
        dataset_id="d",
        dataset_version="1",
        cases=[Case(id="a", query="q", scenario="s", expected=expected)],
    )
    results = ResultSet(system=SystemInfo(name="s", version="1"), results=[])
    if result:
        record = Result(case_id="a", **result)
        results = results.model_copy(update={"results": [record]})
    return evaluate(data, results).cases[0].outcomes


def ranked(*ids: str) -> list[RetrievedEvidence]:
    return [RetrievedEvidence(id=item, rank=rank) for rank, item in enumerate(ids, 1)]


def test_partial_and_repeated_evidence() -> None:
    outcome = one(Expected(evidence=["x", "y"]), retrieved=ranked("x", "x", "z"))
    assert (outcome["evidence_recall"].state, outcome["evidence_recall"].score) == (F, 0.5)


def test_exhaustive_citations() -> None:
    expected = Expected(citations=["x"], citations_exhaustive=True)
    outcome = one(expected, citations=["x", "y"], retrieved=ranked("x"))
    assert outcome["citation_coverage"].state is P
    assert outcome["unexpected_citations"].state is F
    assert (outcome["citation_precision"].state, outcome["citation_precision"].score) == (F, 0.5)
    assert (outcome["citations_retrieved"].state, outcome["citations_retrieved"].score) == (F, 0.5)


@pytest.mark.parametrize("record", [{}, {"error": ResultError(type="Timeout")}])
def test_missing_and_failed_results_are_errors_where_applicable(record: dict[str, Any]) -> None:
    labelled = one(Expected(evidence=["x"], behavior="answer"), **record)
    assert labelled["evidence_recall"].state is E
    assert labelled["abstention"].state is E
    assert labelled["citations_retrieved"].state is E
    assert labelled["escalation"].state is NA


def test_no_labels_and_no_observations_stay_distinct() -> None:
    unlabelled = one(Expected(), answer="x")
    assert {o.state for name, o in unlabelled.items() if name != "citations_retrieved"} == {NA}
    assert unlabelled["citations_retrieved"].state is U
    expected = Expected(behavior="answer", escalate=False, evidence=["x"], citations=["x"])
    silent = one(expected, metadata={})
    for name in ("evidence_recall", "citation_coverage", "abstention", "escalation"):
        assert silent[name].state is U, name


def test_dropping_a_result_never_raises_a_pass_rate() -> None:
    full = evaluate(DATASET, RESULTS, k=2).metrics()
    for dropped in RESULTS.results:
        rest = [item for item in RESULTS.results if item is not dropped]
        fewer = evaluate(DATASET, RESULTS.model_copy(update={"results": rest}), k=2).metrics()
        for name, tally in fewer.items():
            if tally.pass_rate is not None:
                assert tally.pass_rate <= (full[name].pass_rate or 1.0), (dropped.case_id, name)


class Broken:
    name, version = "broken", "1"

    def score(self, case: Case, result: Result) -> Outcome:
        if case.id == "parking":
            raise RuntimeError("sk-secret-in-message")
        for labels in (case.expected.evidence, result.citations):
            if labels:
                labels.clear()
        return Outcome.from_bool(True)


class Citations:
    name, version = "citation_count", "1"

    def score(self, case: Case, result: Result) -> Outcome:
        return Outcome.from_bool(True, score=len(result.citations or []))


def test_custom_metric_errors_and_mutation_are_contained() -> None:
    report = evaluate(DATASET, RESULTS, extra_metrics=[Broken(), Citations()])
    broken = report.metrics()["broken"]
    assert (broken.counts[P], broken.counts[E]) == (3, 1)
    assert "sk-secret" not in report.to_json() + report.to_markdown() + report.summary()
    assert report.metrics()["citation_count"].mean_score == 0.5  # 1 + 0 + 0 + 1 over 4
    assert states(report, "loan-period") == states(evaluate(DATASET, RESULTS), "loan-period")
    assert DATASET.cases[0].expected.evidence == ["loans@2026"]


@pytest.mark.parametrize("name", ["abstention", "Bad Name", "x|y"])
def test_metric_names_are_unique_and_plain(name: str) -> None:
    metric = Citations()
    metric.name = name
    with pytest.raises(ValueError, match="metric name"):
        evaluate(DATASET, RESULTS, extra_metrics=[metric])


@pytest.mark.parametrize("k", [0, -1, True, 1.0, "5"])
def test_k_is_a_positive_integer(k: Any) -> None:
    with pytest.raises(ValueError, match="k must"):
        evaluate(DATASET, RESULTS, k=k)


def test_reports_do_not_depend_on_record_order_and_are_detached() -> None:
    results = RESULTS.model_copy(deep=True)
    report = evaluate(DATASET, results)
    before = report.to_json()
    reordered_data = DATASET.model_copy(update={"cases": DATASET.cases[::-1]})
    reordered = results.model_copy(update={"results": results.results[::-1]})
    assert evaluate(reordered_data, reordered).to_json() == before
    results.results[0].citations.append("later")  # type: ignore[union-attr]
    assert report.to_json() == before


@pytest.mark.parametrize("target", ["results", "dataset"])
def test_mutated_inputs_are_refused(target: str) -> None:
    data, results = DATASET.model_copy(deep=True), RESULTS.model_copy(deep=True)
    if target == "results":
        results.results.append(results.results[0])
    else:
        data.cases.append(data.cases[0])
    with pytest.raises(SchemaError):
        evaluate(data, results)


def declare(**fields: Any) -> ResultSet:
    assert RESULTS.dataset is not None
    return RESULTS.model_copy(update={"dataset": RESULTS.dataset.model_copy(update=fields)})


def test_incompatible_results_are_refused() -> None:
    with pytest.raises(IncompatibleError, match="fingerprint"):
        evaluate(DATASET, declare(fingerprint="sha256:" + "0" * 64), allow_version_mismatch=True)
    with pytest.raises(IncompatibleError, match="only the version differs"):
        evaluate(DATASET, declare(version="0"))


def test_version_only_change_can_be_rescored_explicitly() -> None:
    old = declare(version="0")
    report = evaluate(DATASET, old, allow_version_mismatch=True)
    assert report.compatibility["rescored"] is True
    assert (report.compatibility["source_version"], report.dataset["version"]) == ("0", "1")
    assert "RESCORED" in report.summary()
    assert old.dataset is not None and old.dataset.version == "0"


@pytest.mark.parametrize(
    "broken",
    [
        declare(version="0", fingerprint=None),
        declare(version="0", id="other"),
        declare(version="0").model_copy(update={"evidence_granularity": "chunk"}),
    ],
    ids=["no-fingerprint", "other-id", "granularity"],
)
def test_rescoring_needs_everything_else_to_match(broken: ResultSet) -> None:
    with pytest.raises(IncompatibleError):
        evaluate(DATASET, broken, allow_version_mismatch=True)


def test_unverified_results_stay_visibly_unverified() -> None:
    report = evaluate(DATASET, RESULTS.model_copy(update={"dataset": None}))
    assert report.compatibility["status"] == "unverified"
    assert "UNVERIFIED" in report.summary() and "UNVERIFIED" in report.to_markdown()


def relabel(**changes: Any) -> Dataset:
    first = DATASET.cases[0].model_copy(update=changes)
    return DATASET.model_copy(update={"cases": [first, *DATASET.cases[1:]]})


def test_label_and_input_fingerprints_are_independent() -> None:
    corrected = relabel(expected=DATASET.cases[0].expected.model_copy(update={"answer": "3 weeks"}))
    assert corrected.fingerprint == DATASET.fingerprint
    assert corrected.label_fingerprint != DATASET.label_fingerprint
    asked = relabel(metadata={"tier": "gold"})
    assert asked.fingerprint != DATASET.fingerprint
    assert asked.label_fingerprint == DATASET.label_fingerprint
    for change in ({"scenario": "other"}, {"split": "heldout"}):
        assert relabel(**change).label_fingerprint != DATASET.label_fingerprint
    chunked = DATASET.model_copy(update={"evidence_granularity": "chunk"})
    assert chunked.label_fingerprint != DATASET.label_fingerprint
    same = relabel(notes="annotation").model_copy(update={"cases": DATASET.cases[::-1]})
    assert same.label_fingerprint == DATASET.label_fingerprint


def test_label_list_order_does_not_count() -> None:
    def fingerprint(evidence: list[str]) -> str:
        case = Case(id="a", query="q", scenario="s", expected=Expected(evidence=evidence))
        return Dataset(dataset_id="d", dataset_version="1", cases=[case]).label_fingerprint

    assert fingerprint(["x", "y"]) == fingerprint(["y", "x"])


@pytest.mark.parametrize(
    ("answer", "wanted", "state"),
    [
        ("الساعة\u200f العاشرة", "العاشرة", P),
        ("می\u200cشود", "میشود", P),
        ("21\u00a0DAYS", "21 days", P),
        ("2\u200b1 da\u00adys", "21 days", P),
        ("العَاشرة", "العاشرة", F),  # diacritics are significant
    ],
)
def test_answer_matching_policy(answer: str, wanted: str, state: State) -> None:
    expected = Expected.model_validate({"answer_checks": {"must_include": [wanted]}})
    assert one(expected, answer=answer)["answer_checks"].state is state


def test_invisible_characters_cannot_hide_a_contradiction() -> None:
    with pytest.raises(ValueError, match="occurs in"):
        Expected.model_validate(
            {"answer": "t\u200een", "answer_checks": {"must_not_include": ["ten"]}}
        )


def test_corpus_differences_are_facts_not_failures() -> None:
    corpus = Corpus(ids=["loans@2024", "hours@2026"])
    report = evaluate(DATASET, RESULTS, corpus=corpus)
    assert report.to_dict()["corpus"]["not_in_corpus"] == {
        "expected_evidence": {"loan-period": ["loans@2026"]},
        "retrieved": {"damaged-book": ["damage@2026"], "loan-period": ["loans@2026"]},
        "cited": {},
    }
    assert report.metrics() == evaluate(DATASET, RESULTS).metrics()


def test_exports_exclude_retrieved_text_and_error_messages() -> None:
    results = changed(
        "loan-period", retrieved=[RetrievedEvidence(id="loans@2026", rank=1, text="PRIVATE-DOC")]
    )
    failed = Result(case_id="parking", error=ResultError(type="Timeout", message="TOKEN-123"))
    results = results.model_copy(
        update={"results": [failed if r.case_id == "parking" else r for r in results.results]}
    )
    report = evaluate(DATASET, results)
    exported = report.to_json() + report.to_markdown() + report.summary()
    assert "PRIVATE-DOC" not in exported and "TOKEN-123" not in exported


def test_untrusted_output_is_inert() -> None:
    hostile = "<script>x</script> [a](http://e) `b` |\n# H \x1b[2J \u202e"
    report = evaluate(DATASET, changed("loan-period", answer=hostile))
    markdown = report.to_markdown()
    line = next(line for line in markdown.splitlines() if line.startswith("- answer: ``<script>"))
    assert line.endswith("``") and "\\x1b" in line and "\\u202e" in line
    assert "\x1b" not in markdown + report.summary()
    assert "\n# H" not in markdown
    assert json.loads(report.to_json())["cases"]


def test_cli_and_python_agree(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    files = [str(EXAMPLE / name) for name in ("cases.jsonl", "sample-run.jsonl", "corpus.json")]
    out = tmp_path / "new" / "report"
    arguments = ["eval", "run", files[0], files[1], "--corpus", files[2], "--k", "1"]
    assert main([*arguments, "--out", str(out)]) == 0
    report = evaluate(DATASET, RESULTS, corpus=load_corpus(files[2]), k=1)
    assert (out / "report.json").read_bytes() == report.to_json().encode("utf-8")
    assert (out / "report.md").read_bytes() == report.to_markdown().encode("utf-8")
    assert capsys.readouterr().out.startswith(report.summary())


def test_cli_refuses_bad_input(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    cases, results = str(EXAMPLE / "cases.jsonl"), str(tmp_path / "report.json")
    save_results(declare(version="0"), results)
    assert main(["eval", "run", cases, results]) == 2
    assert "only the version differs" in capsys.readouterr().err
    assert main(["eval", "run", cases, results, "--allow-version-mismatch"]) == 0
    before = Path(results).read_bytes()
    arguments = ["eval", "run", cases, results, "--allow-version-mismatch", "--out", str(tmp_path)]
    assert main(arguments) == 2
    assert "overwrite an input" in capsys.readouterr().err
    assert Path(results).read_bytes() == before
    with pytest.raises(SystemExit) as stopped:
        main(["eval", "run", cases, results, "--k", "0"])
    assert stopped.value.code == 2
    assert main(["eval", "run", cases, results, "--allow-version-mismatch", "--out", cases]) == 2
    assert "cannot write report" in capsys.readouterr().err
