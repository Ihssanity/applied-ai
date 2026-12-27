# Frozen interface: 0.1 release candidate

`0.1.0rc1` is a local candidate. It is not tagged or published, the version number and publishing
still need the owners' approval, and it is not claimed to be production ready. From this freeze
until release: fixes, documentation and packaging only. No new features.

## Public Python API

Public means exported by one of these modules. Names that start with `_`, and modules that do
(`kernvix._asgi`, `kernvix._json`, `deployment._recovery` and so on), are private and change
without notice. So do `kernvix.cli`, `kernvix.config` and `kernvix.runtime`: import from the
modules below.

| Module | Exports |
|---|---|
| `kernvix` | `App`, `Run`, `RunResult`, `Usage`, `current_run`, and `__version__` |
| `kernvix.evaluation`, loading and saving | `load_dataset`, `load_results`, `load_corpus`, `load_gates`, `load_reviews`, `load_report`, `save_results`, `SCHEMA_VERSION` |
| `kernvix.evaluation`, running | `evaluate`, `capture`, `compare`, `check_gates`, `check_compatibility` |
| `kernvix.evaluation`, file models | `Dataset`, `Case`, `Expected`, `AnswerChecks`, `ResultSet`, `Result`, `ResultError`, `RetrievedEvidence`, `Usage`, `SystemInfo`, `DatasetRef`, `Corpus`, `Gate`, `Review`, `CaseInput` |
| `kernvix.evaluation`, what you get back | `Report`, `CaseReport`, `Tally`, `Failure`, `Diagnostic`, `EvidenceRank`, `Comparison`, `Change`, `GateResult`, `GateOutcome`, `Compatibility` |
| `kernvix.evaluation`, custom metrics | `Metric`, `Outcome`, `State` |
| `kernvix.evaluation`, errors | `ConfigError`, `IncompatibleError`, `SchemaError` |
| `kernvix.providers` | `Provider`, `ModelRequest`, `ModelResponse`, `FakeProvider`, `GroqProvider` |
| `kernvix.deployment` | `plan`, `local_revision`, `deploy`, `DeploymentRecord`, `LocalRevision` |
| `kernvix.errors` | `KernvixError`, `ConfigError`, `SchemaError`, `IncompatibleError`, `DeploymentError`, `ProviderError`, `ProviderTimeout`, `HandlerTimeout` |

Key signatures. Results such as `Report` are returned by these functions; their constructors are
not part of the interface. `transport=` and `sleep=` exist for tests and are not either.

```text
App(handler, *, name, version, http_timeout_s=None, http_token_env=None, on_startup=None, on_shutdown=None)
evaluate(dataset, results, *, corpus=None, k=5, extra_metrics=(), allow_version_mismatch=False, case_ids=None, reviews=None)
capture(dataset, run, *, system, settings=None, evidence_granularity=None, case_ids=None)
compare(baseline, candidate)
check_gates(report, gates, *, baseline=None)
load_report(path)
save_results(results, path)
GroqProvider(*, model, api_key, timeout_s=30.0, transport=None)
FakeProvider(replies=None, *, default='')
plan(service_id, revision)
local_revision(commit=None, directory=None)
deploy(planned, *, api_key, no_payment_method, transport=None, wait_s=900.0, poll_s=10.0, sleep=<built-in function sleep>)
```

A custom `Metric` has `name`, `version` and `score(case, result) -> Outcome`, and may set
`direction`.

## Command line

| Command | Options |
|---|---|
| `kernvix` | `--version`, `--help` |
| `kernvix eval check CASES [RESULTS]` | `--corpus` |
| `kernvix eval run CASES RESULTS` | `--corpus`, `--k`, `--out`, `--case`, `--reviews`, `--baseline`, `--gates`, `--allow-version-mismatch` |
| `kernvix eval compare BASELINE_REPORT CANDIDATE_REPORT` | `--gates`, `--out` |
| `kernvix eval schema [dataset\|results\|corpus\|reviews]` | |
| `kernvix run MODULE:APP` | `--input`, `--port`, `--host` |
| `kernvix doctor` | `--target` |
| `kernvix deploy up MODULE:APP` | `--service`, `--commit`, `--apply`, `--no-payment-method`, `--out` |
| `kernvix deploy rollback` | `--service`, `--repo`, `--deploy`, `--commit`, `--apply`, `--no-payment-method`, `--out` |
| `kernvix deploy down` | `--service`, `--name`, `--repo`, `--confirm`, `--apply`, `--out` |

