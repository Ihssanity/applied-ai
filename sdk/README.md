# Kernvix

The Python SDK of this repository. Requires Python 3.12 or later.

This is `0.1.0rc1`, a local release candidate with a frozen interface: see
[compatibility and versions](docs/compatibility.md). It is not published.

## What works today

- Versioned contracts and strict loading for evaluation datasets, saved results and corpus inventories.
- Offline scoring of saved results, with JSON and Markdown reports: `kernvix eval run`.
- Failure diagnostics, baseline comparison (`kernvix eval compare`), release gates and
  human-review import.
- Capturing results from your own Python function.
- `kernvix eval check` and `kernvix eval schema`.
- `FakeProvider`, an offline stand-in for a model.
- A small runtime: wrap one handler in `App` and call it in process, once from the command
  line, over local HTTP or in a local container. `kernvix run` and `kernvix doctor`.
- Optional bearer-token protection for `POST /invoke`.
- Tested against stand-ins only, not yet against the real services: `GroqProvider` and
  `kernvix deploy up`, `rollback` and `down` for an existing free Render service. See
  [Operate and recover](docs/operations.md).

No model has been called and nothing has been deployed by this project.

## Install and try it

New here? Follow the [quickstart](docs/quickstart.md). Kernvix is not published yet, so install it from this repository, preferably in a fresh virtual
environment. From the repository root:

```console
python -m pip install ./sdk
kernvix --version
kernvix --help
kernvix doctor
python examples/procurement/demo.py
kernvix eval run examples/standalone-eval/cases.jsonl examples/standalone-eval/sample-run.jsonl --corpus examples/standalone-eval/corpus.json --k 1 --out reports/demo
```

Installation downloads Pydantic. Running the commands needs no network, account or key. Serving
over HTTP also needs the `serve` extra: `python -m pip install "./sdk[serve]"`. A wheel built
with `uv build` installs the same way. `pip install kernvix` will work only after publication.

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
kernvix eval check cases.jsonl run.jsonl
```

| Record | Required | Optional |
|---|---|---|
| case | `id`, `query`, `scenario` | `split` (`dev`, `heldout`), `expected`, `notes`, `metadata` |
| `expected` | | `behavior` (`answer`, `abstain`), `escalate`, `evidence`, `citations`, `citations_exhaustive`, `answer`, `answer_checks` |
| result | `case_id` | `answer`, `abstained`, `escalated`, `retrieved` (`id`, `rank`, `score`, `text`), `citations`, `latency_ms`, `usage`, `error`, `run_id`, `metadata` |

`kernvix eval schema` prints the full JSON Schema, and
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
from kernvix.evaluation import check_compatibility, load_dataset, load_results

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

Copy the fingerprint that `kernvix eval check cases.jsonl` prints (or `dataset.fingerprint`)
into the results header, as above. It covers what your application receives: each case's ID,
query and `metadata`, so put annotations in `notes`, not `metadata`. This input fingerprint
identifies what was asked, not how it is labelled: correcting a label does not change it and
needs no new run of your application. A changed `dataset_version` is still `incompatible`. The status is `verified` when the
ID and fingerprint match, `unverified` when the fingerprint is absent, and `incompatible` when
the ID, version or fingerprint differs, a case ID is unknown, evidence granularity differs or
the declared subset does not fit the dataset.

## Scoring

```console
kernvix eval run cases.jsonl run.jsonl --k 5 --out reports/first
```

```python
from kernvix.evaluation import evaluate, load_dataset, load_results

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
kernvix eval run cases.jsonl run.jsonl --case descale
```

A report made with `--case` (`case_ids=` in Python) is marked partial and never passes a gate.

## Comparing two runs

```console
kernvix eval compare reports/baseline/report.json reports/candidate/report.json --out reports/diff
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

A version 4 `report.json` written before the SDK was renamed to Kernvix still loads, after the
same checks, and keeps its own checksum. Its rerun steps go on saying `applied-ai eval run`:
type `kernvix eval run` with the same arguments.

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
kernvix eval run cases.jsonl run.jsonl --gates gates.toml --baseline reports/baseline/report.json --out reports/release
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
kernvix eval run cases.jsonl run.jsonl --reviews reviews.jsonl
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
from kernvix.evaluation import CaseInput, capture, load_dataset, save_results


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
from kernvix.evaluation import Case, Outcome, Result, evaluate, load_dataset, load_results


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

## Running a handler

A handler is one ordinary function, `def` or `async def`, that takes one JSON-compatible value
and returns one. Business rules stay in it; the SDK adds no policy of its own.

