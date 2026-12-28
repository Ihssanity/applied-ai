# Native prototype: text normalisation (educational, deferred)

**Decision: defer. It does not ship.** The SDK is pure Python. Nothing in `kernvix`, its wheel,
sdist, build requirements or CI imports, builds or needs this folder.

## What it is

The boundary is `kernvix.evaluation.schema._normalize`: NFKC, case folding, removal of format
characters (category Cf), whitespace collapsing. NFKC and case folding stay in Python, where they
are already C and follow the interpreter's Unicode version. Rust does the other two steps, which
Python does in a loop over characters ([src/lib.rs](src/lib.rs)).

Parity strategy:

- The Rust whitespace and Cf tables are explicit and compared with the interpreter on every code
  point, on each supported Python. Unicode 15.0.0 (3.12), 15.1.0 (3.13) and 16.0.0 (3.14) agree.
- On any other Unicode version the adapter keeps the Python code.
- A Rust string cannot hold a lone surrogate. PyO3 raises `UnicodeEncodeError`, and the adapter
  then runs the Python function, which keeps such characters. No other error is caught.
- A missing or incompatible extension leaves the Python code in place. A native benchmark run then
  exits 70 rather than timing Python as native.

[benchmarks/adapter.py](benchmarks/adapter.py) routes both call sites (`schema`, `metrics`) to the
prototype for one block and restores them. It is for development only.

## Build and test

Needs Rust (stable; observed with 1.101.0) and `maturin` 1.17. One wheel per interpreter. From
`sdk/`, with `PYTHON` a virtual environment that already has `kernvix`, `pytest` and `pydantic`:

```console
maturin build --release --locked -m native/Cargo.toml -i PYTHON --out WHEELS
uv pip install --python PYTHON WHEELS/kernvix_native_prototype-*.whl
PYTHON -m pytest native/tests
PYTHONPATH=native/benchmarks PYTHON -m pytest -p use_native
PYTHON native/benchmarks/compare.py --rustc "rustc 1.101.0" --out native/results/NAME
```

On Windows these builds used the `x86_64-pc-windows-gnu` Rust archives, unpacked without an
installer, because no Microsoft C++ build tools were present. That target had no assembler for
`dlltool`, so LLVM's `llvm-ar` (from the same release), copied as `llvm-dlltool.exe`, was passed
with `RUSTFLAGS="-C dlltool=..."`. An MSVC build, which a published Windows wheel would normally
use, was **not** built or measured. Linux wheels were built in a `python:3.12-bookworm` container
and are tagged `manylinux_2_34`.

## Results, 2026-12-28

Intel Core i7-10850H, Windows 11 and Linux containers under Docker Desktop (WSL2) on the same
machine, `kernvix` 0.1.0rc1 at `8d29011`, Pydantic 2.14.4. 1 warmup, 10 measured repeats,
variants alternating. Raw samples, spread, environment and hashes: [results](results). The Linux
records have no `git_revision` because the container has no git; their `source_sha256` equals the
Windows one.

At 5000 cases, medians (milliseconds). Component is all 52,500 `_normalize` calls of one run.
End to end is one fresh-process `kernvix eval run` with baseline, gates and reports.

| System, Python | Component: Python | Native | Speedup | End to end: Python | Native | Reduction |
|---|---|---|---|---|---|---|
| Windows 3.12.10 | 511.5 | 94.6 | 5.4x | 11981 | 11493 | 4.1% |
| Windows 3.13.15 | 509.1 | 95.8 | 5.3x | 11136 | 10783 | 3.2% |
| Windows 3.14.7 | 548.6 | 94.9 | 5.8x | 11400 | 11530 | -1.1% |
| Linux 3.12.16 | 496.9 | 91.5 | 5.4x | 12474 | 12048 | 3.4% |
| Linux 3.13.18 | 501.4 | 98.2 | 5.1x | 11070 | 10362 | 6.4% |
| Linux 3.14.11 | 511.8 | 96.0 | 5.3x | 10498 | 10035 | 4.4% |

Smaller workloads: component speedup 4.9x to 5.6x. End-to-end differences there are within the
spread of the runs, in both directions.

| [Gate](../docs/native-gate.md) criterion | Result |
|---|---|
| 1. Component at least 2x at every size | pass on all six |
| 2. End to end at least 10% lower at 5000 cases | **fail on all six** |
| 3. Same behaviour, outputs, errors, checksums | pass for what the tests cover |
| 4. Safe to install, tested fallback | **blocked**: fallback passes; no MSVC build, no packaging for users |
| 5. Reproducible warm measurements | pass, on one machine |

The saving in the component (about 0.4 s of 11 to 12 s) is about what the end-to-end runs show.

**Python-only alternative.** `str.translate` with a table of Cf characters (measured in
`compare.py`, not shipped) is 2.1x to 2.4x faster than the current code on 3.14, and no faster
(0.7x to 1.1x) on 3.12 and 3.13. Against it, the prototype is about 2.5x faster on 3.14.

After measuring, `compare.py` had import-order and type fixes; the code it times did not change.

