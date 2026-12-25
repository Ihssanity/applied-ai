# Standalone evaluation files

Synthetic files for a made-up library help desk. They show the version 1 (draft)
contracts and need no course, model or network.

```console
applied-ai eval check examples/standalone-eval/cases.jsonl examples/standalone-eval/sample-run.jsonl --corpus examples/standalone-eval/corpus.json
```

`eval check` validates the files and confirms that the results belong to the
dataset. It does not score them; scoring is not implemented yet. The `loan-period`
result cites an outdated document on purpose, for the scorer to catch later.
