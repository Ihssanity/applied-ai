"""Time and profile offline evaluation on the synthetic workload. See README.md.

    python bench.py time --out results      # results/timings.json and timings.csv
    python bench.py profile --out results   # results/profile.json, a separate cProfile run
    python bench.py share --out results     # results/shares.json, time inside each candidate

Timings are observations of one machine, never pass or fail.
"""

from __future__ import annotations

import argparse
import contextlib
import cProfile
import csv
import hashlib
import io
import json
import os
import platform
import pstats
import statistics
import subprocess
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Callable
from importlib.metadata import version
from pathlib import Path
from typing import Any

import workload

import kernvix
from kernvix import errors
from kernvix.cli import main as cli
from kernvix.errors import _printable
from kernvix.evaluation import (
    check_gates,
    compare,
    evaluate,
    load_corpus,
    load_dataset,
    load_gates,
    load_report,
    load_results,
    metrics,
    schema,
)
from kernvix.evaluation import report as reporting

K = 5
GATES = """# Example thresholds for a benchmark workload only, not a release standard.
[[gate]]
metric = "answer_checks"
min_pass_rate = 0.5

[[gate]]
max_regressions = 0
"""


def _quiet(argv: list[str]) -> int:
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return cli(argv)


def _measured(command: list[str]) -> None:
    """The measured command must fail its seeded gates. Anything else is not a measurement."""
    status = _quiet(command)
    if status != 1:
        raise RuntimeError(f"the command exited {status}")


def prepare(folder: Path, cases: int, answer_words: int) -> list[str]:
    """Write the workload and a baseline report; return the arguments of the measured command."""
    workload.write(folder, cases, answer_words=answer_words)
    (folder / "gates.toml").write_text(GATES, encoding="utf-8")
    common = ["--corpus", str(folder / "corpus.json"), "--k", str(K)]
    score = ["eval", "run", str(folder / "cases.jsonl")]
    status = _quiet(
        [*score, str(folder / "baseline.jsonl"), *common, "--out", str(folder / "base")]
    )
    if status != 0:
        raise RuntimeError(f"the baseline run exited {status}")
    command = [*score, str(folder / "candidate.jsonl"), *common]
    command += ["--baseline", str(folder / "base" / "report.json")]
    command += ["--gates", str(folder / "gates.toml"), "--out", str(folder / "out")]
    return command


def phases(folder: Path, command: list[str]) -> dict[str, Callable[[], object]]:
    """The work to time. Inputs of a phase are built here, outside its measurement."""
    dataset = load_dataset(folder / "cases.jsonl")
    results = load_results(folder / "candidate.jsonl")
    corpus = load_corpus(folder / "corpus.json")
    baseline = load_report(folder / "base" / "report.json")
    gates = load_gates(folder / "gates.toml")
    report = evaluate(dataset, results, corpus=corpus, k=K)
    by_case = {one.case_id: one for one in results.results}
    pairs = [(case, by_case.get(case.id)) for case in dataset.cases]
    texts = [one.answer for one in results.results if one.answer is not None]
    data = report.to_dict()
    lines = report.to_markdown().split("\n")

    def fresh_process() -> None:
        done = subprocess.run(
            [sys.executable, "-m", "kernvix.cli", *command], capture_output=True, check=False
        )
        if done.returncode != 1:  # the seeded faults fail the gates
            raise RuntimeError(f"the command exited {done.returncode}")

    return {
        "end_to_end_process": fresh_process,
        "end_to_end_in_process": lambda: _measured(command),
        "load_inputs": lambda: (
            load_dataset(folder / "cases.jsonl"),
            load_results(folder / "candidate.jsonl"),
            load_corpus(folder / "corpus.json"),
        ),
        "evaluate": lambda: evaluate(dataset, results, corpus=corpus, k=K),
        "render_report": lambda: (report.to_json(), report.to_markdown()),
        "save_report": lambda: report.save(folder / "saved"),
        "load_baseline_report": lambda: load_report(folder / "base" / "report.json"),
        "compare_and_gates": lambda: (
            compare(baseline, report),
            check_gates(report, gates, baseline=baseline),
        ),
        # Candidates for native code, each on the same data as the whole run.
        "component_answer_checks": lambda: [
            metrics._answer_checks(case, result, K) for case, result in pairs
        ],
        "component_normalize": lambda: [schema._normalize(text) for text in texts],
        # One indented encoding of the report, and one terminal-safety pass over its Markdown.
        "component_report_json": lambda: reporting._json(data),
        "component_printable": lambda: [_printable(line) for line in lines],
    }