```python
from kernvix import App


def triage(request: dict) -> dict:
    return {"status": "ready" if request.get("attachment") else "incomplete"}


app = App(triage, name="triage", version="0.1.0")
run = app.invoke({"attachment": None})
print(run.run_id, run.output, run.latency_ms, run.usage)
```

Input and output pass through JSON on every path, so a tuple returns as a list, the handler gets
a copy of the input, and anything JSON cannot hold is refused, including keys that only differ
in Python, such as `1` and `"1"`. The same input therefore gives the
same output in process, from the command line, over HTTP and in a container. Run IDs and timings
differ.

### In process

- `invoke(value)` calls the handler now; its exceptions reach you unchanged. There is no timeout
  and nothing is retried.
- `await app.ainvoke(value)` does the same from async code; a plain function runs in a worker
  thread.
- Inside a running event loop, `invoke` still calls a plain function directly, which blocks the
  loop. For an async handler it raises `ConfigError`: use `ainvoke`.
- `current_run()` returns the run in progress, or None. It follows `await`, tasks and
  `asyncio.to_thread`; a thread you start yourself needs `contextvars.copy_context()`.
- A model call records what it reported with
  `current_run().add_usage(input_tokens=..., output_tokens=..., cost_usd=..., model=...)`.
  Nothing is estimated. `usage` is None when nothing was reported, and a total is None when any
  call left that number out.
- A negative or out-of-range number raises `ConfigError`, as does a report that would push a run
  total out of range (tokens up to 2^63 - 1, cost up to the largest float). That total is then
  None for the run.

### From the command line

Run these in `examples/procurement/`:

```console
kernvix doctor
kernvix run service:app --input requests/missing-quote.json
```

```console
python -m pip install "../../sdk[serve]"
kernvix run service:app --port 8000
```

`MODULE:APP` is imported from the current folder, which runs that code. `--input` makes one call
and prints one JSON result on stdout; it needs no server package. Anything the handler prints goes
to stderr. A handler failure exits 1 with its category and exception type, never its message.
An application that cannot be imported exits 2 the same way: the setting messages of `App(...)`
and `GroqProvider(...)` are shown, what your code raises is not. Print a diagnostic of your own if you want one, naming
settings and never values.

### Over HTTP

```console
curl -H "content-type: application/json" -d @requests/missing-quote.json http://127.0.0.1:8000/invoke
curl http://127.0.0.1:8000/health
```

(In Windows PowerShell, use `curl.exe`.) `POST /invoke` takes the handler's input as the body and
returns `run_id`, `output`, `latency_ms` and `usage`. `GET /health` returns `status` and the app's
`version` without calling the handler. A failure returns only `run_id` and `error`:

| Status | `error` |
|---|---|
| 400 | `invalid_json` (including duplicate keys, `NaN` and very deep nesting) |
| 404, 405 | `not_found`, `method_not_allowed` |
| 413 | `body_too_large` (1 MiB by default, checked while reading) |
| 415 | `unsupported_media_type` (only `application/json`) |
| 500 | `handler_error`, `invalid_output` |
| 504 | `timeout` |

- **A 504 is sent when the deadline passes**, and a result that arrives later is never returned or
  logged as a success. An async handler is cancelled once, at its next `await`; its cleanup runs
  on after the response.
- **A 504 does not stop a plain function.** Python cannot kill its thread: it runs on, its side
  effects still happen, and it holds a worker thread until it returns.
- **A handler that has not started by the deadline never starts,** whether it was waiting for a
  free thread or for the event loop. The same holds for a cancelled call, and shutdown does not
  wait for either.
- **Code that blocks the event loop cannot be timed out while it blocks.** An async handler that
  never awaits holds up every request, health included, and gets its 504 only after it returns.
- **There is no authentication unless the `App` asks for a token.** The server listens on
  `127.0.0.1` unless `--host` says otherwise. Do not expose an unprotected one to a network.
  With `App(..., http_token_env="NAME")`, `POST /invoke` needs `Authorization: Bearer <value of
  NAME>` and answers 401 otherwise, before reading the body or calling the handler. The server
  does not start when `NAME` is unset or shorter than 16 characters. `GET /health` stays open.
  This is one shared token, not user accounts or rate limiting. Only `application/json` is accepted, but that is a
  content-type rule: it is not authentication, does not check the `Host` header and is no
  guarantee against requests from a browser.

### Shutting down

`app.shutdown()`, which the server and `kernvix run` call, first waits for this `App`'s handler
work that is still running, including work a client already got a 504 for, and then calls
`on_shutdown`. It waits for HTTP requests and for plain functions started by `ainvoke`, on the
same event loop. It does not track `invoke`, or async calls you await yourself.

