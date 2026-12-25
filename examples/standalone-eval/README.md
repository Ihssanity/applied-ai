# Standalone evaluation files

Synthetic files for a made-up library help desk. They show the version 1 (draft)
contracts and need no course, model or network.

```console
applied-ai eval run examples/standalone-eval/cases.jsonl examples/standalone-eval/sample-run.jsonl --corpus examples/standalone-eval/corpus.json --k 1 --out reports/demo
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

`applied-ai eval check` with the same files validates them without scoring.
