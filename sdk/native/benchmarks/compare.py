"""Paired Python and native timings on the M7 workload, and the ship gate applied to them.

python compare.py --out results/NAME [--sizes 20,500,5000] [--warmup 1] [--repeats 10]

Run it with the Python that has kernvix and the built extension installed. Variants alternate
order between repeats. Nothing here is a CI assertion.
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import unicodedata
from collections.abc import Callable
from importlib.metadata import version
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "benchmarks"))

import adapter
import bench
import workload

HERE = Path(__file__).resolve().parent
FORMAT = dict.fromkeys(
    point for point in range(sys.maxunicode + 1) if unicodedata.category(chr(point)) == "Cf"
)


def translate(text: str) -> str:
    """A Python-only alternative, for comparison. It is not part of the SDK."""
    folded = unicodedata.normalize("NFKC", text).casefold()
    return " ".join(folded.translate(FORMAT).split())


def summary(samples: list[float]) -> dict[str, Any]:
    low, _, high = (
        statistics.quantiles(samples, n=4, method="inclusive")
        if len(samples) > 1
        else (samples[0],) * 3
    )
    return {
        "median_ms": round(statistics.median(samples), 3),
        "min_ms": round(min(samples), 3),
        "p25_ms": round(low, 3),
        "p75_ms": round(high, 3),
        "max_ms": round(max(samples), 3),
        "samples_ms": [round(one, 3) for one in samples],
    }


def interleaved(
    variants: dict[str, Callable[[], None]], warmup: int, repeats: int
) -> dict[str, dict[str, Any]]:
    samples: dict[str, list[float]] = {name: [] for name in variants}
    for number in range(warmup + repeats):
        order = list(variants) if number % 2 == 0 else list(reversed(variants))
        for name in order:
            started = time.perf_counter_ns()
            variants[name]()
            if number >= warmup:
                samples[name].append((time.perf_counter_ns() - started) / 1e6)
    return {name: summary(taken) for name, taken in samples.items()}


def texts_of(command: list[str]) -> list[str]:
    """Every string the command normalises, in order, repeats included."""
    seen: list[str] = []

    def record(text: str) -> str:
        seen.append(text)
        return adapter.python_normalize(text)

    with adapter.installed(record):
        bench._measured(command)
    return seen


def component(command: list[str], warmup: int, repeats: int) -> dict[str, Any]:
    native = adapter.load()
    if native is None:
        raise RuntimeError("the native prototype is not available")
    texts = texts_of(command)
    functions = {
        "python": adapter.python_normalize,
        "native": adapter.native_normalize(native),
        "python_translate": translate,
    }
    expected = [adapter.python_normalize(text) for text in texts]
    for name, function in functions.items():
        if [function(text) for text in texts] != expected:
            raise RuntimeError(f"{name} does not agree with Python on the workload")

    def run(function: Callable[[str], str]) -> Callable[[], None]:
        def work() -> None:
            for text in texts:
                function(text)

        return work

    before, fell_back = native.calls(), sum(adapter.fallbacks.values())
    times = interleaved({n: run(f) for n, f in functions.items()}, warmup, repeats)
    if native.calls() - before != len(texts) * (warmup + repeats):
        raise RuntimeError("the native variant did not run natively")
    if sum(adapter.fallbacks.values()) != fell_back:
        raise RuntimeError("the native variant fell back")
    return {"calls": len(texts), "characters": sum(map(len, texts)), "times": times}


def end_to_end(folder: Path, command: list[str], warmup: int, repeats: int) -> dict[str, Any]:
    out = folder / "out"
    marker = folder / "marker.json"
    reference: list[tuple[str, bytes]] = []
    markers: dict[str, dict[str, Any]] = {}

    def run(variant: str) -> Callable[[], None]:
        def work() -> None:
            done = subprocess.run(
                [
                    sys.executable,
                    str(HERE / "run_variant.py"),
                    variant,
                    str(marker),
                    "--",
                    *command,
                ],
                capture_output=True,
                check=False,
            )
            if done.returncode != 1:  # the seeded faults fail the gates
                raise RuntimeError(f"the {variant} run exited {done.returncode}")
            record = json.loads(marker.read_text(encoding="utf-8"))
            native = variant == "native"
            if (
                record["variant"] != variant
                or (record["native_calls"] > 0) != native
                or record["extension_imported"] != native
                or record["fallbacks"]
            ):
                raise RuntimeError(f"the {variant} run did not take its own path: {record}")
            markers[variant] = record

        return work

    def checked(variant: str) -> Callable[[], None]:
        """Compare the outputs after the clock stops, the same work for both variants."""

        def work() -> None:
            shutil.rmtree(out, ignore_errors=True)
            run(variant)()

        return work

    samples: dict[str, list[float]] = {"python": [], "native": []}
    for number in range(warmup + repeats):
        order = ["python", "native"] if number % 2 == 0 else ["native", "python"]
        for variant in order:
            work = checked(variant)
            shutil.rmtree(out, ignore_errors=True)
            started = time.perf_counter_ns()
            work()
            taken = (time.perf_counter_ns() - started) / 1e6
            written = sorted((p.name, p.read_bytes()) for p in out.iterdir())
            if not reference:
                reference.extend(written)
            elif written != reference:
                raise RuntimeError(f"the {variant} run wrote different files")
            if number >= warmup:
                samples[variant].append(taken)
    return {
        "times": {name: summary(taken) for name, taken in samples.items()},
        "markers": markers,
        "outputs_identical": True,
        "output_sha256": {name: hashlib.sha256(data).hexdigest() for name, data in reference},
    }


def memory_gib() -> float | None:
    if sys.platform == "win32":

        class Status(ctypes.Structure):
            _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
                (name, ctypes.c_ulonglong)
                for name in ("total", "free", "page", "page_free", "virtual", "v_free", "extended")
            ]

        status = Status()
        status.length = ctypes.sizeof(status)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
        return round(float(status.total) / 2**30, 1)
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemTotal:"):
            return round(int(line.split()[1]) / 2**20, 1)
    return None


def environment(rustc: str) -> dict[str, Any]:
    native = adapter.load()
    if native is None:
        raise RuntimeError("the native prototype is not available")
    # The package file only re-exports the compiled module beside it.
    (binary,) = [
        p for p in Path(native.__file__ or "").parent.iterdir() if p.suffix in (".pyd", ".so")
    ]
    native_root = HERE.parent
    sources = ("Cargo.toml", "Cargo.lock", "src/lib.rs", "benchmarks/adapter.py")
    return bench.environment() | {
        "unicode": unicodedata.unidata_version,
        "memory_gib": memory_gib(),
        "rustc": rustc,
        "maturin_distribution": version("kernvix-native-prototype"),
        "build": "maturin build --release (lto, codegen-units 1), one wheel per interpreter",
        "extension_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
        "native_source_sha256": {
            name: hashlib.sha256(
                (native_root / name).read_bytes().replace(b"\r\n", b"\n")
            ).hexdigest()
            for name in sources
        },
    }


def gate(workloads: list[dict[str, Any]]) -> dict[str, Any]:
    """The two timing criteria of docs/native-gate.md. The others are shown by tests and builds."""
    speedups = {one["cases"]: one["component_speedup"] for one in workloads}
    largest = max(workloads, key=lambda one: one["cases"])
    reduction = largest["end_to_end_reduction_percent"]
    return {
        "component_2x_at_every_size": {
            "speedups": speedups,
            "result": "pass" if all(s >= 2 for s in speedups.values()) else "fail",
        },
        "end_to_end_10_percent_at_largest": {
            "cases": largest["cases"],
            "reduction_percent": reduction,
            "result": "pass" if reduction >= 10 else "fail",
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--sizes", type=bench._sizes, default=[20, 500, 5000])
    parser.add_argument("--answer-words", type=int, default=60)
    parser.add_argument("--warmup", type=int, default=1)
    parser.add_argument("--repeats", type=int, default=10)
    parser.add_argument("--rustc", default="not recorded", help="the output of rustc --version")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.repeats < 1 or args.warmup < 0:
        parser.error("--repeats must be at least 1 and --warmup at least 0")
    record: dict[str, Any] = {
        "command": f"compare.py --sizes {','.join(map(str, args.sizes))} "
        f"--answer-words {args.answer_words} --warmup {args.warmup} --repeats {args.repeats}",
        "seed": workload.SEED,
        "k": bench.K,
        "warmup_runs": args.warmup,
        "measured_runs": args.repeats,
        "environment": environment(args.rustc),
        "workloads": [],
    }
    for size in args.sizes:
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            command = bench.prepare(folder, size, args.answer_words)
            names = ("cases.jsonl", "corpus.json", "baseline.jsonl", "candidate.jsonl")
            part = component(command, args.warmup, args.repeats)
            whole = end_to_end(folder, command, args.warmup, args.repeats)
            medians = {n: t["median_ms"] for n, t in part["times"].items()}
            python, native = (whole["times"][n]["median_ms"] for n in ("python", "native"))
            record["workloads"].append(
                {
                    "cases": size,
                    "input_sha256": {
                        n: hashlib.sha256((folder / n).read_bytes()).hexdigest() for n in names
                    },
                    "component": part,
                    "component_speedup": round(medians["python"] / medians["native"], 3),
                    "python_translate_speedup": round(
                        medians["python"] / medians["python_translate"], 3
                    ),
                    "end_to_end": whole,
                    "end_to_end_reduction_percent": round((python - native) / python * 100, 2),
                }
            )
        print(f"compare: {size} cases done", file=sys.stderr)
    record["gate"] = gate(record["workloads"])
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "paired.json").write_text(json.dumps(record, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
