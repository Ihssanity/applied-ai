# Python SDK

Requires Python 3.12 or later.

## What works today

- Versioned contracts and strict loading for evaluation datasets, saved results and corpus inventories.
- Offline scoring of saved results, with JSON and Markdown reports: `applied-ai eval run`.
- Failure diagnostics, baseline comparison (`applied-ai eval compare`), release gates and
  human-review import.
- Capturing results from your own Python function.
- `applied-ai eval check` and `applied-ai eval schema`.
- `FakeProvider`, an offline stand-in for a model.

Not implemented yet: the runtime, live providers and deployment.

## Install and try it

From the repository root:

```console
python -m pip install ./sdk
python examples/procurement/demo.py
applied-ai eval run examples/standalone-eval/cases.jsonl examples/standalone-eval/sample-run.jsonl --corpus examples/standalone-eval/corpus.json --k 1 --out reports/demo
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
`{"kind": "corpus", "schema_version": 1, "ids": ["kettle-manual"]}`. `eval run` lists IDs
that are not in it; that is information, not a failure.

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

A results header may declare `subset`, the case IDs the producer chose to run. It must be
non-empty, without repeats, and hold the `case_id` of every result; otherwise the file is
invalid. A subset that names an unknown case, or every case, makes the results `incompatible`,
and `--allow-version-mismatch` does not override that.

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
the ID, version or fingerprint differs, a case ID is unknown, evidence granularity differs or
the declared subset does not fit the dataset.

## Scoring

```console
applied-ai eval run cases.jsonl run.jsonl --k 5 --out reports/first
```

```python
from applied_ai.evaluation import evaluate, load_dataset, load_results

report = evaluate(load_dataset("cases.jsonl"), load_results("run.jsonl"), k=5)
print(report.summary())
for failure in report.failures():
    print(failure.case_id, failure.metric, failure.outcome.state, failure.outcome.detail)
