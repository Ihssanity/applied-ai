from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from conftest import CASE, HEADER, RESULTS_HEADER, Write

from kernvix.evaluation import (
    Case,
    Dataset,
    Expected,
    Result,
    SchemaError,
    load_corpus,
    load_dataset,
    load_results,
)


def case(**changes: Any) -> dict[str, Any]:
    return {**CASE, **changes}


def expect(**expected: Any) -> dict[str, Any]:
    return case(expected=expected)


def test_loads_a_dataset_with_bom_crlf_blank_lines_and_arabic(write: Write) -> None:
    query = "متى تفتح المكتبة؟"
    path = write(
        b"\xef\xbb\xbf" + json.dumps(HEADER).encode() + b"\r",
        "",
        json.dumps(case(query=query), ensure_ascii=False) + "\r",
    )
    assert load_dataset(path).cases[0].query == query


def test_unicode_line_separator_inside_a_string_is_not_a_new_record(write: Write) -> None:
    query = "one\u2028two\u0085three"
    path = write(HEADER, json.dumps(case(query=query), ensure_ascii=False))
    assert load_dataset(path).cases[0].query == query


def test_missing_and_empty_labels_stay_distinct(write: Write) -> None:
    path = write(HEADER, expect(evidence=[], citations=[]), case(id="c2"))
    empty, missing = (item.expected for item in load_dataset(path).cases)
    assert (empty.evidence, empty.citations) == ([], [])
    assert (missing.evidence, missing.citations) == (None, None)


def test_escalation_is_independent_of_abstention(write: Write) -> None:
    records = [
        case(id=f"{behavior}-{escalate}", expected={"behavior": behavior, "escalate": escalate})
        for behavior in ("answer", "abstain")
        for escalate in (True, False)
    ]
    assert len(load_dataset(write(HEADER, *records)).cases) == 4


@pytest.mark.parametrize(
    ("record", "field", "reason"),
    [
        (case(expected_evidnce=[]), "expected_evidnce", "Extra inputs"),
        (expect(behaviour="answer"), "expected.behaviour", "Extra inputs"),
        (expect(behavior="guess"), "expected.behavior", "'answer' or 'abstain'"),
        (expect(escalate="yes"), "expected.escalate", "boolean"),
        (case(id=7), "id", "string"),
        (case(id=" c1 "), "id", "pattern"),
        (case(query="   "), "query", "pattern"),
        ({"id": "c1", "query": "q"}, "scenario", "required"),
        (case(split="test"), "split", "'dev' or 'heldout'"),
        (expect(evidence=["a", "a"]), "expected", "evidence IDs must not repeat"),
        (expect(behavior="abstain", answer="x"), "expected", "contradicts"),
        (expect(evidence=[], citations=["a"]), "expected", "contradict"),
        (expect(citations_exhaustive=True), "expected", "needs a citations label"),
        (expect(citations=[], citations_exhaustive=False), "expected", "always exhaustive"),
        (expect(answer_checks={}), "expected.answer_checks", "at least one"),
        (expect(answer_checks={"must_include": [""]}), "expected.answer_checks", "pattern"),
        (
            expect(answer_checks={"must_include": ["Ten days"], "must_not_include": ["ten"]}),
            "expected.answer_checks",
            "occurs in",
        ),
    ],
)
def test_rejects_invalid_cases(
    write: Write, record: dict[str, Any], field: str, reason: str
) -> None:
    path = write(HEADER, record)
    with pytest.raises(SchemaError) as caught:
        load_dataset(path)
    assert caught.value.line == 2
    assert caught.value.field is not None
    assert caught.value.field.startswith(field)
    assert reason in caught.value.reason
    assert str(path) in str(caught.value)


@pytest.mark.parametrize(
    ("line", "reason"),
    [
        ("{not json", "malformed JSON at column"),
        ("[1, 2]", "expected a JSON object"),
        ('{"id":"c1","id":"c2","query":"q","scenario":"s"}', "repeats a key"),
        ('{"id":"c1","query":"q","scenario":"s","metadata":{"x":NaN}}', "not allowed"),
        ('{"id":"c1","query":"q","scenario":"s","metadata":{"x":1e999}}', "not allowed"),
        ('{"id":"c1","query":"q","scenario":"s","metadata":{"x":' + "1" * 5000 + "}}", "too large"),
        # 3.14 bounds recursion by stack size: CI's 16 MiB stack parses 100,000 levels.
        ("[" * 1_000_000, "too large or too deeply nested"),
        ('{"id":"c1","query":"\\ud800","scenario":"s"}', "hex escape at column"),
        (b'{"id":"\xff"}', "not valid UTF-8"),
    ],
    ids=["syntax", "array", "dup-key", "nan", "overflow", "digits", "nesting", "surrogate", "utf8"],
)
def test_rejects_bad_lines(write: Write, line: str | bytes, reason: str) -> None:
    with pytest.raises(SchemaError) as caught:
        load_dataset(write(HEADER, line))
    assert caught.value.line == 2
    assert reason in caught.value.reason


