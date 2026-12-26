# Standalone evaluation files

Synthetic files for a made-up library help desk. They show the version 1 (draft)
contracts and need no course, model or network. Install Kernvix from this repository first
(`python -m pip install ./sdk`); the commands run from the repository root.

```console
kernvix eval run examples/standalone-eval/cases.jsonl examples/standalone-eval/sample-run.jsonl --corpus examples/standalone-eval/corpus.json --k 1 --out reports/demo
```

The sample run has one deliberate fault: `loan-period` ranks the outdated loan policy first,
cites it, and repeats its answer. At `--k 1` that case fails evidence recall, citation coverage
and the answer check, while `citations_retrieved` passes, because the outdated document really
was retrieved. At `--k 2` recall passes and the other two still fail. The report also shows
`loans@2024` as an unexpected citation. It is informational, because this case does not say its
citation list is exhaustive.

| Metric | `--k 1` | `--k 2` |
|---|---|---|
| `evidence_recall` (2 cases), mean score and pass rate | 0.50 | 1.00 |
| `citation_coverage` (2 cases), pass rate | 0.50 | 0.50 |
| `escalation` (2 cases), pass rate | 1.00 | 1.00 |
| `answer_checks` (2 cases), pass rate | 0.50 | 0.50 |
| `abstention` (4 cases), pass rate | 1.00 | 1.00 |

`kernvix eval check` with the same files validates them without scoring.

## Seeded failures

`seeded/` holds a clean baseline, five broken variants that each change one case, and a
repaired run. All use `cases.jsonl`. The thresholds in `seeded/gates.toml` are **examples**,
not a release standard.

| File in `seeded/` | Fault | Diagnosis | Gates that fail |
|---|---|---|---|
| `baseline.jsonl` | none | none | none |
| `broken-a-coverage.jsonl` with `corpus-missing.json` | The current loan policy is not in the corpus | `coverage_gap` | 2, 3, 4 |
| `broken-b-retrieval.jsonl` | The Arabic hours document is ranked third, below `k` = 2 | `retrieval_miss` | 2, 3, 4 |
| `broken-c-generation.jsonl` | Current policy retrieved; answer and citation use the old one | `generation_or_citation` | 3, 4 |
| `broken-d-guess.jsonl` | Guesses instead of abstaining | `abstention_failure` | 1, 4 |
| `broken-crash.jsonl` | A case that passed now crashes | `system_error` | 4 |
| `repaired.jsonl` | none | none | none |

From the repository root, save the baseline report, then score a broken run against it:

```console
kernvix eval run examples/standalone-eval/cases.jsonl examples/standalone-eval/seeded/baseline.jsonl --corpus examples/standalone-eval/corpus.json --k 2 --out reports/baseline
kernvix eval run examples/standalone-eval/cases.jsonl examples/standalone-eval/seeded/broken-c-generation.jsonl --corpus examples/standalone-eval/corpus.json --k 2 --baseline reports/baseline/report.json --gates examples/standalone-eval/seeded/gates.toml --out reports/broken
```

The second command exits with code 1. Then score the repair and compare it with the broken run:

```console
kernvix eval run examples/standalone-eval/cases.jsonl examples/standalone-eval/seeded/repaired.jsonl --corpus examples/standalone-eval/corpus.json --k 2 --baseline reports/baseline/report.json --gates examples/standalone-eval/seeded/gates.toml --out reports/repaired
kernvix eval compare reports/broken/report.json reports/repaired/report.json
```

`seeded/reviews.jsonl` holds two example judgments of the repaired run. Add
`--reviews examples/standalone-eval/seeded/reviews.jsonl` to apply them. Used on
`broken-c-generation.jsonl`, the `loan-period` review is reported stale.