There is no limit on that wait, because running the cleanup under a live handler is worse. If a
handler never returns, `on_shutdown` is never called, and with the CLI server Ctrl+C and
`SIGTERM` do not end the process. Only forced termination does (`SIGKILL`, ending the task, or
`docker stop` after its 10-second grace period), and it runs no cleanup. Give outbound calls
their own timeouts.

### Inside another application

```text
api.mount("/ai", app.asgi())  # FastAPI or Starlette, which you install yourself
```

A mounted application's lifespan is not run for it. The host must `await app.startup()` and
`await app.shutdown()` from its own if the `App` has hooks, or if work left after a 504 should be
waited for.

### Settings and logs

Arguments, then environment variables, then `kernvix.toml` in the current folder, then
defaults. `.env` files are never read. Only the value that wins is checked, so `--port` or
`App(http_timeout_s=)` makes a bad lower-priority value harmless. A mounted `app.asgi()` reads
only the timeout. A file that is not valid TOML, or has an unknown key, is always an error.

| Setting | Argument | Environment | `kernvix.toml` | Default |
|---|---|---|---|---|
| Port | `--port` | `PORT` | `port` | 8000 |
| HTTP timeout (seconds) | `App(http_timeout_s=)` | `KERNVIX_TIMEOUT_SECONDS` | `timeout_s` | 30 |
| Log level | | `KERNVIX_LOG_LEVEL` | `log_level` | `info` |
| Log format (`text`, `json`) | | `KERNVIX_LOG_FORMAT` | `log_format` | `text` |

`kernvix run` logs one line per call to stderr: run ID, app and version, outcome, latency,
and model and token counts when reported. Payloads, answers, exception messages and request lines
are not logged. Importing the SDK configures no logging, and `run` leaves an application's own
logging setup alone.

### In a container

From the repository root:

```console
kernvix doctor --target docker
docker build -f examples/procurement/Dockerfile -t kernvix-procurement .
docker run --rm -p 127.0.0.1:8000:8000 kernvix-procurement
```

The [Dockerfile](../examples/procurement/Dockerfile) builds the wheel, installs it with the
`serve` extra on slim Python 3.12 and runs as a non-root user. The root `.dockerignore` is an
allow list, so environment files and other local files never reach the build. Inside the
container the server binds `0.0.0.0`; `-p 127.0.0.1:...` keeps it reachable from your machine
only. `python .github/scripts/smoke_container.py kernvix-procurement` checks health and both
sample requests, then removes the container it started.

## Offline provider

```python
from kernvix.providers import FakeProvider, ModelRequest

provider = FakeProvider({"ping": "pong"}, default="I don't know.")
print(provider.generate(ModelRequest(prompt="ping")).text)
```

## Groq provider (optional, not yet run against Groq)

`GroqProvider(model=..., api_key=...)` is a second `Provider`. Choose it explicitly: there is no
default model and it reads no environment variable. It needs no extra package.

- One request per `generate`, never retried. `timeout_s` (30 by default) bounds it.
- Failures raise `ProviderError`, or `ProviderTimeout`, with `status` and, for HTTP 429,
  `retry_after_s`. The timeout limits connecting and each read and is checked between reads, so it
  is not a hard limit on the whole call. Messages never carry the key, the prompt or Groq's reply.
- Inside a run, the token counts Groq reports are recorded once. A count it omits, or a call
  that failed, leaves the totals unknown, even if a later call reports its counts. The one
  exception is HTTP 498, which Groq says it does not process. No cost is recorded.

Before using it, confirm in your own account that you are on the Free plan with no payment
method: see the [protected example](../examples/protected-qa/README.md).

## Deploying to Render (optional, not yet run against Render)

`kernvix deploy up MODULE:APP` prints what a deploy of the current commit would send, using
no network or account. **`--apply` is switched off** until a live acceptance run is approved; the
code behind it is tested with a stand-in only. `--out` writes a new file and never replaces one. The
[protected example](../examples/protected-qa/README.md) has the setup, the conditions and the
limits. The SDK never creates or resizes a service. `deploy rollback` and `deploy down` can act on
one named free service; see [Operate and recover](docs/operations.md). Their `--apply` is switched
off too.

## Develop

Install [uv](https://docs.astral.sh/uv/), then run from `sdk/`:

```console
uv sync
uv run pytest
uv run ruff check . ../examples ../.github/scripts
uv run ruff format --check . ../examples ../.github/scripts
uv run mypy
uv build --clear --no-create-gitignore
uv run python ../.github/scripts/smoke_wheel.py dist
uv run python ../.github/scripts/check_links.py
```

[Benchmarks](benchmarks/README.md) time offline evaluation on synthetic data, and
[the native gate](docs/native-gate.md) says what a Rust component would have to achieve.

The SDK is available under the [Apache License 2.0](LICENSE).