def measure(work: Callable[[], object], warmup: int, repeats: int) -> dict[str, float]:
    for _ in range(warmup):
        work()
    taken = []
    for _ in range(repeats):
        started = time.perf_counter_ns()
        work()
        taken.append((time.perf_counter_ns() - started) / 1e6)
    # Inclusive: the quartiles stay between min and max, also with two repeats.
    low, _, high = (
        statistics.quantiles(taken, n=4, method="inclusive") if repeats > 1 else (taken[0],) * 3
    )
    return {
        "median_ms": round(statistics.median(taken), 3),
        "min_ms": round(min(taken), 3),
        "p25_ms": round(low, 3),
        "p75_ms": round(high, 3),
        "max_ms": round(max(taken), 3),
    }


def profile(command: list[str], top: int) -> dict[str, list[dict[str, Any]]]:
    """One in-process run under cProfile. It is slower than a timed run; read shares, not ms."""
    profiler = cProfile.Profile()
    profiler.runcall(_measured, command)
    stats: dict[tuple[str, int, str], tuple[int, int, float, float, Any]]
    stats = pstats.Stats(profiler).stats  # type: ignore[attr-defined]
    total = sum(entry[2] for entry in stats.values())

    def rows(column: int) -> list[dict[str, Any]]:
        ordered = sorted(stats.items(), key=lambda item: item[1][column], reverse=True)[:top]
        return [
            {
                # The file name alone: a full path would name this machine's folders.
                "function": f"{Path(file).name}:{line}:{name}",
                "calls": entry[1],
                "self_ms": round(entry[2] * 1000, 1),
                "cumulative_ms": round(entry[3] * 1000, 1),
                "self_share": round(entry[2] / total, 3),
            }
            for (file, line, name), entry in ordered
        ]

    return {"by_self_time": rows(2), "by_cumulative_time": rows(3)}


def shares(command: list[str], repeats: int) -> dict[str, dict[str, float]]:
    """The part of one in-process run spent inside each candidate, however often it is called.

    Each call is timed, without a profiler. The shares are instrumented estimates of what replacing
    a candidate could save, not exact upper bounds: the timing wrappers add time of their own.
    """
    spent: Counter[str] = Counter()
    calls: Counter[str] = Counter()

    def timed(name: str, work: Callable[..., Any], only: str | None = None) -> Callable[..., Any]:
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            if only is not None and kwargs.get(only) is None:
                return work(*args, **kwargs)
            started = time.perf_counter_ns()
            try:
                return work(*args, **kwargs)
            finally:
                spent[name] += time.perf_counter_ns() - started
                calls[name] += 1

        return wrapper

    _measured(command)  # the one warmup, which also imports everything that has to be patched
    original = errors._printable
    printable = timed("printable", original)
    patches: list[tuple[Any, str, Any]] = [
        (module, "_printable", printable)
        for name, module in list(sys.modules.items())
        if name.startswith("kernvix") and getattr(module, "_printable", None) is original
    ]
    patches += [
        (module, "_normalize", timed("normalize", getattr(module, "_normalize")))  # noqa: B009
        for module in (schema, metrics)
    ]
    patches.append((json, "dumps", timed("indented_json", json.dumps, only="indent")))
    saved = [(module, name, getattr(module, name)) for module, name, _ in patches]
    try:
        for module, name, replacement in patches:
            setattr(module, name, replacement)
        started = time.perf_counter_ns()
        for _ in range(repeats):
            _measured(command)
        total = time.perf_counter_ns() - started
    finally:
        for module, name, value in saved:
            setattr(module, name, value)
    return {
        name: {
            "share": round(spent[name] / total, 4),
            "ms_per_run": round(spent[name] / repeats / 1e6, 3),
            "calls_per_run": calls[name] // repeats,
        }
        for name in ("normalize", "indented_json", "printable")
    }


