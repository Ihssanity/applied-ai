"""The benchmark harness builds the same valid workload and reports what it measured.

Nothing here asserts a time.
"""

from __future__ import annotations

import csv
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

import pytest

from kernvix.evaluation import (
    check_compatibility,
    compare,
    evaluate,
    load_corpus,
    load_dataset,
    load_results,
    schema,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "benchmarks"))

import bench
import workload

FILES = ("cases.jsonl", "corpus.json", "baseline.jsonl", "candidate.jsonl")
# Twenty cases, default factors: the same on every supported Python and system.
DIGEST = "c4e62e5084eb9b0702d54877107d673b058e0c49566bbcd58ef3684777e8ef0a"


def digest(folder: Path) -> str:
    return hashlib.sha256(b"".join((folder / name).read_bytes() for name in FILES)).hexdigest()


def test_the_workload_is_deterministic(tmp_path: Path) -> None:
    workload.write(tmp_path / "a", 20)
    workload.write(tmp_path / "b", 20)
    assert digest(tmp_path / "a") == digest(tmp_path / "b") == DIGEST
    workload.write(tmp_path / "c", 20, seed=1)
    assert digest(tmp_path / "c") != DIGEST


def test_the_workload_is_valid_and_has_the_seeded_faults(tmp_path: Path) -> None:
    workload.write(tmp_path, 40)
    dataset = load_dataset(tmp_path / "cases.jsonl")
    corpus = load_corpus(tmp_path / "corpus.json")
    assert len({case.id for case in dataset.cases}) == 40
    assert any("\u0600" <= char <= "\u06ff" for char in dataset.cases[0].query)
    reports = {}
    for name in ("baseline", "candidate"):
        results = load_results(tmp_path / f"{name}.jsonl")
        assert check_compatibility(dataset, results).status == "verified"
        reports[name] = evaluate(dataset, results, corpus=corpus, k=bench.K)
    assert not reports["baseline"].diagnostics()
    assert reports["baseline"].corpus is not None
    assert not any(reports["baseline"].corpus["not_in_corpus"].values())
    changes = compare(reports["baseline"], reports["candidate"]).changes
    regressed = {change.case_id for change in changes if change.transition == "regressed"}
    # Every seeded fault, in both of its cases, and no other case.
    assert regressed == {
        f"case-{number:06d}" for number in range(40) if number % workload.PERIOD in workload.FAULTS
    }
    assert Counter(workload.FAULTS.values()) == Counter(set(workload.FAULTS.values()))


@pytest.mark.parametrize("cases, words", [(0, 60), (20, 0)])
def test_an_empty_workload_is_refused(cases: int, words: int, tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="at least 1"):
        workload.write(tmp_path, cases, answer_words=words)


def test_timings_are_written_as_json_and_csv(tmp_path: Path) -> None:
    arguments = ["time", "--sizes", "20", "--warmup", "0", "--repeats", "2"]
    assert bench.main([*arguments, "--out", str(tmp_path)]) == 0
    record = json.loads((tmp_path / "timings.json").read_text(encoding="utf-8"))
    (one,) = record["workloads"]
    assert one["cases"] == 20
    assert set(one["phases"]) >= {"end_to_end_process", "evaluate", "component_report_json"}
    for values in one["phases"].values():
        ordered = ("min_ms", "p25_ms", "median_ms", "p75_ms", "max_ms")
        assert [values[name] for name in ordered] == sorted(values[name] for name in ordered)
    assert (record["warmup_runs"], record["measured_runs"]) == (0, 2)
    with (tmp_path / "timings.csv").open(encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file))
    assert {row["phase"] for row in rows} == set(one["phases"])
    assert str(tmp_path) not in json.dumps(record)


def test_shares_count_the_candidates_and_restore_them(tmp_path: Path) -> None:
    before = (json.dumps, schema._normalize)
    arguments = ["share", "--sizes", "20", "--repeats", "1", "--out", str(tmp_path)]
    assert bench.main(arguments) == 0
    assert (json.dumps, schema._normalize) == before
    record = json.loads((tmp_path / "shares.json").read_text(encoding="utf-8"))
    found = record["workloads"][0]["shares"]
    assert set(found) == {"normalize", "indented_json", "printable"}
    for values in found.values():
        assert 0 < values["share"] < 1 and values["calls_per_run"] > 0


@pytest.mark.parametrize("mode, runs", [("share", (1, 2)), ("profile", (0, 1))])
def test_the_record_says_what_the_mode_did(
    mode: str, runs: tuple[int, int], tmp_path: Path
) -> None:
    arguments = [mode, "--sizes", "20", "--warmup", "7", "--repeats", "2", "--out", str(tmp_path)]
    assert bench.main(arguments) == 0
    (name,) = tmp_path.glob("*.json")
    record = json.loads(name.read_text(encoding="utf-8"))
    assert (record["warmup_runs"], record["measured_runs"]) == runs


@pytest.mark.parametrize("mode", ["time", "share", "profile"])
def test_an_unexpected_exit_status_writes_no_record(
    mode: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prepare = bench.prepare

    def broken(folder: Path, cases: int, answer_words: int) -> list[str]:
        command = prepare(folder, cases, answer_words)
        command[3] = str(folder / "absent.jsonl")  # the candidate results: exit 2
        return command

    monkeypatch.setattr(bench, "prepare", broken)
    arguments = [mode, "--sizes", "20", "--warmup", "0", "--repeats", "1", "--out", str(tmp_path)]
    with pytest.raises(RuntimeError, match="exited 2"):
        bench.main(arguments)
    assert not list(tmp_path.iterdir())


def test_a_profile_names_functions_without_folders(tmp_path: Path) -> None:
    arguments = ["profile", "--sizes", "20", "--top", "5", "--out", str(tmp_path)]
    assert bench.main(arguments) == 0
    record = json.loads((tmp_path / "profile.json").read_text(encoding="utf-8"))
    for rows in record["workloads"][0]["profile"].values():
        assert len(rows) == 5
        assert all("/" not in row["function"] and "\\" not in row["function"] for row in rows)
    assert str(Path.home()) not in json.dumps(record)
