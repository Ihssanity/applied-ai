"""Version 4 reports written before the rename keep loading, exactly as they were.

The files in ``data/pre_rename`` were written by the SDK at commit fb1f47a, when it was still
``applied_ai``: two seeded examples, and one whose case and system names look like its command.
They record evaluator version 0.0.0. They still compare and gate among themselves, and never with
a report another version scored: the results are scored again instead.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from kernvix import __version__
from kernvix.cli import main
from kernvix.errors import IncompatibleError, SchemaError
from kernvix.evaluation import (
    Report,
    check_gates,
    compare,
    evaluate,
    load_corpus,
    load_dataset,
    load_gates,
    load_report,
    load_results,
)

OLD = Path(__file__).parent / "data" / "pre_rename"
EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "standalone-eval"
SEEDED = EXAMPLE / "seeded"
OLD_VERSION = "0.0.0"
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


@pytest.mark.parametrize("name", ["baseline", "broken-c-generation"])
def test_scoring_again_changes_only_the_version_and_the_checksum(name: str) -> None:
    old, new = original(name), current(name).to_dict()
    for item in old["diagnostics"]:  # the command was renamed with the package
        item["reproduce"][1] = item["reproduce"][1].replace("applied-ai ", "kernvix ")
    assert (old.pop("evaluator_version"), new.pop("evaluator_version")) == (
        OLD_VERSION,
        __version__,
    )
    assert old.pop("content_sha256") != new.pop("content_sha256")
    assert new == old


def assert_regression(baseline: Report, candidate: Report) -> None:
    comparison = compare(baseline, candidate)
    assert any(change.transition == "regressed" for change in comparison.changes)
    assert comparison.baseline["report_sha256"] == baseline.content_sha256()
    assert comparison.candidate["report_sha256"] == candidate.content_sha256()
    gates = load_gates(SEEDED / "gates.toml")
    assert not check_gates(candidate, gates, baseline=baseline).passed


def test_old_reports_still_compare_and_gate_with_each_other() -> None:
    assert_regression(
        load_report(OLD / "baseline.json"), load_report(OLD / "broken-c-generation.json")
    )


def test_new_reports_compare_and_gate() -> None:
    assert __version__ != OLD_VERSION
    assert_regression(current("baseline"), current("broken-c-generation"))


@pytest.mark.parametrize("old", ["baseline", "candidate"])
def test_old_and_new_reports_are_not_compared(old: str) -> None:
    baseline = current("baseline")
    candidate = current("broken-c-generation")
    if old == "baseline":
        baseline = load_report(OLD / "baseline.json")
    else:
        candidate = load_report(OLD / "broken-c-generation.json")
    with pytest.raises(IncompatibleError, match="different evaluator version"):
        compare(baseline, candidate)


def gated_run(baseline: Path, results: str, out: Path) -> int:
    arguments = ["eval", "run", str(EXAMPLE / "cases.jsonl"), str(SEEDED / f"{results}.jsonl")]
    arguments += ["--corpus", str(EXAMPLE / "corpus.json"), "--k", "2"]
    arguments += ["--baseline", str(baseline)]
    arguments += ["--gates", str(SEEDED / "gates.toml"), "--out", str(out)]
    return main(arguments)


BASELINES = [
    ("baseline", "broken-c-generation", 1),  # the gates fail on a regression
    ("baseline", "repaired", 0),
    ("broken-c-generation", "repaired", 0),
]


@pytest.mark.parametrize(("baseline", "results", "code"), BASELINES)
def test_an_old_report_is_a_baseline_for_its_own_version(
    baseline: str, results: str, code: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Only a test can score as the old version: there is no public setting for it.
    monkeypatch.setattr("kernvix.evaluation.runner.__version__", OLD_VERSION)
    assert gated_run(OLD / f"{baseline}.json", results, tmp_path) == code
    written = json.loads((tmp_path / "comparison.json").read_bytes())
    assert written["baseline"]["report_sha256"] == original(baseline)["content_sha256"]


@pytest.mark.parametrize(("baseline", "results", "code"), BASELINES)
def test_a_baseline_scored_again_gates_the_new_version(
    baseline: str, results: str, code: int, tmp_path: Path
) -> None:
    current(baseline).save(tmp_path / "baseline")
    assert gated_run(tmp_path / "baseline" / "report.json", results, tmp_path / "out") == code


def test_an_old_baseline_is_refused_with_the_reason(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert gated_run(OLD / "baseline.json", "repaired", tmp_path) == 2
    assert "different evaluator version" in capsys.readouterr().err
    assert not (tmp_path / "comparison.json").exists()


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