## Every workload

Median milliseconds (minimum to maximum) of 10 repeats. Parity (21 tests) and fallback (in the same
tests) passed for every system and Python below, and every paired end-to-end run wrote identical
files. Each native run was confirmed to have executed Rust, with no fallback.

| System, Python | Cases | Component: Python | Native | Speedup | End to end: Python | Native | Reduction |
|---|---|---|---|---|---|---|---|
| Windows 3.12.10 | 20 | 2.0 (1.9 to 2.2) | 0.4 (0.4 to 0.4) | 5.3x | 417.1 (389.6 to 495.0) | 409.6 (389.5 to 546.2) | 1.8% |
| Windows 3.12.10 | 500 | 49.1 (47.0 to 75.8) | 10.1 (9.0 to 12.2) | 4.9x | 1670.8 (1453.7 to 2020.5) | 1581.1 (1415.5 to 1810.9) | 5.4% |
| Windows 3.12.10 | 5000 | 511.5 (491.6 to 559.1) | 94.6 (91.3 to 100.8) | 5.4x | 11980.9 (11859.5 to 12226.9) | 11492.9 (11392.0 to 11736.3) | 4.1% |
| Windows 3.13.15 | 20 | 2.3 (2.1 to 4.1) | 0.5 (0.4 to 0.8) | 4.9x | 418.3 (412.4 to 431.0) | 417.2 (409.5 to 435.3) | 0.3% |
| Windows 3.13.15 | 500 | 48.8 (48.3 to 50.0) | 9.5 (9.5 to 9.6) | 5.1x | 1257.1 (1223.8 to 1274.1) | 1216.8 (1199.8 to 1348.9) | 3.2% |
| Windows 3.13.15 | 5000 | 509.1 (485.2 to 580.9) | 95.8 (92.7 to 136.1) | 5.3x | 11136.2 (9964.8 to 11752.9) | 10783.0 (9671.2 to 11270.9) | 3.2% |
| Windows 3.14.7 | 20 | 2.2 (2.1 to 2.3) | 0.4 (0.4 to 0.5) | 5.4x | 549.1 (442.8 to 642.7) | 529.4 (451.5 to 826.8) | 3.6% |
| Windows 3.14.7 | 500 | 54.6 (52.8 to 63.7) | 9.7 (9.3 to 10.8) | 5.6x | 1418.7 (1378.7 to 1610.9) | 1495.2 (1354.2 to 1708.5) | -5.4% |
| Windows 3.14.7 | 5000 | 548.6 (535.8 to 621.9) | 94.9 (92.4 to 102.3) | 5.8x | 11400.1 (11024.0 to 12733.3) | 11530.4 (10528.9 to 12344.1) | -1.1% |
| Linux 3.12.16 | 20 | 2.2 (2.0 to 3.4) | 0.4 (0.4 to 0.5) | 5.2x | 360.5 (263.5 to 497.1) | 370.7 (304.4 to 487.3) | -2.8% |
| Linux 3.12.16 | 500 | 57.2 (51.6 to 75.0) | 11.1 (9.5 to 14.0) | 5.2x | 1447.7 (1326.9 to 2017.3) | 1500.1 (1287.0 to 1595.3) | -3.6% |
| Linux 3.12.16 | 5000 | 496.9 (480.6 to 547.2) | 91.5 (88.2 to 99.6) | 5.4x | 12474.4 (12315.8 to 17126.3) | 12048.2 (11896.0 to 13564.2) | 3.4% |
| Linux 3.13.18 | 20 | 1.9 (1.9 to 2.0) | 0.4 (0.4 to 0.4) | 5.1x | 242.5 (214.3 to 275.7) | 240.6 (211.7 to 304.3) | 0.8% |
| Linux 3.13.18 | 500 | 50.7 (48.8 to 56.8) | 9.7 (9.0 to 10.7) | 5.2x | 1188.8 (1114.9 to 1326.7) | 1149.4 (1073.3 to 1212.2) | 3.3% |
| Linux 3.13.18 | 5000 | 501.4 (476.1 to 554.8) | 98.2 (91.1 to 119.9) | 5.1x | 11070.1 (10264.4 to 11648.0) | 10362.2 (9734.4 to 10913.7) | 6.4% |
| Linux 3.14.11 | 20 | 1.8 (1.8 to 2.9) | 0.3 (0.3 to 0.5) | 5.3x | 290.7 (232.6 to 501.2) | 267.0 (234.3 to 320.2) | 8.1% |
| Linux 3.14.11 | 500 | 47.1 (45.1 to 48.9) | 9.1 (8.6 to 9.3) | 5.2x | 1193.5 (1113.1 to 1249.7) | 1126.9 (1083.5 to 1222.0) | 5.6% |
| Linux 3.14.11 | 5000 | 511.8 (468.7 to 686.3) | 96.0 (91.3 to 106.9) | 5.3x | 10498.1 (10387.1 to 11890.9) | 10035.3 (9904.3 to 10895.2) | 4.4% |
