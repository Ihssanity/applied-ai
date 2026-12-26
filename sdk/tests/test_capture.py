from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Any

import pytest

from kernvix.evaluation import (
    Case,
    CaseInput,
    Dataset,
    Expected,
    SchemaError,
    capture,
    check_compatibility,
    evaluate,
    load_results,
    save_results,
)

SYSTEM = {"name": "bot", "version": "1"}


def dataset() -> Dataset:
    labels = Expected(behavior="answer", evidence=["SECRET-LABEL"])
    return Dataset(
        dataset_id="d",
        dataset_version="7",
        evidence_granularity="chunk",
        cases=[
            Case(
                id=case_id,
                query=f"query {case_id}",
                scenario="SECRET-SCENARIO",
                notes="SECRET-NOTE",
                expected=labels,
                metadata={"tags": ["t"]},
            )
            for case_id in ("a", "b", "c")
        ],
    )


def test_the_function_sees_inputs_only_and_cannot_change_the_dataset() -> None:
    data, seen = dataset(), []

    def run(case: CaseInput) -> dict[str, Any]:
        seen.append(repr(case))
        case.metadata["tags"].append("changed")  # type: ignore[union-attr]
        return {"answer": case.query}

    results = capture(data, run, system=SYSTEM)
    assert [field.name for field in dataclasses.fields(CaseInput)] == ["id", "query", "metadata"]
    assert "SECRET" not in "".join(seen)
    assert data.cases[0].metadata == {"tags": ["t"]}
    assert [(r.case_id, r.answer) for r in results.results] == [
        (i, f"query {i}") for i in ("a", "b", "c")
    ]
    assert check_compatibility(data, results).status == "verified"


def test_reused_output_objects_stay_bound_to_their_case() -> None:
    shared: list[str] = []

    def run(case: CaseInput) -> dict[str, Any]:
        shared.clear()
        shared.append(case.id)
        return {"citations": shared}

    assert [r.citations for r in capture(dataset(), run, system=SYSTEM).results] == [
        ["a"],
        ["b"],
        ["c"],
    ]


def test_failures_are_recorded_per_case_without_secrets(tmp_path: Path) -> None:
    def run(case: CaseInput) -> Any:
        if case.id == "a":
            raise ConnectionError("Bearer sk-SECRET")
        if case.id == "b":
            return {"abstained": "sk-SECRET"}
        return {"case_id": "a", "answer": "wrong case"}

    results = capture(dataset(), run, system=SYSTEM)
    errors = [r.error.type for r in results.results if r.error]
    assert errors == ["ConnectionError", "InvalidOutput", "InvalidOutput"]
    assert [r.case_id for r in results.results] == ["a", "b", "c"]
    save_results(results, tmp_path / "run.jsonl")
    assert b"SECRET" not in (tmp_path / "run.jsonl").read_bytes()


def test_interrupts_are_not_swallowed() -> None:
    def run(case: CaseInput) -> dict[str, Any]:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        capture(dataset(), run, system=SYSTEM)


def test_saved_results_round_trip(tmp_path: Path) -> None:
    def run(case: CaseInput) -> dict[str, Any]:
        return {
            "answer": "سطر\u2028ثان",
            "citations": [],
            "retrieved": [{"id": "x#1", "rank": 1}],
            "metadata": {"nothing": None},
        }

    results = capture(
        dataset(),
        run,
        system=SYSTEM,
        settings={"top_k": 3, "filter": None},
        evidence_granularity="chunk",
        case_ids=["c", "a"],
    )
    save_results(results, tmp_path / "run.jsonl")
    loaded = load_results(tmp_path / "run.jsonl")
    assert loaded == results
    assert loaded.subset == ["a", "c"]
    assert loaded.settings == {"top_k": 3, "filter": None}
    assert loaded.dataset is not None
    assert (loaded.dataset.version, loaded.dataset.fingerprint) == ("7", dataset().fingerprint)
    report = evaluate(dataset(), loaded)
    assert "PARTIAL RUN: the producer selected 2 of 3 cases" in report.summary()
    assert "INCOMPLETE RUN" not in report.summary()


def test_granularity_is_not_assumed_from_the_dataset() -> None:
    results = capture(dataset(), lambda case: {}, system=SYSTEM)
    assert results.evidence_granularity is None
    assert not check_compatibility(dataset(), results).granularity_checked


@pytest.mark.parametrize("case_ids", [[], ["zzz"]])
def test_unknown_subsets_are_refused(case_ids: list[str]) -> None:
    with pytest.raises(ValueError, match="case_ids"):
        capture(dataset(), lambda case: {}, system=SYSTEM, case_ids=case_ids)


def test_capture_revalidates_the_dataset() -> None:
    data = dataset()
    data.cases.append(data.cases[0])
    with pytest.raises(SchemaError):
        capture(data, lambda case: {}, system=SYSTEM)
