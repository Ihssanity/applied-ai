# Release notes: 0.1.0rc1 (draft)

A private release candidate. It is **not** published or tagged, and it is not claimed to be
production ready. See [what still blocks a release](release-readiness.md).

## What it is

- Offline scoring of saved RAG results, diagnoses, comparison, release gates and human review.
- A small runtime for one handler, a fake provider, and optional local HTTP and container serving.
- A frozen interface: [compatibility and versions](compatibility.md).

## Known limits

- `GroqProvider` and the Render commands were tested against stand-ins only. Live `--apply` is
  disabled on `deploy up`, `rollback` and `down`.
- Reports scored by `0.0.0` must be scored again before they can be compared.
- Tested on Windows 11 and Linux, x86-64, Python 3.12 to 3.14. macOS was not tested.
- Evaluation is CPU-bound: a 5000-case run with a baseline takes about 10 to 14 seconds on the
  [measured machine](../benchmarks/README.md).

## Native code

None ships. A Rust prototype of text normalisation was 5x faster on that step and lowered the
whole 5000-case run by at most about 6%, under the 10% the [native gate](native-gate.md) requires. It was
deferred and stays in the repository as an educational experiment (`sdk/native`).
