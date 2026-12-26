"""Public boundaries: mutation after validation, Python construction, I/O failures."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from conftest import RESULTS_HEADER, Write

from kernvix.evaluation import (
    Case,
    Corpus,
    Dataset,
    Expected,
    Result,
    ResultSet,
    SchemaError,
    SystemInfo,
    check_compatibility,
    load_results,
)
from kernvix.providers import ModelRequest

EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "standalone-eval"
SYSTEM = SystemInfo(name="s", version="1")


def pair() -> tuple[Dataset, ResultSet]:
    case = Case(id="a", query="q", scenario="s", metadata={"tags": ["x"]})
    data = Dataset(dataset_id="d", dataset_version="1", cases=[case])
    result = Result(case_id="a", retrieved=[{"id": "e", "rank": 1}], citations=[])  # type: ignore[list-item]
    return data, ResultSet(system=SYSTEM, results=[result])


def duplicate_result(data: Dataset, results: ResultSet) -> None:
    results.results.append(results.results[0])


def duplicate_rank(data: Dataset, results: ResultSet) -> None:
    retrieved = results.results[0].retrieved
    assert retrieved is not None
    retrieved.append(retrieved[0])


def duplicate_case(data: Dataset, results: ResultSet) -> None:
    data.cases.append(data.cases[0])


def bad_case_metadata(data: Dataset, results: ResultSet) -> None:
    data.cases[0].metadata["tags"].append(float("nan"))  # type: ignore[union-attr]


def bad_result_metadata(data: Dataset, results: ResultSet) -> None:
    results.results[0].metadata["x"] = "\ud800"


def wrong_type(data: Dataset, results: ResultSet) -> None:
    results.results[0].citations.append(7)  # type: ignore[union-attr,arg-type]


@pytest.mark.parametrize(
    "mutate",
    [
        duplicate_result,
        duplicate_rank,
        duplicate_case,
        bad_case_metadata,
        bad_result_metadata,
        wrong_type,
    ],
)
def test_invalid_mutations_are_rejected_at_check_time(
    mutate: Callable[[Dataset, ResultSet], None],
) -> None:
    data, results = pair()
    mutate(data, results)
    with pytest.raises(SchemaError):
        check_compatibility(data, results)


@pytest.mark.parametrize("version", [True, 1.0, "1", 2])
@pytest.mark.parametrize(
    "build",
    [
        lambda v: Dataset(
            dataset_id="d", dataset_version="1", schema_version=v, cases=pair()[0].cases
        ),
        lambda v: ResultSet(system=SYSTEM, schema_version=v, results=[]),
        lambda v: Corpus(schema_version=v, ids=[]),
    ],
    ids=["dataset", "results", "corpus"],
)
def test_schema_version_must_be_an_integer(build: Callable[[Any], object], version: Any) -> None:
    with pytest.raises(ValueError, match="schema_version"):
        build(version)


def test_exported_schema_keeps_the_version_literal() -> None:
    for model in (Dataset, ResultSet, Corpus):
        assert model.model_json_schema()["properties"]["schema_version"]["const"] == 1


@pytest.mark.parametrize(
    "build",
    [
        lambda: Case(id="a", query="q", scenario="s", metadata={"\ud800": 1}),
        lambda: Case(id="a", query="q", scenario="s", metadata={"k": [{"n": "\udfff"}]}),
        lambda: Case(id="a", query="q", scenario="s", notes="\ud800"),
        lambda: Result(case_id="a", answer="\ud800"),
        lambda: Result(case_id="a", metadata={"k": {"\ud800": None}}),
        lambda: ResultSet(system=SYSTEM, settings={"k": "\ud800"}, results=[]),
        lambda: Expected(answer_checks={"must_include": ["\ud800"]}),  # type: ignore[arg-type]
    ],
    ids=["key", "nested", "notes", "answer", "result-key", "settings", "check"],
)
def test_text_that_cannot_be_utf8_is_rejected(build: Callable[[], object]) -> None:
    with pytest.raises(ValueError):
        build()


def test_arabic_emoji_and_joiners_are_preserved() -> None:
    value = "مرحبا 👩‍👩‍👧 می\u200cشود"
    case = Case(id="a", query=value, scenario="s", metadata={value: [value]})
    assert Dataset(dataset_id="d", dataset_version="1", cases=[case]).fingerprint


@pytest.mark.parametrize("tokens", [True, 1.5, float("nan"), "5", 0, -1])
def test_max_tokens_is_a_positive_integer(tokens: Any) -> None:
    with pytest.raises(ValueError, match="max_tokens"):
        ModelRequest(prompt="x", max_tokens=tokens)


def test_granularity_is_compared_only_when_both_declare_it(write: Write) -> None:
    data, results = pair()
    chunked = results.model_copy(update={"evidence_granularity": "chunk"})
    documents = data.model_copy(update={"evidence_granularity": "document"})
    assert check_compatibility(documents, chunked).status == "incompatible"
    for dataset, saved, checked in [
        (documents, results, False),
        (data, chunked, False),
        (documents, chunked.model_copy(update={"evidence_granularity": "document"}), True),
    ]:
        report = check_compatibility(dataset, saved)
        assert (report.status, report.granularity_checked) == ("unverified", checked)
    header = {**RESULTS_HEADER, "evidence_granularity": "chunk"}
    assert load_results(write(header)).evidence_granularity == "chunk"


def test_stat_failures_become_schema_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    def too_long(self: Path) -> bool:
        raise OSError(36, "File name too long")

    monkeypatch.setattr(Path, "is_dir", too_long)
    with pytest.raises(SchemaError, match="cannot read file: File name too long"):
        load_results("x" * 300)


@pytest.mark.parametrize(
    "args", [("eval", "schema"), ("eval", "check", EXAMPLE / "cases.jsonl"), ("--help",)]
)
def test_closed_stdout_is_quiet(args: tuple[object, ...]) -> None:
    command = [sys.executable, "-m", "kernvix.cli", *map(str, args)]
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
        assert process.stdout is not None
        assert process.stderr is not None
        process.stdout.close()
        errors = process.stderr.read().decode()
    assert errors == ""
    assert process.returncode in (0, 1)


def test_other_output_errors_are_not_swallowed(monkeypatch: pytest.MonkeyPatch) -> None:
    from kernvix import cli

    def full_disk(argv: object) -> int:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(cli, "_run", full_disk)
    with pytest.raises(OSError, match="No space"):
        cli.main(["eval", "schema"])
