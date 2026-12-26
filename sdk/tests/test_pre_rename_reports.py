"""Version 4 reports written before the rename keep loading, exactly as they were.

The files in ``data/pre_rename`` were written by the SDK at commit fb1f47a, when it was still
``applied_ai``: two seeded examples, and one whose case and system names look like its command.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from kernvix.cli import main
from kernvix.errors import SchemaError
from kernvix.evaluation import (
    Report,
    compare,
    evaluate,
    load_corpus,
    load_dataset,
    load_report,
    load_results,
)

OLD = Path(__file__).parent / "data" / "pre_rename"
EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "standalone-eval"
SEEDED = EXAMPLE / "seeded"
NAMES = ["baseline", "broken-c-generation", "command-like-text"]


def original(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((OLD / f"{name}.json").read_bytes())
    return data


def current(name: str) -> Report:
    return evaluate(
        load_dataset(EXAMPLE / "cases.jsonl"),
        load_results(SEEDED / f"{name}.jsonl"),
        corpus=load_corpus(EXAMPLE / "corpus.json"),
        k=2,
    )


def commands(data: dict[str, Any]) -> set[str]:
    return {item["reproduce"][1].split(" CASES ")[0] for item in data["diagnostics"]}


def rehash(data: dict[str, Any]) -> None:
    """A forger who recomputes the checksum, the way the SDK does."""
    content = {key: value for key, value in data.items() if key != "content_sha256"}
    encoded = json.dumps(
        content, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )
    data["content_sha256"] = "sha256:" + hashlib.sha256(encoded.encode()).hexdigest()


@pytest.mark.parametrize("name", NAMES)
def test_an_old_report_loads_unchanged(name: str, tmp_path: Path) -> None:
    data = original(name)
    report = load_report(OLD / f"{name}.json")
    assert report.to_dict() == data
    assert report.content_sha256() == data["content_sha256"]
    report.save(tmp_path)
    assert load_report(tmp_path / "report.json").to_dict() == data


def test_old_diagnostics_keep_their_command_and_new_ones_use_kernvix() -> None:
    assert commands(original("broken-c-generation")) == {"applied-ai eval run"}
    assert not original("baseline")["diagnostics"]
    assert commands(current("broken-c-generation").to_dict()) == {"kernvix eval run"}


def test_text_that_looks_like_the_old_command_is_not_rewritten() -> None:
    report = load_report(OLD / "command-like-text.json")
    assert report.cases[0].case_id == report.results["system"]["name"] == "applied-ai eval run"
    assert "kernvix" not in report.to_json()


def test_a_current_report_still_loads(tmp_path: Path) -> None:
    report = current("broken-c-generation")
    report.save(tmp_path)
    assert load_report(tmp_path / "report.json").to_json() == report.to_json()


@pytest.mark.parametrize("old", ["baseline", "candidate"])
def test_old_and_new_reports_compare_and_show_the_regression(old: str) -> None:
    baseline = current("baseline")
    candidate = current("broken-c-generation")
    if old == "baseline":
        baseline = load_report(OLD / "baseline.json")
    else:
        candidate = load_report(OLD / "broken-c-generation.json")
    comparison = compare(baseline, candidate)
    assert any(change.transition == "regressed" for change in comparison.changes)
    assert comparison.baseline["report_sha256"] == baseline.content_sha256()
    assert comparison.candidate["report_sha256"] == candidate.content_sha256()


@pytest.mark.parametrize(
    ("baseline", "results", "code"),
    [
        ("baseline", "broken-c-generation", 1),  # the gates still fail on a regression
        ("baseline", "repaired", 0),
        ("broken-c-generation", "repaired", 0),
    ],
)
def test_an_old_report_works_as_a_baseline(
    baseline: str, results: str, code: int, tmp_path: Path
) -> None:
    arguments = ["eval", "run", str(EXAMPLE / "cases.jsonl"), str(SEEDED / f"{results}.jsonl")]
    arguments += ["--corpus", str(EXAMPLE / "corpus.json"), "--k", "2"]
    arguments += ["--baseline", str(OLD / f"{baseline}.json")]
    arguments += ["--gates", str(SEEDED / "gates.toml"), "--out", str(tmp_path)]
    assert main(arguments) == code
    written = json.loads((tmp_path / "comparison.json").read_bytes())
    assert written["baseline"]["report_sha256"] == original(baseline)["content_sha256"]


def case_of(data: dict[str, Any]) -> dict[str, Any]:
    found: dict[str, Any] = next(c for c in data["cases"] if c["case_id"] == "loan-period")
    return found


def set_command(data: dict[str, Any], *values: str) -> None:
    for item, value in zip(data["diagnostics"] * len(values), values, strict=False):
        item["reproduce"][1] = item["reproduce"][1].replace("applied-ai eval run", value)


def two_commands(data: dict[str, Any]) -> None:
    data["diagnostics"].append(json.loads(json.dumps(data["diagnostics"][0])))
    data["diagnostics"][1]["reproduce"][1] = data["diagnostics"][1]["reproduce"][1].replace(
        "applied-ai", "kernvix"
    )


EDITS: dict[str, Callable[[dict[str, Any]], object]] = {
    # An answer that a check depends on: the recorded outcome no longer follows from it.
    "answer": lambda d: case_of(d)["observed"].update(answer="21 days."),
    "metric": lambda d: d["metrics"]["answer_checks"].update(pass_rate=1.0),
    "diagnostic": lambda d: d["diagnostics"][0].update(explanation="Nothing is wrong."),
    "no diagnostic": lambda d: d["diagnostics"].clear(),
    "label": lambda d: case_of(d)["expected"].update(evidence=["another-document"]),
    "invented command": lambda d: set_command(d, "rm -rf / ; eval run"),
    "old console name": lambda d: set_command(d, "applied_ai eval run"),
    "mixed commands": two_commands,
}


@pytest.mark.parametrize("recompute", [False, True], ids=["stale-checksum", "new-checksum"])
@pytest.mark.parametrize("edit", EDITS)
def test_an_edited_old_report_is_refused(edit: str, recompute: bool, tmp_path: Path) -> None:
    data = original("broken-c-generation")
    EDITS[edit](data)
    assert data != original("broken-c-generation")
    if recompute:
        rehash(data)
    path = tmp_path / "report.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(SchemaError, match="inconsistent"):
        load_report(path)


@pytest.mark.parametrize("name", NAMES)
def test_a_wrong_checksum_alone_is_refused(name: str, tmp_path: Path) -> None:
    data = original(name)
    data["content_sha256"] = "sha256:" + "0" * 64
    path = tmp_path / "report.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(SchemaError, match="inconsistent"):
        load_report(path)