| Exit code | Meaning |
|---|---|
| 0 | Done. For evaluation: it ran, and every gate asked for passed, even if cases failed |
| 1 | A gate failed; an `App` call failed or the server did not start; an applied deployment change was not verified; the output pipe closed |
| 2 | Invalid usage, input or configuration, or reports that cannot be compared |

## Settings

Arguments win over environment variables, which win over `kernvix.toml` in the current folder.
No `.env` file is read.

| Environment | `kernvix.toml` | Default |
|---|---|---|
| `PORT` | `port` | 8000 |
| `KERNVIX_TIMEOUT_SECONDS` | `timeout_s` | 30 |
| `KERNVIX_LOG_LEVEL` | `log_level` | `info` |
| `KERNVIX_LOG_FORMAT` | `log_format` | `text` |

**Live apply is disabled in this candidate.** `--apply` on `deploy up`, `rollback` and `down`
refuses before any request. The plans and dry runs work offline; the live integration is not
verified. Once applying is enabled, it reads `RENDER_API_KEY`. An App reads the token variable it names in
`http_token_env`. Variables such as `GROQ_API_KEY`, `GROQ_MODEL` and `QA_PROVIDER` belong to the
[protected-qa example](../../examples/protected-qa/README.md), not to the SDK.

## Files and versions

| File | Version field |
|---|---|
| dataset, results, corpus, reviews | `schema_version` 1 |
| `report.json` | `report_version` 4 |
| `comparison.json` | `comparison_version` 3 |
| `gates.json` | `gates_version` 2 |
| deployment record | `schema_version` 1 |

`gates.toml` has no version field. Other versions are refused. `eval schema` prints the input
formats. Other files the SDK writes into an output folder are its own bookkeeping.

Built-in metric versions: `evidence_recall` 1, `citation_coverage` 1, `unexpected_citations` 1,
`citation_precision` 1, `citations_retrieved` 1, `abstention` 1, `escalation` 1,
`answer_checks` 2. A changed definition gets a new version.

The same inputs, options and Kernvix version give the same report bytes and checksum. A checksum
detects edits; it authenticates nobody. The [README](../README.md) explains metrics, outcome
states, diagnoses, comparison and gates.

## Compatibility and moving to a new version

Version numbers follow SemVer. While the major version is 0, a breaking change may come only with
a new minor version and is listed here. A file format change gets a new version number in the
table above.

Every report records the Kernvix version that scored it (`evaluator_version`). Reports from two
versions are **not** compared: `compare` and `--baseline` exit 2 with "different evaluator
version", even when no metric changed. There is no override. To move:

1. Keep every run's saved results file, not only its report.
2. Score the baseline results again with the new version.
3. Score the candidate with the new version and compare the two. Do not edit report JSON.

Old reports still load unchanged, with their original checksums and diagnoses, including those
written before the package was renamed to Kernvix. They compare among their own version.

### Changes

- `0.1.0rc1`: first candidate. Metrics and file formats are those of the `0.0.0` development
  builds. Reports scored by `0.0.0` must be scored again before comparing.

## Observed combinations

Observed locally on 2026-12-28. "Tested" means the test suite on the source and on the installed
wheel, and the artifact smoke test (base, `serve` and sdist installs).

| System | Python 3.12 | 3.13 | 3.14 |
|---|---|---|---|
| Windows 11, x86-64 | tested | tested | tested |
| Linux (`python:slim` containers), x86-64 | tested | tested | tested |
| macOS | not tested | not tested | not tested |

| Dependencies | Versions |
|---|---|
| Locked | `pydantic` 2.14.4, `uvicorn` 0.58.0 (`serve` extra) |
| Oldest direct, source tests on 3.12 only | `pydantic` 2.9.0, `uvicorn` 0.30.0 |

The two example containers were built and checked on Python 3.12. Not verified at all: a real
Render deployment, rollback or deletion, a real Groq call, and the CI and release workflows on
GitHub.