def test_errors_do_not_echo_values(write: Write) -> None:
    secret = "sk-very-secret-value"
    for record in (case(split=secret), case(id=f" {secret} "), f'{{"id": "{secret}" oops'):
        with pytest.raises(SchemaError) as caught:
            load_dataset(write(HEADER, record))
        assert secret not in str(caught.value)
        assert caught.value.__suppress_context__


@pytest.mark.parametrize(
    ("header", "field"),
    [
        ({**HEADER, "schema_version": 2}, "schema_version"),
        ({**HEADER, "schema_version": "1"}, "schema_version"),
        ({**HEADER, "schema_version": True}, "schema_version"),
        ({**HEADER, "kind": "results"}, "kind"),
        (CASE, "kind"),
        ({**HEADER, "extra": 1}, "extra"),
    ],
)
def test_rejects_bad_headers(write: Write, header: dict[str, Any], field: str) -> None:
    with pytest.raises(SchemaError) as caught:
        load_dataset(write(header, CASE))
    assert (caught.value.line, caught.value.field) == (1, field)


@pytest.mark.parametrize("records", [(), ("",), (HEADER,)])
def test_rejects_empty_datasets(write: Write, records: tuple[object, ...]) -> None:
    with pytest.raises(SchemaError, match=r"empty|no cases"):
        load_dataset(write(*records))


def test_rejects_duplicate_ids_naming_both_lines(write: Write) -> None:
    with pytest.raises(SchemaError, match=r":3: id: duplicate ID, first used on line 2"):
        load_dataset(write(HEADER, CASE, CASE))


def test_unreadable_path(tmp_path: Path) -> None:
    for path in (tmp_path / "absent.jsonl", tmp_path):
        with pytest.raises(SchemaError, match="cannot read file"):
            load_dataset(path)


def test_header_only_results_are_valid(write: Write) -> None:
    loaded = load_results(write(RESULTS_HEADER))
    assert (loaded.results, loaded.dataset) == ([], None)


@pytest.mark.parametrize(
    ("changes", "field", "reason"),
    [
        ({"retrieved": [{"id": "a", "rank": 0}]}, "retrieved.0.rank", "greater than or equal"),
        ({"retrieved": [{"id": "a", "rank": 1.5}]}, "retrieved.0.rank", "integer"),
        ({"retrieved": [{"id": "a", "rank": "1"}]}, "retrieved.0.rank", "integer"),
        (
            {"retrieved": [{"id": "a", "rank": 1}, {"id": "b", "rank": 1}]},
            None,
            "ranks must not repeat",
        ),
        ({"citations": ["a", "a"]}, None, "citation IDs must not repeat"),
        ({"latency_ms": -1}, "latency_ms", "greater than or equal"),
        ({"usage": {"input_tokens": -1}}, "usage.input_tokens", "greater than or equal"),
        ({"usage": {"cost_usd": -0.1}}, "usage.cost_usd", "greater than or equal"),
        ({"abstained": 0}, "abstained", "boolean"),
        ({"error": {"type": "Timeout"}, "answer": "x"}, None, "cannot also report"),
    ],
)
def test_rejects_invalid_results(
    write: Write, changes: dict[str, Any], field: str | None, reason: str
) -> None:
    with pytest.raises(SchemaError) as caught:
        load_results(write(RESULTS_HEADER, {"case_id": "c1", **changes}))
    assert (caught.value.line, caught.value.field) == (2, field)
    assert reason in caught.value.reason


def test_one_document_may_appear_at_two_ranks(write: Write) -> None:
    retrieved = [{"id": "a", "rank": 1}, {"id": "a", "rank": 2}]
    path = write(RESULTS_HEADER, {"case_id": "c1", "retrieved": retrieved})
    assert len(load_results(path).results[0].retrieved or []) == 2


def test_rejects_duplicate_results(write: Write) -> None:
    with pytest.raises(SchemaError, match="case_id: duplicate ID"):
        load_results(write(RESULTS_HEADER, {"case_id": "c1"}, {"case_id": "c1"}))


def test_corpus(write: Write) -> None:
    good = {"kind": "corpus", "schema_version": 1, "ids": ["a", "b"]}
    assert load_corpus(write(json.dumps(good, indent=2))).ids == ["a", "b"]
    with pytest.raises(SchemaError, match="IDs must not repeat"):
        load_corpus(write({**good, "ids": ["a", "a"]}))
    with pytest.raises(SchemaError, match="schema_version"):
        load_corpus(write({**good, "schema_version": 9}))
    with pytest.raises(SchemaError, match="empty"):
        load_corpus(write(""))
    with pytest.raises(SchemaError, match=r":2: malformed JSON"):
        load_corpus(write("{", "oops"))


def test_models_built_in_python_are_validated_too() -> None:
    one = Case(id="c1", query="q", scenario="s", expected=Expected(evidence=[]))
    with pytest.raises(ValueError, match="case IDs must not repeat"):
        Dataset(dataset_id="d", dataset_version="1", cases=[one, one])
    with pytest.raises(ValueError, match="greater than or equal"):
        Result(case_id="c1", latency_ms=-1)
