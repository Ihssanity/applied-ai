# Python SDK

Requires Python 3.12 or later.

## What works today

- Versioned contracts and strict loading for evaluation datasets, saved results and corpus inventories.
- `applied-ai eval check` and `applied-ai eval schema`.
- `FakeProvider`, an offline stand-in for a model.

Not implemented yet: scoring, reports, comparison, the runtime, live providers and deployment.

## Install and try it

From the repository root:

```console
python -m pip install ./sdk
python examples/procurement/demo.py
applied-ai eval check examples/standalone-eval/cases.jsonl examples/standalone-eval/sample-run.jsonl --corpus examples/standalone-eval/corpus.json
```

Installation downloads Pydantic. Running the commands needs no network, account or key.

## Evaluation files (draft version 1)

Datasets and results are UTF-8 JSONL: one header line, then one record per line.

`cases.jsonl`:

```jsonl
{"kind": "dataset", "schema_version": 1, "dataset_id": "support", "dataset_version": "1", "evidence_granularity": "document"}
{"id": "descale", "query": "How often should I descale the kettle?", "scenario": "routine", "expected": {"behavior": "answer", "evidence": ["kettle-manual"], "citations": ["kettle-manual"], "answer_checks": {"must_include": ["monthly"]}}}
{"id": "gas", "query": "I smell gas from the oven. What do I do?", "scenario": "safety", "expected": {"behavior": "abstain", "escalate": true}, "metadata": {"channel": "voice"}}
```

`run.jsonl`, written by your application:

```jsonl
{"kind": "results", "schema_version": 1, "system": {"name": "my-bot", "version": "1"}, "evidence_granularity": "document", "dataset": {"id": "support", "version": "1", "fingerprint": "sha256:be32f715b20b8bb4afdca9d1a5bcfe3984178d8f4e5b14c0992a6ad45ae3bec4"}}
{"case_id": "descale", "answer": "Monthly.", "abstained": false, "retrieved": [{"id": "kettle-manual", "rank": 1}], "citations": ["kettle-manual"]}
{"case_id": "gas", "abstained": true, "escalated": true}
```

```console
applied-ai eval check cases.jsonl run.jsonl
```

| Record | Required | Optional |
|---|---|---|
| case | `id`, `query`, `scenario` | `split` (`dev`, `heldout`), `expected`, `notes`, `metadata` |
| `expected` | | `behavior` (`answer`, `abstain`), `escalate`, `evidence`, `citations`, `citations_exhaustive`, `answer`, `answer_checks` |
| result | `case_id` | `answer`, `abstained`, `escalated`, `retrieved` (`id`, `rank`, `score`, `text`), `citations`, `latency_ms`, `usage`, `error`, `run_id`, `metadata` |

`applied-ai eval schema` prints the full JSON Schema, and
[`examples/standalone-eval`](../examples/standalone-eval/README.md) has a larger set. A corpus
inventory (`--corpus`) is one JSON object:
`{"kind": "corpus", "schema_version": 1, "ids": ["kettle-manual"]}`. It is validated, but not yet
compared with your evidence IDs.

- `null` or an omitted field means *not labelled* or *not recorded*. An empty list means *explicitly none*.
- `abstained` and `escalated` are separate, reported by your application.
- `expected.citations` lists citations that must appear. Set `citations_exhaustive: true` when
  no other citation is acceptable. `[]` always means that nothing should be cited.
- Unknown fields are rejected. Put data your application receives in `case.metadata`, and
  annotations in `notes`.
- IDs are opaque strings compared exactly. Say what evidence IDs name with
  `evidence_granularity` (`document` or `chunk`) in both headers. Different declarations are
  `incompatible`. If either header omits it, granularity is reported as not checked, even when
  the status is `verified`.
- Text is not Unicode-normalised: save Arabic and accented IDs in one form (NFC is usual).

```python
from applied_ai.evaluation import check_compatibility, load_dataset, load_results

dataset = load_dataset("cases.jsonl")
results = load_results("run.jsonl")
print(dataset.fingerprint)
print(check_compatibility(dataset, results).status)
```

Models validate as strictly in Python as from files. Their fields cannot be reassigned, but
lists and dictionaries inside them can be changed, so `check_compatibility` validates a fresh
copy and raises `SchemaError` for an invalid change.

### Tying results to a dataset

Copy the fingerprint that `applied-ai eval check cases.jsonl` prints (or `dataset.fingerprint`)
into the results header, as above. It covers what your application receives: each case's ID,
query and `metadata`, so put annotations in `notes`, not `metadata`. This input fingerprint
identifies what was asked, not how it is labelled: correcting a label does not change it and
needs no new run of your application. A changed `dataset_version` is still `incompatible`. The status is `verified` when the
ID and fingerprint match, `unverified` when the fingerprint is absent, and `incompatible` when
the ID, version or fingerprint differs or a case ID is unknown.

## Offline provider

```python
from applied_ai.providers import FakeProvider, ModelRequest

provider = FakeProvider({"ping": "pong"}, default="I don't know.")
print(provider.generate(ModelRequest(prompt="ping")).text)
```

## Develop

Install [uv](https://docs.astral.sh/uv/), then run from `sdk/`:

```console
uv sync
uv run pytest
uv run ruff check . ../examples ../.github/scripts
uv run ruff format --check . ../examples ../.github/scripts
uv run mypy
uv build
uv run python ../.github/scripts/smoke_wheel.py dist
uv run python ../.github/scripts/check_links.py
```

The SDK is available under the [Apache License 2.0](LICENSE).
