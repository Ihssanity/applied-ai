from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import CASE, HEADER, RESULTS_HEADER, Write

from kernvix.cli import main

EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "standalone-eval"


def cli(*args: object, encoding: str = "utf-8") -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "kernvix.cli", *map(str, args)],
        capture_output=True,
        text=True,
        encoding=encoding,
        env={**os.environ, "PYTHONIOENCODING": encoding},
        check=False,
    )


@pytest.mark.parametrize(
    "args", [("--help",), ("eval", "--help"), ("eval", "check", "--help"), ("--version",)]
)
def test_help_and_version(args: tuple[str, ...]) -> None:
    done = cli(*args)
    assert done.returncode == 0
    assert "kernvix" in done.stdout


@pytest.mark.parametrize(
    "args", [(), ("eval",), ("eval", "run", "a.jsonl"), ("eval", "check"), ("run",)]
)
def test_usage_errors_exit_2(args: tuple[str, ...]) -> None:
    done = cli(*args)
    assert done.returncode == 2
    assert "usage:" in done.stderr


def test_check_example() -> None:
    cases, results = EXAMPLE / "cases.jsonl", EXAMPLE / "sample-run.jsonl"
    done = cli("eval", "check", cases, results, "--corpus", EXAMPLE / "corpus.json")
    assert (done.returncode, done.stderr) == (0, "")
    assert "4 cases" in done.stdout
    assert "compatibility: verified" in done.stdout


def test_invalid_file_exits_2_without_a_traceback(write: Write) -> None:
    done = cli("eval", "check", write(HEADER, "{oops"))
    assert done.returncode == 2
    assert ":2: malformed JSON" in done.stderr
    assert "Traceback" not in done.stderr


def test_unverified_and_missing_results_warn_but_pass(write: Write) -> None:
    cases = write(HEADER, CASE, {**CASE, "id": "c2"}, name="cases.jsonl")
    done = cli("eval", "check", cases, write(RESULTS_HEADER, {"case_id": "c1"}))
    assert done.returncode == 0
    assert "compatibility: unverified" in done.stdout
    assert "warning: results carry no dataset fingerprint" in done.stderr
    assert "warning: 1 case(s) have no result: c2" in done.stderr


def test_unknown_result_id_is_incompatible(write: Write) -> None:
    cases = write(HEADER, CASE, name="cases.jsonl")
    done = cli("eval", "check", cases, write(RESULTS_HEADER, {"case_id": "nope"}))
    assert done.returncode == 2
    assert "compatibility: incompatible" in done.stdout
    assert "error: unknown case IDs: nope" in done.stderr


def test_non_ascii_ids_survive_a_legacy_console(write: Write) -> None:
    cases = write(HEADER, {**CASE, "id": "سؤال-١"}, name="cases.jsonl")
    done = cli("eval", "check", cases, write(RESULTS_HEADER), encoding="cp1252")
    assert done.returncode == 0, done.stderr
    assert "\\u0633" in done.stderr


@pytest.mark.parametrize("kind", ["dataset", "results", "corpus", None])
def test_schema_is_json(kind: str | None, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["eval", "schema", *([kind] if kind else [])]) == 0
    assert json.loads(capsys.readouterr().out)


def test_check_runs_in_process_without_network(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["eval", "check", str(EXAMPLE / "cases.jsonl")]) == 0
    assert "fingerprint: sha256:" in capsys.readouterr().out