report.save("reports/first")  # report.json and report.md
```

Scoring needs no network, provider or server. Without gates, exit code 0 means the
evaluation ran, even if cases failed. 1 means a [release gate](#release-gates) failed, and 2
that the input was invalid or incompatible.

| Metric | Passes when | Not applicable when |
|---|---|---|
| `evidence_recall` | every expected evidence ID is in the top `k` ranks | no expected evidence |
| `citation_coverage` | every expected citation is cited | no expected citations |
| `unexpected_citations` | nothing else is cited | citations unlabelled, or not exhaustive |
| `citation_precision` | every citation is expected | not exhaustive, none expected, or nothing cited |
| `citations_retrieved` | every cited ID was retrieved | nothing cited |
| `abstention` | `abstained` matches `behavior` | no `behavior` |
| `escalation` | `escalated` matches `escalate` | no `escalate` |
| `answer_checks` | required phrases present, banned ones absent | no checks |

- Each case is `pass`, `fail`, `unknown` (your results lack the field), `error` (no result, a
  system error or a broken metric), `needs_review` or `not_applicable`.
- The **pass rate** is `pass / applicable`, where applicable is everything but `not_applicable`.
  With nothing applicable it is `n/a`. A missing result stays in the denominator. There is no
  overall composite score.

### Reading the mean

Some metrics also record a number per case. Its mean is reported beside the pass rate:

| Metric | Mean of | Better |
|---|---|---|
| `evidence_recall`, `citation_coverage`, `citations_retrieved`, `citation_precision` | score: a fraction | higher |
| `unexpected_citations` | count: unexpected citations per case | lower |
| custom metric that sets `score` | score | unspecified |

The mean covers **only the scored cases** (passed or failed, with a number). A missing or
failed result is left out of it, not counted as zero, so the mean can look better when results
are missing. Read it with `scored / applicable`: reports mark it **incomplete** when the two
differ. `report.json` gives `score_type`, `direction`, `scored`, `unscored` and
`scoring_coverage` (`scored / applicable`) for each metric.

With non-exhaustive citation labels, unexpected citations are shown as informational: they
neither pass nor fail and do not enter the mean.

### Answer checks

`answer_checks` is a whole-phrase check, not a judgment of correctness: correctness and
grounding are listed as needing human review. Both sides are first normalised with Unicode
NFKC and case folding, format characters such as zero-width joiners are removed and spaces
collapsed. A phrase then matches only where it does not cut a word or a number:

- `21 days` does not match `121 days`, `ten` does not match `often`, and `21` does not match
  `1.21`, `21,000` or `21days`. Punctuation around a phrase is fine: `(21)`, `21%`, `21.`.
- Letters, digits, combining marks and `_` join words. `.`, `,` and the Arabic decimal and
  thousands separators join digits. Every other character separates.
- **List every form you mean.** `14 day` does not match `14 days`. Arabic prefixes are part of
  the word, so `العاشرة` does not match `والعاشرة`. Diacritics count. This matters most for
  `must_not_include`, where a form you did not list passes.
- Scripts written without spaces (Chinese, Japanese, Thai) are not supported by this check.
- It cannot read meaning: `allowed` matches `not allowed`, and `10` matches `10:30`.

The same rule rejects a dataset whose banned phrase occurs in a required phrase or in the
expected answer.

### What files contain

| Content | Saved results (`save_results`) | `report.json` | `report.md` |
|---|---|---|---|
| Queries, scenario, split, expected labels (including `answer` and `answer_checks`) | no | yes | queries and labels; scenario as headings |
| Answers, abstention and escalation flags, citation IDs, error type | yes | yes | yes |
| Retrieved IDs and ranks | yes | yes, with scores | yes, with scores |
| Latency and usage | yes | yes | yes |
| Retrieved text, error message | yes | no | no |
| `settings`, result `metadata`, `run_id` | yes | no | no |
| Case `metadata`, `notes` | no | no | no |
| System name and version, fingerprints, subset | yes | yes | name, version, fingerprints of the dataset |
| Corpus IDs and differences | no | yes | differences and the ID count |
| Outcome details (may quote IDs, check phrases, or whatever a custom metric writes) | no | yes | yes |
| Diagnostics (IDs, ranks, answers cut at 200 characters) | no | yes | yes |
| `review_subject` hash; reviewer names (never review notes) | no | yes | hash only |

`report.json` also holds a SHA-256 of the whole result set, settings included, so a changed
setting changes the report without the value appearing in it. **Do not put secrets in
`settings`:** saved results keep them. Treat every file as you would the data.

`report.json` declares `report_version` 4. Each metric has its own version, recorded under
`metric_versions`: `answer_checks` is at version 2 (whole-phrase matching). Version 4 added
`content_sha256`, a checksum of everything else in the file. Reports of earlier versions are not
read: score the saved results again. The input file formats are unchanged.

### What `--out` replaces

`--out` records a hash of each file it writes in `.applied-ai-outputs.json` in that directory.
A later run replaces or removes one of those files only if it still has that hash. If a file
with one of the output names was not written by the command, was edited, or is a link, the run
exits 2 and touches nothing: use a fresh directory. Other files are ignored. This includes
outputs of earlier releases and files saved from Python (`report.save` still overwrites).

Every output, from the command or from `save()`, is written to a temporary file beside it and
then moved into place. A hard link or other second name for an old output keeps the old bytes,
and a symbolic link at an output name is replaced, never written through.

A `Report` cannot be modified after scoring: its dictionaries raise `TypeError` and its lists
are tuples. `report.to_dict()` returns an ordinary, detached copy.

## Diagnosing failures

Every report lists likely causes, one diagnostic per problem, so one case can have several.
Each has a code, the observed facts, expected evidence with the rank it was returned at, an
explanation, a next experiment and how to rerun the case. `supported` means the data rules out
the neighbouring causes, `undetermined` that it does not. Neither is a probability or a proof.

| Code | When |
|---|---|
| `coverage_gap` | An expected ID is not in the `--corpus` inventory and was never returned. Never claimed without an inventory |
| `retrieval_miss` | An expected ID was returned below `k`, or is in the inventory and never returned |
| `retrieval_or_coverage` | Never returned, and there is no inventory (undetermined) |
| `generation_or_citation` | All expected evidence was in the top `k` and an answer, citation, review or over-abstention check failed; or something cited was never retrieved |
| `answer_failure` | Such a check failed and no expected evidence is labelled (undetermined) |
| `abstention_failure` | Should have abstained, and answered |
| `escalation_mismatch` | `escalated` differs from the label |
| `insufficient_data` | A labelled check could not run because the result lacks a field (undetermined) |
| `system_error` | No result, or an error. No other rule runs |

A wrong answer is not blamed on generation when expected evidence was missed. Custom metrics
get no diagnosis; their failures are still listed.

An ID that was returned appears in your recorded results, and no more than that. If the
inventory does not list it, the report says so and gives its rank: the inventory may be
incomplete or use another ID.

To investigate one case, regenerate it and score only it. This also prints its evidence:

```console
applied-ai eval run cases.jsonl run.jsonl --case descale
```

A report made with `--case` (`case_ids=` in Python) is marked partial and never passes a gate.

## Comparing two runs

```console
applied-ai eval compare reports/baseline/report.json reports/candidate/report.json --out reports/diff
```

`eval run ... --baseline reports/baseline/report.json` does the same while scoring. In Python,
`compare(baseline_report, candidate_report)`, with `load_report(path)` for saved ones.

- Each case and metric, and each human judgment, is `regressed` (a pass that is gone,
  including to `not_applicable` or `needs_review`: the candidate stopped citing, stopped
  answering or lost its review), `improved` (fail, unknown or error to pass), `changed_state`
  (any other change) or `unchanged`.
- One lost pass is not a regression. `citations_retrieved` going to `not_applicable` is
  `changed_state` when the labels say `behavior: abstain` and `citations: []`, and the candidate
  recorded `abstained: true` and `citations: []`: there is nothing left to cite, and that is the
  repair. Omitted labels or fields, errors, unknown outcomes and lost human judgments do not
  qualify.
- A partial baseline or candidate is noted.
- Score changes are separate from those transitions: a case that still fails but lost more
  evidence is listed as worse.
- `better` and `worse` follow the metric's direction. With `unspecified`, a change is only
  `different`. A custom metric may set `direction = "higher_is_better"` or
  `"lower_is_better"`.
- A change of mean is `not comparable` when different cases applied or were scored.
- Reports must share the dataset ID and version, input and label fingerprints, evaluator and
  metric versions, `k`, evidence granularity and selected cases. Otherwise they are refused
  with the reasons. A different corpus inventory is allowed and noted.
- With `--out`, `comparison.json` (`comparison_version` 3) records the shared `k` and, for each
  side, `results_sha256` and `report_sha256`, the evaluated report's `content_sha256`. The same
  results compared at another `k` therefore give a different file.

`load_report` recomputes built-in outcomes, totals and diagnostics from the per-case data,
checks `content_sha256`, and refuses a report that disagrees with either (exit 2). This catches
accidental edits, for example to an answer that a person has already approved. It does not say
who wrote the file: anyone can recompute the checksum, and custom metric outcomes and human
judgments cannot be recomputed. For a release, score the saved results from a source you trust
in the same job that applies the gates.

## Release gates

Agree the thresholds before looking at candidate results. A gate file is TOML:

```toml
[[gate]]
metric = "abstention"
split = "heldout"
expected_behavior = "abstain"
max_failures = 0