def _git(*arguments: str) -> str | None:
    try:
        done = subprocess.run(
            ["git", "-C", str(Path(__file__).parent), *arguments],
            capture_output=True,
            text=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    return done.stdout.strip()


def source_sha256() -> str:
    """Identifies the measured package files, committed or not."""
    root = Path(kernvix.__file__).parent
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*.py"), key=lambda p: p.relative_to(root).as_posix()):
        digest.update(path.relative_to(root).as_posix().encode() + b"\0")
        digest.update(path.read_bytes().replace(b"\r\n", b"\n") + b"\0")
    return digest.hexdigest()


def environment() -> dict[str, Any]:
    """What a reader needs to judge the numbers. No host, user or folder names."""
    status = _git("status", "--porcelain")
    return {
        "os": f"{platform.system()} {platform.release()}",
        "machine": platform.machine(),
        "processor": platform.processor() or "not reported",
        "logical_cpus": os.cpu_count(),
        "python": f"{platform.python_implementation()} {platform.python_version()}",
        "kernvix": kernvix.__version__,
        "pydantic": version("pydantic"),
        "pydantic_core": version("pydantic-core"),
        "git_revision": _git("rev-parse", "HEAD"),
        "git_dirty": None if status is None else bool(status),
        "source_sha256": source_sha256(),
    }


def _sizes(text: str) -> list[int]:
    sizes = [int(one) for one in text.split(",")]
    if any(one < 1 for one in sizes):
        raise argparse.ArgumentTypeError("sizes must be at least 1")
    return sizes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("mode", choices=("time", "profile", "share"))
    parser.add_argument("--sizes", type=_sizes, default=[20, 500, 5000], help="cases, by comma")
    parser.add_argument("--answer-words", type=int, default=60)
    parser.add_argument("--warmup", type=int, default=2)
    parser.add_argument("--repeats", type=int, default=15)
    parser.add_argument("--top", type=int, default=20, help="profile rows")
    parser.add_argument("--out", type=Path, default=Path("results"))
    args = parser.parse_args(argv)
    if args.repeats < 1 or args.warmup < 0:
        parser.error("--repeats must be at least 1 and --warmup at least 0")
    # What each mode really does: share warms up once, a profile is one run without warmup.
    warmup, repeats = {
        "time": (args.warmup, args.repeats),
        "share": (1, args.repeats),
        "profile": (0, 1),
    }[args.mode]
    record: dict[str, Any] = {
        "command": f"bench.py {args.mode} --sizes {','.join(map(str, args.sizes))} "
        f"--answer-words {args.answer_words} --warmup {args.warmup} --repeats {args.repeats}",
        "warmup_runs": warmup,
        "measured_runs": repeats,
        "seed": workload.SEED,
        "k": K,
        "answer_words": args.answer_words,
        "environment": environment(),
        "workloads": [],
    }
    for size in args.sizes:
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            command = prepare(folder, size, args.answer_words)
            names = ("cases.jsonl", "corpus.json", "baseline.jsonl", "candidate.jsonl")
            one: dict[str, Any] = {
                "cases": size,
                "input_bytes": {name: (folder / name).stat().st_size for name in names},
                "input_sha256": {
                    name: hashlib.sha256((folder / name).read_bytes()).hexdigest() for name in names
                },
            }
            if args.mode == "profile":
                one["profile"] = profile(command, args.top)
            elif args.mode == "share":
                one["shares"] = shares(command, args.repeats)
            else:
                one["phases"] = {
                    name: measure(work, args.warmup, args.repeats)
                    for name, work in phases(folder, command).items()
                }
            record["workloads"].append(one)
            print(f"{args.mode}: {size} cases done", file=sys.stderr)
    args.out.mkdir(parents=True, exist_ok=True)
    name = {"time": "timings", "profile": "profile", "share": "shares"}[args.mode]
    (args.out / f"{name}.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    if args.mode == "time":
        with (args.out / "timings.csv").open("w", encoding="utf-8", newline="") as file:
            fields = ("cases", "phase", "median_ms", "min_ms", "p25_ms", "p75_ms", "max_ms")
            table = csv.DictWriter(file, fields)
            table.writeheader()
            for one in record["workloads"]:
                for phase, values in one["phases"].items():
                    table.writerow({"cases": one["cases"], "phase": phase} | values)
    return 0


if __name__ == "__main__":
    sys.exit(main())
