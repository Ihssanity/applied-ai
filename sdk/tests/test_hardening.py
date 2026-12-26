"""Regression tests from the adversarial review of M0."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from conftest import CASE, HEADER, RESULTS_HEADER, Write

from kernvix import errors
from kernvix.evaluation import (
    Case,
    Dataset,
    Expected,
    Result,
    SchemaError,
    check_compatibility,
    load_dataset,
    load_results,
)

README = Path(__file__).resolve().parents[1] / "README.md"


@pytest.mark.parametrize(
    "value",
    ["a\x1b[2J", "a\u2028forged", "a\u202eb", "a\u2066b", "a\tb", "\u200b"],
    ids=["escape", "line-separator", "override", "isolate", "tab", "invisible"],
)
def test_ids_reject_terminal_and_invisible_characters(write: Write, value: str) -> None:
    with pytest.raises(SchemaError):
        load_dataset(write(HEADER, {**CASE, "id": value}))


def test_ids_keep_joiners_that_some_scripts_need(write: Write) -> None:
    value = "می\u200cشود"
    assert load_dataset(write(HEADER, {**CASE, "id": value})).cases[0].id == value


@pytest.mark.parametrize("query", ["\u200b", "\x1c", "\u200e \u200f"])
def test_text_needs_a_visible_character(write: Write, query: str) -> None:
    with pytest.raises(SchemaError, match="visible"):
        load_dataset(write(HEADER, {**CASE, "query": query}))


def test_error_messages_escape_untrusted_field_names(write: Write) -> None:
    with pytest.raises(SchemaError) as caught:
        load_dataset(write(HEADER, {**CASE, "\x1b[2J\nerror: forged": 1}))
    assert str(caught.value).isprintable()
    assert "\\x1b" in str(caught.value)


@pytest.mark.parametrize(
    "build",
    [
        lambda: Result(case_id="c", abstained="no"),  # type: ignore[arg-type]
        lambda: Expected(escalate="off"),  # type: ignore[arg-type]
        lambda: Result(case_id="c", latency_ms="5"),  # type: ignore[arg-type]
        lambda: Result(case_id="c", retrieved=[{"id": "a", "rank": "2"}]),  # type: ignore[list-item]
    ],
    ids=["bool", "label", "number", "nested"],
)
def test_python_construction_is_as_strict_as_loading(build: Any) -> None:
    with pytest.raises(ValueError):
        build()


def test_expected_answer_cannot_contain_a_banned_string() -> None:
    with pytest.raises(ValueError, match="occurs in"):
        Expected(answer="14 days.", answer_checks={"must_not_include": ["14 Days"]})  # type: ignore[arg-type]


@pytest.mark.parametrize("path", ["", "a\x00b", "."])
def test_bad_paths_raise_schema_errors(path: str) -> None:
    with pytest.raises(SchemaError, match="not a file") as caught:
        load_results(path)
    assert str(caught.value).isprintable()
    assert not str(caught.value).startswith("cannot")


def test_header_and_encoding_errors_say_what_to_do(write: Write) -> None:
    with pytest.raises(SchemaError, match="first line must be a header"):
        load_dataset(write(CASE))
    with pytest.raises(SchemaError, match="save the file as UTF-8"):
        load_dataset(write(b"\xff\xfe{\x00"))


def test_errors_module_declares_its_public_names() -> None:
    assert errors.__all__ == [
        "ConfigError",
        "DeploymentError",
        "HandlerTimeout",
        "IncompatibleError",
        "KernvixError",
        "ProviderError",
        "ProviderTimeout",
        "SchemaError",
    ]


def dataset(*cases: Case) -> Dataset:
    return Dataset(dataset_id="d", dataset_version="1", cases=list(cases))


def test_fingerprint_covers_every_input_the_system_receives() -> None:
    base = Case(id="a", query="q", scenario="s", metadata={"locale": "en", "tier": 1})
    reordered = base.model_copy(update={"metadata": {"tier": 1, "locale": "en"}})
    changed = base.model_copy(update={"metadata": {"locale": "ar", "tier": 1}})
    assert dataset(reordered).fingerprint == dataset(base).fingerprint
    assert dataset(changed).fingerprint != dataset(base).fingerprint


def test_fingerprint_ignores_evaluation_only_fields() -> None:
    base = Case(id="a", query="q", scenario="s")
    relabelled = Case(
        id="a",
        query="q",
        scenario="other",
        split="heldout",
        notes="n",
        expected=Expected(behavior="abstain"),
    )
    assert dataset(relabelled).fingerprint == dataset(base).fingerprint
    chunked = dataset(base).model_copy(update={"evidence_granularity": "chunk"})
    assert chunked.fingerprint == dataset(base).fingerprint


def test_evidence_granularity_is_declared_per_dataset(write: Write) -> None:
    assert load_dataset(write(HEADER, CASE)).evidence_granularity is None
    header = {**HEADER, "evidence_granularity": "chunk"}
    assert load_dataset(write(header, CASE)).evidence_granularity == "chunk"
    with pytest.raises(SchemaError, match="evidence_granularity"):
        load_dataset(write({**HEADER, "evidence_granularity": "page"}, CASE))


def test_readme_file_examples_load(tmp_path: Path) -> None:
    blocks = README.read_text(encoding="utf-8").split("```jsonl\n")[1:]
    dataset_file, results_file = (tmp_path / name for name in ("cases.jsonl", "run.jsonl"))
    for path, block in zip((dataset_file, results_file), blocks, strict=True):
        path.write_text(block.split("```")[0], encoding="utf-8")
    report = check_compatibility(load_dataset(dataset_file), load_results(results_file))
    assert (report.status, report.missing_case_ids) == ("verified", ())


def test_readme_python_examples_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    text = README.read_text(encoding="utf-8")
    names = ("cases.jsonl", "run.jsonl")
    for name, block in zip(names, text.split("```jsonl\n")[1:], strict=True):
        (tmp_path / name).write_text(block.split("```")[0], encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    for block in text.split("```python\n")[1:]:
        exec(compile(block.split("```")[0], "README.md", "exec"), {"__name__": "readme"})
    assert (tmp_path / "candidate.jsonl").is_file()


def test_results_header_only_needs_a_system(write: Write) -> None:
    assert load_results(write(RESULTS_HEADER)).dataset is None