[[gate]]
metric = "evidence_recall"
min_pass_rate = 0.8

[[gate]]
max_regressions = 0
```

```console
applied-ai eval run cases.jsonl run.jsonl --gates gates.toml --baseline reports/baseline/report.json --out reports/release
```

On the two-case sample above this exits 1: it has no held-out case, so the first gate has
nothing to check. In Python: `check_gates(report, load_gates("gates.toml"), baseline=baseline_report)`.

- Filters: `split`, `scenario`, `expected_behavior`. `metric` is any metric, `correctness` or
  `grounding`. Each gate needs `min_pass_rate`, `max_failures` or `max_regressions`; the first
  two need a `metric`, because pooling metrics would be a composite score.
- A gate without a `metric` covers every metric, plus human judgments recorded in either run.
- A gate **fails**, whatever its threshold, if the results or a supplied baseline are
  unverified, it matches no applicable case, a gated result is missing, a gated check is `error`,
  `unknown` or `needs_review`, a review of a gated case is stale, or it counts regressions and
  there is no baseline.
- A gate with `max_regressions` also needs a usable baseline: within its cases and metrics, no
  missing result, `error`, `unknown`, `needs_review` or stale review. A baseline `fail` is a
  known outcome and is fine. Human judgments count only if the gate names one, or one was
  recorded. Reasons name the side, case and check. `eval compare` without gates still accepts
  such a baseline.
- Partial runs, unknown keys or metrics, an empty file and incompatible baselines are refused
  with exit code 2. There is no override.
- A gate sees only the metric and cases it selects. A crash on a case that its metric does not
  apply to, or outside its filters, does not fail it. Keep one `max_regressions = 0` gate with
  no `metric` or filters to cover everything.
- With `--out`, `gates.json` (`gates_version` 2) records the verdict, the reasons, hashes of
  the rules and the results, and for each report evaluated its `content_sha256` and `k`.
  `--out` first removes `gates.*` and `comparison.*` that an earlier run wrote, and writes them
  only when they could be produced. CI should rely on the exit code.

## Human reviews

Correctness and grounding need a person. Each report shows a `review_subject` hash for every
result that can be judged. One record per case, after a header:

```json
{"kind": "reviews", "schema_version": 1}
{"case_id": "descale", "subject_sha256": "sha256:...", "correctness": "pass", "grounding": "pass", "reviewer": "am", "note": ""}
```

```console
applied-ai eval run cases.jsonl run.jsonl --reviews reviews.jsonl
```

The hash covers the query, metadata, labels, evidence granularity (the dataset's declaration,
otherwise the results'), answer, abstention and escalation flags, citations, and retrieved IDs,
ranks and text. Scores, latency and run IDs are not covered. If any of them changes, the review is **stale**:
it is listed, not applied, and fails every gate over that case. Duplicate records, unknown
cases and judgments of a case with no answer are refused. Judgments are reported apart from
the deterministic metrics. A reviewer reads the retrieved text in your results file; reports
never copy it.

When a dataset declares no granularity and the results do, a review made with an earlier release
is now stale. Score the original saved results again, check the judgment still holds, and use
the new `review_subject`. Other reviews are unaffected.

### Label corrections and dataset versions

A report records an input fingerprint (what your application was asked) and a label
fingerprint (how it is judged: expected values, scenario, split, granularity). After
correcting a label, score the same results again; no new run is needed. If you also raised
`dataset_version`, scoring is refused unless you pass `--allow-version-mismatch`
(`allow_version_mismatch=True`). That works only when the dataset ID, input fingerprint, case
IDs and any declared granularity agree, and the report is marked `RESCORED`.

### Capturing results

```python
from applied_ai.evaluation import CaseInput, capture, load_dataset, save_results


