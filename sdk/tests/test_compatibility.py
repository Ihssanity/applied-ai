from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from kernvix.evaluation import (
    Case,
    Dataset,
    DatasetRef,
    Expected,
    Result,
    ResultSet,
    SystemInfo,
    check_compatibility,
    load_corpus,
    load_dataset,
    load_results,
)

EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "standalone-eval"
FIRST = Case(id="a", query="one?", scenario="s")
SECOND = Case(id="b", query="two?", scenario="s")


def dataset(*cases: Case) -> Dataset:
    return Dataset(dataset_id="d", dataset_version="1", cases=list(cases or (FIRST, SECOND)))


def results(*case_ids: str, **declared: Any) -> ResultSet:
    return ResultSet(
        system=SystemInfo(name="s", version="1"),
        dataset=DatasetRef(**declared) if declared else None,
        results=[Result(case_id=case_id) for case_id in case_ids],
    )


def test_fingerprint_has_a_documented_stable_value() -> None:
    # SHA-256 of [["a","one?",{}],["b","two?",{}]]. Changing this invalidates saved results.
    assert dataset().fingerprint == (
        "sha256:6e0f7f710ab2cfdb4a278fa373dae773c36ed102151a8193dc17e50d5a2c632d"
    )


def test_fingerprint_ignores_order_and_labels_but_not_queries() -> None:
    base = dataset().fingerprint
    assert dataset(SECOND, FIRST).fingerprint == base
    relabelled = FIRST.model_copy(update={"expected": Expected(behavior="abstain"), "notes": "n"})
    assert dataset(relabelled, SECOND).fingerprint == base
    assert dataset(FIRST.model_copy(update={"query": "other?"}), SECOND).fingerprint != base
    assert dataset(FIRST).fingerprint != base


def test_statuses() -> None:
    data = dataset()
    good = data.fingerprint
    verified = results("a", "b", id="d", fingerprint=good)
    assert check_compatibility(data, verified).status == "verified"
    for unproven in (results("a"), results("a", id="d"), results("a", id="d", version="1")):
        assert check_compatibility(data, unproven).status == "unverified"
    for wrong in (
        results("a", id="other", fingerprint=good),
        results("a", id="d", version="2", fingerprint=good),
        results("a", id="d", fingerprint="sha256:" + "0" * 64),
        results("a", "zzz", id="d", fingerprint=good),
    ):
        assert check_compatibility(data, wrong).status == "incompatible"


def test_missing_and_unknown_ids() -> None:
    report = check_compatibility(dataset(), results("b", "zzz"))
    assert report.missing_case_ids == ("a",)
    assert report.unknown_case_ids == ("zzz",)


@pytest.mark.parametrize("value", ["abc", "sha256:ABC", "md5:" + "0" * 32])
def test_malformed_fingerprint_is_rejected(value: str) -> None:
    with pytest.raises(ValueError, match="pattern"):
        DatasetRef(id="d", fingerprint=value)


def test_example_files_are_verified_and_complete() -> None:
    data = load_dataset(EXAMPLE / "cases.jsonl")
    report = check_compatibility(data, load_results(EXAMPLE / "sample-run.jsonl"))
    assert (report.status, report.missing_case_ids) == ("verified", ())
    assert load_corpus(EXAMPLE / "corpus.json").ids
