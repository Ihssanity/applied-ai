# Python baseline for offline evaluation

The workload is synthetic and generated on the spot. Nothing calls a model, a provider or the
network. Timings describe one machine on one day; no test or CI job passes or fails on them.

## Run it

From `sdk/`, after `uv sync`:

```console
uv run python benchmarks/bench.py time --out benchmarks/results/mine
uv run python benchmarks/bench.py share --sizes 500,5000 --repeats 5 --out benchmarks/results/mine
uv run python benchmarks/bench.py profile --sizes 5000 --out benchmarks/results/mine
```

A full `time` run took about 8 minutes here for each Python version. For a quick look use
`--sizes 20,500 --repeats 3`. `--answer-words` changes the length of the answers. `--warmup` sets
the unmeasured runs of `time` only: `share` always warms up once and `profile` is a single run
without warmup, whatever the options say. Each record gives `warmup_runs` and `measured_runs`.
`time` writes `timings.json` and `timings.csv`. A run that does not exit as expected stops the
benchmark and writes nothing.

**Methodology changes after the results below.** The raw files under [results](results) were
recorded before two changes and are kept as measured. Their `p25_ms` and `p75_ms` use the
exclusive quartile method (the harness now uses the inclusive one). Their `command` field repeats
`--warmup` and `--repeats` for `share` and `profile` too, which did not use them as written.

## Workload

[workload.py](workload.py) writes the same bytes for the same size, answer length and seed
(20261228): unique cases, a quarter in Arabic, English with characters that fold or normalise,
five ranked documents with 30 words of text each, about 60 words per answer, and a corpus of
half as many documents as cases, in two versions. The candidate run has one seeded fault in each
of these per 20 cases: missing citation, retrieval miss, wrong answer, answer instead of
abstention, crash, no result.

| Cases | Input files |
|---|---|
| 20 | 0.08 MB |
| 500 | 2.0 MB |
| 5000 | 20 MB |

The end-to-end task is one `kernvix eval run` of the candidate with `--corpus`, `--baseline`,
`--gates` and `--out`. Generating the files and scoring the baseline are setup and not timed.
The other phases are timed alone, with their inputs built beforehand. They overlap inside the
command, so they do not add up to it.

## Results, 2026-12-28

Intel Core i7-10850H (12 logical CPUs), 16 GB, Windows 11, Pydantic 2.14.4, `0.1.0rc1` from an
uncommitted tree on `514941a` (`source_sha256` in each file identifies the package code). A
desktop in normal use with one unrelated container running. 1 warmup, 10 repeats.
Raw files: [results](results).

End to end, fresh process, median ms (min to max):

| Cases | Python 3.12.10 | 3.13.15 | 3.14.7 |
|---|---|---|---|
| 20 | 444 (416 to 470) | 594 (578 to 617) | 626 (598 to 673) |
| 500 | 1599 (1520 to 1846) | 1493 (1462 to 1540) | 1685 (1561 to 1914) |
| 5000 | 13949 (13368 to 15025) | 11846 (11251 to 12272) | 13123 (12558 to 20138) |

About 350 ms of the 20-case run on 3.12 is starting Python and importing (in process: 93 ms).

Phases at 5000 cases, median ms:

| Phase | 3.12 | 3.13 | 3.14 |
|---|---|---|---|
| Load cases, results, corpus | 941 | 816 | 1138 |
| Score and diagnose (`evaluate`) | 1876 | 1556 | 2143 |
| Render report JSON and Markdown | 2312 | 1551 | 1955 |
| Save report (render and write) | 2359 | 1635 | 2055 |
| Load baseline report | 3752 | 3511 | 3774 |
| Compare and gates | 3432 | 3540 | 4488 |

The 3.14 numbers are the noisiest (one 5000-case run took 20 s, and its in-process median,
17.5 s, was slower than the fresh process). Treat differences of 20% or less as noise.

**CPU, not I/O.** Saving costs within about 100 ms of rendering alone, so writing 20 MB inputs'
reports to disk is small. Loading a saved report and comparing are the largest phases because a
load recomputes scores, diagnoses and checksum to refuse edited reports. That is deliberate.

## Hot spots

`share` times every call to three candidates inside the unprofiled command. The result is an
instrumented estimate of what removing the candidate could save, not an exact upper bound.

| Candidate (5000 cases) | 3.12 | 3.13 | 3.14 |
|---|---|---|---|
| Indented JSON encoding | 11.6% (2.0 s) | 3.2% (0.46 s) | 3.6% (0.60 s) |
| Text normalisation (`_normalize`) | 5.6% (0.99 s) | 5.4% (0.77 s) | 5.5% (0.93 s) |
| Terminal-safety escaping (`_printable`) | 4.0% (0.71 s) | 4.3% (0.62 s) | 5.5% (0.92 s) |

At 500 cases the shares are 12.9%, 3.3% and 3.0% for JSON, and close to the above otherwise.

`profile` (cProfile, a separate run, about three times slower) lists self time, cumulative time
and call counts. On 3.12 the pure-Python JSON encoder leads (over 17 million calls); cProfile
inflates many small Python calls, so use `share` for how much of a run something is. CPython 3.13
and later encode indented JSON in C, which is why that hot spot nearly disappears. The rest is
spread: copying report values (`_thaw`), per-character checks in `_printable` and validation, and
repeated report checksums in one command.

The last is a possible Python-only improvement. Nothing was optimised: the code is frozen.

## Candidate for the Week 11 prototype

**Text normalisation** (`evaluation/schema.py::_normalize`, used by label validation and
`answer_checks`), as a learning prototype. **A shipping speedup is very unlikely**: it is about
5.5% of the run, so even removing all of that time would not normally meet the 10% end-to-end
requirement of [the native gate](../docs/native-gate.md).

- It is a small boundary, one string in and one out, so parity can be tested exhaustively.
- Its slow part is a Python loop over characters; NFKC and case folding are already C. A 2x
  component speedup is plausible. Crossing into native code tens of thousands of times costs
  some of it.
- Parity risk: Python 3.12, 3.13 and 3.14 ship different Unicode versions. A crate with its own
  tables would give different answers on some of them.
- A Python shortcut (for example for ASCII text) may get much of the gain. Measure against it.

Report JSON encoding was not chosen. It is the only share above 10%, and only on 3.12, where it
would take roughly a 7x faster encoder to save 10%; on 3.13 and later the standard library
already does this in C. Its output must also match byte for byte, because checksums depend on it.

On this evidence the expected outcome is **defer**, and ship the Python package.

The prototype was then built and measured: **deferred**. See [the record](../native/README.md).