def answer(case: CaseInput) -> dict:
    # case has id, query and metadata. It never sees labels, scenario or notes.
    return {
        "answer": "Monthly.",
        "abstained": False,
        "retrieved": [{"id": "kettle-manual", "rank": 1}],
        "citations": ["kettle-manual"],
    }


results = capture(
    load_dataset("cases.jsonl"),
    answer,
    system={"name": "my-bot", "version": "2"},
    settings={"top_k": 5},
    evidence_granularity="document",
)
save_results(results, "candidate.jsonl")
```

Return any result field except `case_id`; `capture` binds it to the case and times the call.

- An exception from your function is recorded as that case's error **by type name only**. An
  invalid return value is recorded as `InvalidOutput`, naming at most a result field and the
  rule it broke. `KeyboardInterrupt` and `SystemExit` stop the run.
- Arguments `capture` cannot use (`system`, `settings`, `evidence_granularity`, `case_ids`, a
  non-callable) raise `ConfigError` before any case runs. An invalid dataset raises
  `SchemaError`.
- Only synchronous functions are supported. An `async def` function or callable object is
  refused before any case runs. A plain function that returns an awaitable is found at its
  first call, and `capture` stops there.
- `case_ids=[...]` runs a subset, each ID once. The report says the run is partial and how many
  cases were selected. A selected case without a result is reported separately as incomplete.

### Custom metrics

```python
from applied_ai.evaluation import Case, Outcome, Result, evaluate, load_dataset, load_results


class ShortAnswer:
    name = "short_answer"
    version = "1"

    def score(self, case: Case, result: Result) -> Outcome:
        if result.answer is None:
            return Outcome.unknown("no answer recorded")
        return Outcome.from_bool(len(result.answer) <= 200)


report = evaluate(
    load_dataset("cases.jsonl"), load_results("run.jsonl"), extra_metrics=[ShortAnswer()]
)
print(report.metrics()["short_answer"].pass_rate)
```

A metric gets copies, and is called only for cases with a successful result. If it raises, that
case is an `error` for that metric and the run continues. `Outcome.from_bool` takes `True` or
`False` only, so a string such as `"false"` cannot pass by accident.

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
