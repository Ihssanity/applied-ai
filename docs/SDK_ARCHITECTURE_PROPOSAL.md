# SDK architecture proposal

Status: draft for review. No SDK code has been written.
Date: 2026-12-25. Branch: `feature/sdk-foundation` at `1e42846`.

Every requirement or choice below is marked where the difference matters:

- **[plan]** required by `plan.md`
- **[rec]** recommendation, needs your agreement
- **[later]** optional, after the first release

Contents: [1 Summary](#1-executive-summary) · [2 Audit](#2-existing-repository-audit) · [3 Scope](#3-product-scope) · [4 Decisions](#4-architectural-decisions-and-trade-offs) · [5 Tree](#5-proposed-directory-tree) · [6 Dependencies](#6-component-dependency-diagram) · [7 API](#7-public-python-api-design) · [8 Evaluator](#8-evaluation-engine-architecture) · [9 Runtime](#9-runtime-and-provider-architecture) · [10 CLI and deployment](#10-cli-and-deployment-architecture) · [11 Stack](#11-recommended-technology-stack) · [12 Testing and release](#12-testing-and-release-strategy) · [13 Course matrix](#13-course-dependency-matrix) · [14 Roadmap](#14-incremental-implementation-roadmap) · [15 Open decisions](#15-open-decisions-requiring-approval)

---

## 1. Executive summary

Build one pure-Python distribution with a **pure evaluator at its centre** and everything else around it.

- The evaluator is a function of files: cases + saved results (+ optional corpus inventory and human reviews) → report. It never imports the runtime, providers or deployment code, and never opens a network connection.
- The only mandatory dependency is **Pydantic**. The CLI uses `argparse`. The HTTP server (`uvicorn`) and the live model client (`anthropic`) are extras.
- The runtime is a thin wrapper around a plain function, plus a small ASGI app that any ASGI host can mount. No web framework.
- Deployment drives the `docker` and `gcloud` command-line tools. Cloud Run is the proposed first target.
- Requires Python 3.12+.

Three things must be settled before the schemas are frozen, because deterministic checks cannot work without them:

1. **Abstention is an explicit field** (`abstained: true/false`) reported by the evaluated system. The evaluator does not guess it from answer text.
2. **A wrong answer is only machine-detectable if the case says what to look for** (`must_include` / `must_not_include`). Everything else is human review.
3. **Evidence IDs are versioned document or chunk IDs** (`travel-policy@2026-03`), so an outdated document is a different ID from the current one.

---

## 2. Existing repository audit

### 2.1 What exists

| Path | State |
|---|---|
| `sdk/pyproject.toml` | setuptools build, `applied-ai` 0.0.0, `>=3.10`, no dependencies, Apache-2.0 |
| `sdk/src/applied_ai/__init__.py` | Docstring only |
| `examples/procurement/demo.py` | Two hard-coded requests; uses the SDK only to print its version |
| `.github/workflows/ci.yml` | Ubuntu, Python 3.12: install the SDK, run the demo |
| `.github/pull_request_template.md` | Change, acceptance criteria, blockers |
| `course/README.md` | Six-module outline |
| `LICENSE`, `sdk/LICENSE` | Identical Apache 2.0 texts |

Repository state: `origin` is `Ihssanity/applied-ai`, `upstream` is `AbdelrahmanEmad253/applied-ai`, and both `main` branches were at `1e42846` (0 ahead, 0 behind) when fetched. The latest listed CI run on `upstream` passed. I did not run the demo locally.

### 2.2 What is missing

All SDK functionality: schemas, evaluator, runtime, providers, CLI, deployment, tests, type checking, lint, artifact checks, developer docs. Also absent from the planned tree: `CODEOWNERS`, issue templates, `release.yml`, synthetic fixtures, `examples/standalone-eval/`. Several of these are scheduled for later weeks and are not defects.

### 2.3 Inconsistencies and gaps

| # | Finding | Proposed resolution |
|---|---|---|
| 1 | `pyproject.toml` and `sdk/README.md` say Python 3.10+; `plan.md` §5.1 and CI use 3.12. CI never tests 3.10. | `>=3.12` in both (§11.2). |
| 2 | The planned `ci.yml` covers tests and Markdown links; the current one does neither. | Milestone M0. |
| 3 | Week 1 asks for an "offline handler"; `demo.py` has no handler. | M0 defines the handler signature. |
| 4 | The input schema in §5.2 lists no expected citations or corpus inventory, yet the checks and seeded faults depend on both. | Both are in the schema below (§8.1). |
| 5 | Seeded fault 3 ("answer or citation is wrong") must be caught by a deterministic suite, but answer correctness is not generally deterministic. | Label-driven `answer_checks` (§8.2). |
| 6 | Correct abstention is required, but no field says whether the system abstained. | `abstained` field (§8.1). |
| 7 | Root `LICENSE` applies to `sdk/`; README says everything else retains copyright. So users **cannot legally reuse the example code**, including `standalone-eval`. | License `examples/` under Apache 2.0. Needs both owners. |
| 8 | "Held-out" cases in a public repository are not blind. | Treat as "not used while tuning", and say so in the docs. |
| 9 | Week 5 "workflow adapter" and §9 "SDK runtime provider" are undefined. | Ask (§15). |
| 10 | `plan.md` §10, in a public repository, says unnamed local Cycls projects supplied patterns. | SDK work uses public references only. Both owners should confirm that sentence is intended to be public. |
| 11 | No kickoff date is recorded, so "Week N" is not anchored. The scaffold commit (2026-12-22) suggests this is week 1 (inference). | Record the date in the decision log. |

### 2.4 Coupling and overengineering risks

| Risk | Guard |
|---|---|
| Procurement vocabulary entering the SDK | SDK tests use non-procurement fixtures. A second, unrelated example is required by [plan] §5.1. |
| Evaluator depending on the runtime | An import-boundary test (§12). |
| Plugin registries, entry points, a generic pipeline or agent abstraction | Not built. A `Protocol` per extension point is enough. |
| Adapters for Ragas/DeepEval, weighted composite scores, dashboards | [later] |
| Capacity: about 100–120 hours for the SDK owner across weeks 1–10 [plan] §1 | Protect M0–M2. Cut order if behind: human-review import, lifecycle hooks, async provider, tagged-revision rollout (§10.3). |
| Rust block finding nothing to speed up | Likely, for datasets of this size. See §11.4. |

---

## 3. Product scope

**First release [plan]:** local run, Docker, one cloud deploy, one live model adapter plus an offline fake, small runtime primitives, standalone RAG evaluator, `doctor` / `run` / `eval` / `deploy`.

**Out of scope [plan]:** hosted dashboards, billing, connector marketplace, multi-tenancy, durable orchestration, universal provisioning, integration catalogue.

**Also deferred [rec]:** model judge, claim-level metrics, embedding similarity, retrieval or vector-store components, agent loops, tool use, streaming, telemetry export, HTML reports, a plugin system.

**Stays in the application [plan]:** business rules, authorization, duplicate-effect prevention (shown in the example), approval decisions.

**Priority:** evaluator, then runtime, then deployment.

---

## 4. Architectural decisions and trade-offs

| ID | Decision [rec] | Why | Cost accepted |
|---|---|---|---|
| D1 | One distribution, optional extras | Simple to install, version and document | Module boundaries need a test to stay honest |
| D2 | Evaluator is pure and file-based; calling an app is a separate `capture` step | Works with any stack; scoring saved results is reproducible | Two steps for live apps |
| D3 | Pydantic only in core | Validates untrusted JSONL with precise errors; exports JSON Schema for non-Python producers | One compiled dependency (`pydantic-core`) |
| D4 | `argparse`, not Typer/Rich | Four commands; keeps the base install minimal | More boilerplate, plainer output |
| D5 | Own small ASGI app, not FastAPI | Two routes; mountable in FastAPI, Starlette and other ASGI hosts | We own body limits, error mapping and lifespan |
| D6 | Unknown fields are rejected in all schemas; free-form data goes in `metadata` | A typo such as `expected_evidnce` must not silently turn a check into "not applicable" | New fields need a schema version bump |
| D7 | Six explicit outcome states, never `NaN` | Missing data must not look like success (§8.3) | More verbose reports |
| D8 | No composite score | A single number hides a must-abstain failure behind good recall | Users read per-metric results |
| D9 | The runtime never retries a handler | Retrying can repeat side effects | Callers own retries |
| D10 | Shell out to `docker` and `gcloud` | No cloud libraries; users can run the same commands by hand | Needs the tools installed; `doctor` checks |
| D11 | Rust, if shipped, is a separate distribution (`applied-ai-native`) imported optionally | Switching the main package to maturin would affect every install and the pure-Python fallback | Two artifacts to release |

### 4.1 Reference implementations

Verified on 2026-12-25 from the linked public pages (default branches, not necessarily the latest release). "Lesson" is my recommendation.

| Project | Verified findings | Lesson |
|---|---|---|
| [Cycls](https://github.com/Cycls/cycls) | Decorators `function` → `app` → `agent`; `run` (local Docker), `run --remote`, `deploy` (to Cycls Cloud). Core dependencies include FastAPI, Docker and MCP ([pyproject](https://github.com/Cycls/cycls/blob/main/pyproject.toml)); `>=3.10`. | Keep the clear run/deploy split and the short path from function to service. Do not adopt a vendor platform or server/Docker libraries in core. Never copy secret files into images. |
| [Ragas](https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/) | [ID-based recall](https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/context_recall/) = reference IDs found / reference IDs; [ID-based precision](https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/context_precision/) = retrieved IDs in reference / retrieved IDs. Failed rows become `NaN` [by default](https://docs.ragas.io/en/stable/references/evaluate/). Mandatory dependencies include `openai`, `langchain`, `datasets` ([pyproject](https://github.com/explodinggradients/ragas/blob/main/pyproject.toml)). | Use the ID-based recall definition. Avoid `NaN` and a heavy core. |
| [RAGChecker](https://github.com/amazon-science/RAGChecker) | Input needs `gt_answer`, `response`, `retrieved_context`. Separate retriever and generator metrics built on claim extraction and checking by LLMs; also needs a spaCy model. Apache-2.0. ([paper](https://arxiv.org/abs/2408.08067)) | Keep the retriever-versus-generator split, using labels and IDs. Claim-level checking is [later]. |
| [DeepEval](https://deepeval.com/docs/evaluation-test-cases) | `LLMTestCase` separates `context` (ground truth) from `retrieval_context`. [Custom metrics](https://deepeval.com/docs/metrics-custom) implement `measure`, `a_measure`, `is_successful`. Telemetry to PostHog is [on by default](https://deepeval.com/docs/data-privacy). Mandatory dependencies include `openai`, `pytest`, `posthog`, `grpcio`. | Keep the custom-metric interface to one method. No telemetry. Do not require a test runner or provider. |
| [promptfoo](https://www.promptfoo.dev/docs/configuration/expected-outputs/) | Separates deterministic assertions (`contains`, `regex`) from model-assisted ones; supports weighted scores. | Label each metric as deterministic or judged. Skip weighting. |

---

## 5. Proposed directory tree

Follows [plan] §3. Files appear in the milestone that needs them.

```text
sdk/
├── pyproject.toml
├── README.md
├── src/applied_ai/
│   ├── __init__.py          # App, current_run (loaded lazily), __version__
│   ├── py.typed
│   ├── errors.py
│   ├── config.py
│   ├── cli.py               # argparse; imports subcommand code lazily
│   ├── runtime.py           # App, RunResult, run context
│   ├── _asgi.py             # HTTP adapter
│   ├── _logging.py
│   ├── providers/
│   │   ├── __init__.py      # Provider, ModelRequest, ModelResponse, FakeProvider
│   │   └── anthropic.py     # needs applied-ai[anthropic]
│   ├── evaluation/
│   │   ├── __init__.py      # public names only
│   │   ├── schema.py
│   │   ├── io.py
│   │   ├── metrics.py
│   │   ├── diagnostics.py
│   │   ├── runner.py
│   │   ├── compare.py
│   │   ├── gates.py
│   │   ├── capture.py
│   │   └── report.py
│   └── deployment/
│       ├── __init__.py      # Target protocol, DeploymentRecord
│       ├── docker.py
│       └── cloud_run.py
├── tests/{unit,integration}/
├── tests/fixtures/          # domain-neutral, includes the four seeded faults
└── native/                  # week 11 only
examples/standalone-eval/    # non-procurement
examples/procurement/        # shared, per plan.md
```

---

## 6. Component dependency diagram

```mermaid
flowchart TD
    CLI[cli] --> EVAL[evaluation]
    CLI --> RT[runtime + asgi]
    CLI --> DEP[deployment]
    CLI --> CFG[config]
    RT --> CFG
    RT --> ERR[errors]
    DEP --> CFG
    DEP --> ERR
    EVAL --> ERR
    EVAL --> PYD[(pydantic)]
    CFG --> PYD
    PROV[providers] --> ERR
    PROV --> RT
    PROV -. extra: anthropic .-> ANT[(anthropic SDK)]
    RT -. extra: serve .-> UVI[(uvicorn)]
    DEP -. subprocess .-> TOOLS[(docker, gcloud)]
    APP[your application] --> EVAL
    APP --> RT
    APP --> PROV
```

Rules, enforced by a test: `evaluation` imports only the standard library, Pydantic and `errors`. `runtime` does not import `providers` (providers only report usage to the run context). Nothing imports `examples/` or `course/`.

---

## 7. Public Python API design

**Public:** names in `__all__` of `applied_ai`, `applied_ai.evaluation`, `applied_ai.providers`, `applied_ai.errors`, plus the CLI, its exit codes, the file schemas and the environment variables. Everything else may change.

All examples below are **proposed and do not run yet**. The domain is deliberately generic.

### 7.1 Evaluate saved results

```python
from applied_ai.evaluation import Corpus, Dataset, ResultSet, evaluate

report = evaluate(
    Dataset.load("cases.jsonl"),
    ResultSet.load("baseline.jsonl"),
    corpus=Corpus.load("corpus.json"),   # optional
    k=5,
)
print(report.summary())
for failure in report.failures():
    print(failure.case_id, failure.diagnostics)
report.save("reports/baseline")          # report.json and report.md
```

### 7.2 Compare two versions

```python
from applied_ai.evaluation import compare

baseline = evaluate(dataset, ResultSet.load("baseline.jsonl"), k=5)
candidate = evaluate(dataset, ResultSet.load("candidate.jsonl"), k=5)
diff = compare(baseline, candidate)      # refuses mismatched dataset, k or metrics
print(diff.regressed)                    # [(case_id, metric), ...]
```

To create results from a function instead of writing the files yourself:

```python
from applied_ai.evaluation import Result, capture

def my_rag(query: str) -> Result:
    hits = search(query)
    text, cited, declined = generate(query, hits)
    return Result(
        answer=text,
        abstained=declined,
        retrieved=[{"id": h.doc_id, "rank": i} for i, h in enumerate(hits, 1)],
        citations=cited,
    )

capture(dataset, my_rag, system={"name": "my-rag", "version": "2"}).save("candidate.jsonl")
```

`capture` records latency and exceptions per case and accepts `case_ids` to rerun a subset; it never passes expected values to the function.

### 7.3 Custom metric

Justified because grounding and domain checks differ between applications.

```python
from applied_ai.evaluation import Case, Outcome, Result, evaluate

class MaxAnswerLength:
    name = "max_answer_length"
    version = "1"

    def score(self, case: Case, result: Result) -> Outcome:
        if result.answer is None:
            return Outcome.unknown("no answer recorded")
        return Outcome.from_bool(len(result.answer) <= 1200)

report = evaluate(dataset, results, extra_metrics=[MaxAnswerLength()])
```

An exception inside a metric becomes an `error` outcome for that case; the run continues.

### 7.4 Wrap a plain function

```python
from applied_ai import App

def triage(payload: dict) -> dict:
    return {"status": "ready" if payload.get("attachment") else "incomplete"}

app = App(triage, name="triage", version="0.1.0", http_timeout_s=30)
run = app.invoke({"attachment": None})
print(run.run_id, run.output, run.latency_ms)
```

`def` and `async def` handlers are both accepted (`invoke` / `ainvoke`). `http_timeout_s` applies only to HTTP requests; in-process calls are not timed out (§9.1).

### 7.5 Offline provider

```python
from applied_ai.providers import FakeProvider, ModelRequest

provider = FakeProvider(replies={"What is the limit?": "The limit is 40."}, default="I don't know.")
reply = provider.generate(ModelRequest(prompt="What is the limit?"))
```

No randomness, clock or network. The live adapter has the same method:

```python
from applied_ai.providers.anthropic import AnthropicProvider

provider = AnthropicProvider(model="claude-opus-5-5", timeout_s=60)
```

### 7.6 Run locally

```python
# service.py
app = App(triage, name="triage", version="0.1.0")
```

```console
$ applied-ai run service:app --port 8000
$ applied-ai run service:app --input request.json    # one call, no server
```

### 7.7 Deploy

```toml
# applied-ai.toml (no secrets)
[deploy]
target = "cloud-run"
service = "triage"
project = "my-project"
region = "europe-west1"
secrets = { ANTHROPIC_API_KEY = "anthropic-api-key:latest" }   # secret store references
```

```console
$ applied-ai doctor
$ applied-ai deploy up
$ applied-ai deploy rollback
$ applied-ai deploy down
```

The command line is the deployment interface; a Python deploy API is [later].

### 7.8 Integrate with an existing application

```python
from fastapi import FastAPI            # the host's dependency, not ours
from applied_ai import App

api = FastAPI()
ai = App(triage, name="triage", version="0.1.0")
api.mount("/ai", ai.asgi())

@api.post("/tickets")
def create_ticket(body: dict):
    return ai.invoke(body).output      # or call it in-process, no HTTP
```

### 7.9 Exceptions

`AppliedAIError` → `ConfigError` (names the setting), `SchemaError` (file, line, field), `ProviderError` → `ProviderTimeout`, `HandlerTimeout`, `DeploymentError`. Handler exceptions propagate unchanged from `invoke`.

### 7.10 Configuration

Precedence: arguments > environment > `applied-ai.toml` > defaults.

| Variable | Meaning |
|---|---|
| `APPLIED_AI_TIMEOUT_SECONDS` | HTTP request timeout |
| `APPLIED_AI_LOG_LEVEL`, `APPLIED_AI_LOG_FORMAT` | `text` or `json` |
| `APPLIED_AI_PROVIDER`, `APPLIED_AI_MODEL` | For apps that choose a provider from config |
| `ANTHROPIC_API_KEY` | Read by the Anthropic SDK; the SDK never logs or stores it |
| `PORT` | Set by the hosting platform |

No automatic `.env` loading: use the shell, `docker --env-file` or the platform. Validation errors must not echo values (Pydantic's `hide_input_in_errors`), and secrets are never printed by `doctor`.

### 7.11 Versioning and compatibility

SemVer, `0.x` while the API settles; breaking changes are allowed only in minor releases and noted in a changelog. File schemas carry their own integer `schema_version`, independent of the package. A release reads the current and previous schema version. The package version comes from one place (`pyproject.toml`).

---

## 8. Evaluation engine architecture

```mermaid
flowchart LR
    C[cases.jsonl] --> V[validate]
    R[results.jsonl] --> V
    I[corpus.json, optional] --> V
    H[reviews.jsonl, optional] --> V
    V --> M[metrics per case]
    M --> D[diagnostics]
    D --> REP[report.json + report.md]
    REP --> G[gates] --> X[exit code]
    REP --> CMP[compare]
```

### 8.1 Schemas, version 1

JSONL; the first line is a header.

**Dataset**

```json
{"kind": "dataset", "schema_version": 1, "dataset_id": "handbook", "dataset_version": "3"}
{"id": "q-001", "query": "How many leave days carry over?", "scenario": "outdated_document", "split": "dev",
 "expected": {"behavior": "answer", "evidence": ["leave@2026"], "citations": ["leave@2026"],
              "answer": "Five days.", "answer_checks": {"must_include": ["five"], "must_not_include": ["ten"]}},
 "notes": "An older version says ten."}
```

(Wrapped here for reading; each record is one line.)

- `behavior`: `answer` | `abstain` | null. Ambiguous cases that should go to a person are labelled `abstain`, with the distinction in `scenario`. See open decision O3.
- **null means unlabelled; an empty list means "none expected".**
- `split`: `dev` | `heldout`. Label corrections bump `dataset_version`.

**Results**

```json
{"kind": "results", "schema_version": 1, "system": {"name": "my-rag", "version": "1"}, "settings": {"top_k": 5}}
{"case_id": "q-001", "answer": "Ten days.", "abstained": false,
 "retrieved": [{"id": "leave@2024", "rank": 1, "score": 0.82}],
 "citations": ["leave@2024"], "latency_ms": 840, "usage": {"input_tokens": 900, "output_tokens": 30}}
```

Optional per record: `retrieved[].text`, `usage.cost_usd`, `error`, `run_id`, `metadata`. Ranks start at 1 and are unique within a record.

**Corpus inventory:** `{"schema_version": 1, "corpus_version": "2026-12-01", "ids": ["leave@2024", "leave@2026"]}`

**Reviews** (human judgments): `case_id`, `result_sha256`, `correctness`, `grounding` (`pass`/`fail`), `reviewer`, `note`. The hash covers the answer, citations, and retrieved IDs and text, so an old correctness or grounding judgment cannot apply after the answer or its evidence changes.

**Input validation:** duplicate IDs, unknown case IDs in results, duplicate ranks and unsupported versions are errors with file and line. A case with **no result** is allowed and counted as `error`, so dropping hard cases cannot improve a rate.

### 8.2 Deterministic metrics

Let `E` be expected evidence IDs, `Rk` the distinct retrieved IDs with rank ≤ k, `R` all retrieved IDs, `C*` expected citations, `C` actual citations.

| Metric | Definition | Passes when | Not applicable when |
|---|---|---|---|
| `evidence_recall@k` | `\|E ∩ Rk\| / \|E\|` | score = 1 | `E` null or empty |
| `expected_citations` | `\|C* ∩ C\| / \|C*\|` | score = 1 | `C*` null or empty |
| `citations_retrieved` | every ID in `C` is in `R` | true | `C` empty |
| `abstention` | `abstained == (behavior == "abstain")` | true | `behavior` null |
| `answer_checks` | all `must_include` present and no `must_not_include` present, after Unicode NFKC, case folding and whitespace collapsing | true | no checks on the case |

- Abstention failures are reported in two counts: **guessed** (should abstain, answered) and **over-abstained**.
- `answer_checks` is a label-driven string check. Reports call it that, **not** "correctness": it can miss a wrong answer that contains the right word, and reject a right paraphrase.
- `citations_retrieved` checks that a cited ID was retrieved, not that the text supports the claim.
- **Correctness** and **grounding** are separate report sections, `needs_review` until a matching human review exists.
- A model judge is [later]; if added it must record model and prompt version [plan].

### 8.3 Outcome states and aggregation

| State | Meaning |
|---|---|
| `pass` / `fail` | Evaluated |
| `not_applicable` | The case has no label for this metric |
| `unknown` | Labelled, but the result lacks the field (for example `abstained` is null) |
| `error` | Missing result, system error, or metric exception |
| `needs_review` | Needs a human |

Reports show counts of every state per metric and per scenario. **Applicable** means every state except `not_applicable`. `rate = pass / applicable`, shown beside its counts, so `error`, `unknown` and `needs_review` lower it. `min_pass_rate` uses this rate, and `max_failures` counts every applicable case that did not pass, so missing or crashed results cannot clear a gate. With 20–30 cases, no significance tests or intervals: counts and individual failures are the evidence.

### 8.4 Diagnostics

Rules apply per case, and per missing evidence ID, so several can fire. A missing result or a system error yields only `system_error`. The retrieval and generation rules run only when `retrieved` is recorded.

| Condition | Code | Hypothesis and next step |
|---|---|---|
| Expected ID not in the supplied inventory | `coverage_gap` | Not indexed, or the label has a typo. Check the ingestion log. |
| Expected ID in the inventory, not in `Rk` | `retrieval_miss` | Retrieval or filtering. Shows returned IDs and ranks, and notes if it appeared below k. |
| Expected ID not in `Rk`, **no inventory** | `retrieval_or_coverage` (undetermined) | Supply the inventory to separate the two. |
| `E` non-empty, `E ⊆ Rk`, and citations, answer checks or review fail, or over-abstained | `generation_or_citation` | Check context assembly and answer constraints. |
| `E` null or empty, and citations, answer checks or review fail (not an abstention case) | `answer_failure` (undetermined) | Retrieval was not assessed. Label the expected evidence to separate the causes. |
| Should abstain, `abstained = false` | `abstention_failure` | Guessing. Shows the answer; test the review path. |
| Labelled behaviour but `abstained = null`, or evidence expected but `retrieved` is null | `insufficient_data` | Record the missing field. |

Each diagnostic holds: code, certainty (`supported` / `undetermined`), observed facts, hypothesis, next experiment, and how to rerun the case. Rerunning takes two steps, because scoring saved results cannot show the effect of a change: regenerate that case (`capture(dataset, my_rag, system=..., case_ids=["q-001"])`, or the producer's own tooling), then `applied-ai eval run … --case q-001`. Wording is always "likely", never a proven cause.

**Coverage of the four seeded faults [plan] §5.2:**

| Seeded fault | Detected by | Needs from labels/inputs |
|---|---|---|
| Current policy absent from corpus | `coverage_gap` | Inventory, `E` |
| Indexed but not in top results | `retrieval_miss` | Inventory, `E` |
| Right source, wrong answer or citation | `generation_or_citation` | `C*` or `answer_checks` |
| Guess on unanswerable question | `abstention_failure` | `behavior`, `abstained` |

### 8.5 Comparison and gates

`compare` joins by case ID and requires the same dataset ID, version and content hash, evaluator version, metric versions and k. Otherwise it refuses with the reason. A different corpus inventory is allowed (it may be the change under test) and is noted. Output: per case and metric `regressed` (`pass` to `fail`, `unknown` or `error`), `improved` (any of those three to `pass`), `unchanged`, or `changed_state` (any other change, including to or from `needs_review`), with per-scenario counts. A candidate that crashes on a previously passing case is therefore a regression.

Gates are a small TOML file, agreed **before** looking at candidate results [plan]. Numbers here are placeholders:

```toml
[[gate]]
metric = "abstention"
split = "heldout"
expected_behavior = "abstain"
max_failures = 0            # plan: any unsupported answer blocks the release

[[gate]]
metric = "evidence_recall"
min_pass_rate = 0.80

[[gate]]
max_regressions = 0         # applies when a baseline is given
```

A gate that matches no cases **fails**.

### 8.6 Reproducibility and CI

`report.json` records schema version, dataset ID/version/SHA-256, results and inventory hashes, evaluator and metric versions, k, gate file hash and the producer's `settings`. Output is ordered by case ID; timestamps sit in one separate `run` block, so two runs on the same inputs are otherwise identical.

Scoring is reproducible. **Generating** results with a live model is not, so CI scores saved results.

Exit codes: `0` success, `1` a gate failed, `2` bad input or usage.

Reports contain queries and answers. Retrieved text is included only with an explicit flag.

---

## 9. Runtime and provider architecture

### 9.1 Runtime [rec]

| Concern | Behaviour |
|---|---|
| Handler | `def` or `async def`, one JSON-compatible argument, returns a JSON-compatible value |
| Response | `RunResult`: `run_id`, `output`, `latency_ms`, `usage` |
| Run context | `current_run()` via `contextvars`; providers add usage to it |
| Sync vs async | Over HTTP, `def` handlers run in a worker thread so they do not block the event loop |
| Lifecycle | Optional `on_startup` / `on_shutdown`, run by ASGI lifespan. A host that only mounts the sub-app must call them itself (Starlette does not run mounted apps' lifespan) |
| Timeouts | Enforced at the HTTP boundary (504). A thread running a sync handler **cannot be killed**, so its side effects may still happen; document this. `invoke()` does not enforce one; provider calls have their own |
| Retries | None in the runtime (D9) |
| Failures | HTTP errors return `{run_id, error: <category>}`; no tracebacks or exception text to clients |
| Logging | Standard `logging`; nothing configured on import; JSON format in `run`. Fields: run ID, app version, outcome, latency, model, token usage. Payloads and answers are not logged by default |
| Cost | Recorded only when a provider reports it. No built-in price table |
| HTTP | `POST /invoke`, `GET /health` (not `/healthz`: Cloud Run advises [avoiding paths ending in `z`](https://docs.cloud.google.com/run/docs/known-issues)). Health makes no model call. Request body size limit |
| Auth | None built in. Deploy private by default (§10.3) |

### 9.2 Providers

```python
class Provider(Protocol):
    def generate(self, request: ModelRequest) -> ModelResponse: ...
```

- `ModelRequest`: `prompt`, `system`, `max_tokens`. No sampling parameters, which not all models accept.
- `ModelResponse`: `text`, `model` (the one that actually served), `stop_reason`, `usage`.
- Async is a second method (`agenerate`) on the two shipped providers, added when an async consumer exists.
- Retrieval, tools, streaming and structured output are not in the interface. Applications needing them use the vendor SDK directly; the runtime does not require a `Provider`.

**First live adapter [rec]: Anthropic**, through the official [`anthropic`](https://pypi.org/project/anthropic/) SDK. Confirm at kickoff (O5). Adapter notes, from Anthropic's current API guidance, to re-verify at implementation:

- The model is explicit configuration; examples use `claude-opus-5-5`.
- The SDK already retries (default 2) and has a 10-minute default timeout. Set the timeout explicitly and add no second retry loop. Worst-case wall time is about timeout × 3.
- Check `stop_reason` before reading text: a refusal or `max_tokens` truncation is not a normal answer.
- Server-side fallback for refusals is the vendor's recommendation for this model; enable it and record the serving model, since it can differ from the requested one.

A second provider is required before advertising portability [plan].

---

## 10. CLI and deployment architecture

### 10.1 Commands

| Command | Purpose |
|---|---|
| `applied-ai doctor [--target docker\|cloud-run]` | Python version, config validity, extras, tools on PATH, login and permissions where checkable. Offline unless a target is given |
| `applied-ai run MODULE:APP [--port N \| --input FILE]` | Local server or single call |
| `applied-ai eval check CASES [RESULTS]` | Validate files |
| `applied-ai eval run CASES RESULTS [--corpus F] [--reviews F] [--k 5] [--gates F] [--baseline F] [--case ID] [--out DIR]` | Score |
| `applied-ai eval compare BASELINE_REPORT CANDIDATE_REPORT [--gates F]` | Compare saved reports |
| `applied-ai eval schema` | Print JSON Schema for producers in other languages |
| `applied-ai deploy up\|rollback\|down` | Deploy, revert, clean up |

`MODULE:APP` imports and executes user code, which is expected for local tools.

### 10.2 Local and Docker

`run` serves on `127.0.0.1` by default; containers bind `0.0.0.0` explicitly. A documented Dockerfile (owned by the user, not generated): slim Python 3.12 base, install the built wheel with `[serve]`, non-root user, `applied-ai run`. No secrets in the image; `.dockerignore` excludes `.env`.

### 10.3 Cloud adapter

**Proposed target: Google Cloud Run** (decision O4 depends on who owns the account and budget). Reasons: runs any container, scales to zero, revisions give rollback, and there is a [monthly free tier](https://cloud.google.com/run/pricing) (request-based: 180,000 vCPU-seconds, 360,000 GiB-seconds, 2 million requests; image storage is billed separately). Trade-offs: needs a billing account and several IAM roles. Alternatives: Fly.io, Render, AWS App Runner (not compared in detail).

`deploy up`:

1. Validate config, tools, login, project, enabled APIs and permissions where possible.
2. Build the image, tagged with the app version and commit; push to Artifact Registry; record the digest.
3. Deploy that digest with [`--no-traffic --tag`](https://docs.cloud.google.com/run/docs/rollouts-rollbacks-traffic-migration), private (no unauthenticated access).
4. Call `/health` on the tagged URL with an identity token.
5. Record the revision currently serving, move traffic, and check again. **If the check fails, restore that revision automatically.**
6. Append the outcome, success or failure, to `.applied-ai/deployments.jsonl` (ignored by git), then print URL and revision.

The first deploy of a new service has no previous revision and is expected to need a different path (verify during M4).

- **Rollback:** `update-traffic --to-revisions PREVIOUS=100`. Cloud Run [does not re-run health checks](https://docs.cloud.google.com/run/docs/rollouts-rollbacks-traffic-migration) on rollback, so the adapter does.
- **Cleanup:** delete the service and the images this tool pushed, after confirmation (`--yes` to skip). Never delete the project or repository.
- **Extensibility:** a `Target` protocol with `check`, `deploy`, `rollback`, `destroy`. Docker and Cloud Run implement it. No registry.

---

## 11. Recommended technology stack

### 11.1 Dependencies

| Candidate | Placement | Why / is stdlib enough? | Alternative and trade-off | Recommendation |
|---|---|---|---|---|
| Python 3.12+ | requirement | §11.2 | 3.11 widens reach | **Adopt** |
| Pydantic v2 | **core** | Stdlib dataclasses give no validation or JSON Schema | msgspec (smaller audience); hand-written checks (error-prone) | **Adopt**, `>=2.9,<3` (verify floor in M0) |
| Typer | — | `argparse` is enough. Typer [0.29.5](https://pypi.org/project/typer/) requires Python 3.11+ and installs Rich and others | Typer gives nicer help with less code | **Reject** |
| Rich | — | Markdown reports and plain text suffice | Prettier tables | **Reject** |
| HTTPX | — | `urllib` covers health checks. The Anthropic SDK now depends on [`httpx2`](https://pypi.org/project/httpx2/), a maintained continuation of HTTPX | — | **Not a direct dependency** |
| FastAPI | dev only | Only to test mounting | Starlette in extra | **Not a runtime dependency** |
| Uvicorn | extra `serve` | `http.server` is not suited to production | Hypercorn, Granian | **Adopt** |
| anthropic | extra `anthropic` | Official client: auth, retries, types | Raw HTTP | **Adopt** |
| pytest | dev | `unittest` works but is wordier | — | **Adopt** |
| Ruff | dev | Lint and format in one | flake8 + black | **Adopt** |
| mypy (strict) | dev | Installs with pip, has a Pydantic plugin | Pyright: fast and strong, but needs a Node runtime | **mypy** |
| uv | contributor tool | Fast, locks dev environment | pip + venv | **Adopt for dev**; users need only pip |
| Build backend | build | Current setuptools works | [`uv_build`](https://docs.astral.sh/uv/concepts/build-backend/) is pure-Python only; hatchling | **Keep setuptools** |
| Docker | external tool | Required [plan] | Podman [later] | **Adopt** |
| GitHub Actions | CI | Already in use | — | **Keep** |
| Rust, PyO3, maturin | week 11 | §11.4 | — | **Prototype only** |

Target install: `pip install applied-ai` (evaluator, runtime, CLI), `applied-ai[serve]`, `applied-ai[anthropic]`. No `all` extra until someone asks.

### 11.2 Python 3.10 versus 3.12

- The metadata says `>=3.10`; the plan says 3.12; CI tests only 3.12. So 3.10 support is currently claimed but unverified, which [plan] §5 does not allow ("supported Python/platform support matches the checks performed").
- Python 3.10 [reached end of life in October 2026](https://devguide.python.org/versions/). 3.11 and 3.12 are security-fix only; 3.13 likewise; 3.14 and 3.15 receive bug fixes.
- **Recommend `>=3.12`**, tested on 3.12, 3.13 and 3.14. Add 3.11 only if a real user needs it. Add 3.15 once CI passes on it.

### 11.3 Package name

`applied-ai`, `appliedai` and `applied-ai-sdk` returned "not found" on PyPI on 2026-12-25. That does not guarantee PyPI will accept a registration, and the name is generic. Confirm before publishing [plan] §3.

### 11.4 Rust

Scoring tens of cases is dominated by file parsing and Python object work, so I expect no hot spot that meets the plan's gate (2× component, 10% end-to-end). Plan for the outcome the plan already allows: a small parity-tested prototype (text normalisation for `answer_checks` over a large synthetic batch), a recorded benchmark, and probably "defer". Keeping it a separate distribution (D11) means no effect on the main package. Nothing is created before week 11.

---

## 12. Testing and release strategy

| Layer | Content |
|---|---|
| Unit | Each metric with hand-computed values and edge cases (empty vs null, duplicates, ranks, unicode), schema errors, gate logic, config redaction |
| Evaluator acceptance | Domain-neutral golden fixtures: clean baseline plus the **four seeded faults**; each must produce its diagnostic and fail its gate. Golden `report.json` comparison |
| Integration | CLI subprocess tests and exit codes; ASGI app driven in process; mount in FastAPI; `docker` and `gcloud` calls faked |
| Boundaries | Importing `applied_ai.evaluation` loads no runtime, provider, server or deployment module; base install works without extras |
| Offline | A test fixture blocks sockets for the whole default suite (allowing loopback where needed) |
| Live, opt-in | Real provider and real cloud smoke tests, run manually with a budget; never on pull requests |
| Cross-platform | Ubuntu and Windows on 3.12–3.14. Claim macOS only once exercised [plan] |

Windows specifics: explicit UTF-8 on every file, `pathlib`, resolve `gcloud.cmd` with `shutil.which`, never `shell=True`.

**CI:** ruff, mypy, pytest matrix, build wheel and sdist, check their contents (licence and `py.typed` present; no tests, examples or course files in the wheel), install the **wheel** in a fresh environment and run the quickstart, run the offline examples, check Markdown links. Docker build job from M3.

**Release:** `release.yml` builds from an approved tag [plan]; the same artifacts are tested and published. PyPI publishing (trusted publishing) only after name and release access are agreed. Both owners sign off per [plan] §8.

**Status language** in docs: implemented, tested with fakes, verified live, or supported. Only the last two may describe a provider or target.

**Docs:** `sdk/README.md` (install, quickstart), then `sdk/docs/` pages for evaluation schema and metrics, runtime, providers, deployment and rollback. The evaluation page lists what each metric cannot detect.

---

## 13. Course dependency matrix

A = independent now. B = needs a shared decision. C = needs course materials. D = after first release.

| Component | Class | Notes |
|---|---|---|
| Packaging, tooling, CI, errors, config | A | |
| Loader, validation, metric engine, outcome states | A | |
| Diagnostics, comparison, reports, gates mechanism | A | Seeded faults on neutral fixtures |
| `standalone-eval` example | A | |
| Runtime, ASGI, fake provider, `run`, `doctor` | A | |
| Dataset and results schema v1 (final) | B | Build as draft; freeze after the ID and abstention decisions |
| Handler signature (used by lesson 6) | B | |
| CLI names and output, logs a lesson shows | B | [plan] §3 change rule |
| Cloud target and budget; live provider | B | Docker and fake provider proceed meanwhile |
| Gate thresholds, label ownership, held-out set | B | Mechanism is A |
| Licence for `examples/` | B | |
| 20–30 labelled procurement cases, documents, inventory | C | Jointly authored [plan] |
| Procurement app, baseline and candidate captures | C | |
| Demonstration that release thresholds are met | C | |
| Model judge, claim-level metrics, other targets, dashboards, orchestration | D | |

**Minimum needed from your teammate (by end of week 2):**

1. How documents are identified: document or chunk, and how versions appear in the ID.
2. Whether "abstain" and "send to a human" are the same outcome for the course.
3. Three example cases (normal, missing evidence, unanswerable) with any made-up text.
4. Agreement on the cloud target, account, budget and live provider.
5. Who labels, who corrects labels, and the date thresholds get fixed.

None of these blocks M0–M2; draft schemas and neutral fixtures cover the gap.

---

## 14. Incremental implementation roadmap

Weeks follow [plan] §6. **Definition of done for every milestone:** tests pass on the CI matrix, lint and types clean, public names documented, the built wheel tested, reviewed by the other owner with each criterion marked pass/fail/blocked.

### M0 — Foundation and contracts (week 2)

| | |
|---|---|
| Objective | A typed, tested package and agreed draft contracts |
| Scope | Python floor, tooling, CI matrix and link check, errors, schema v1 models, loader, `eval check` and `eval schema`; handler signature written down; minimal `FakeProvider`; procurement demo rewritten as a plain handler that runs a first draft case |
| Depends on | Nothing to start; O1–O3 to freeze the schema |
| Files | `sdk/pyproject.toml`, `errors.py`, `evaluation/{schema,io}.py`, `providers/__init__.py`, `cli.py`, `.github/workflows/ci.yml`, `sdk/tests/`, `examples/procurement/` |
| Public APIs | `Dataset`, `ResultSet`, `Corpus`, `Case`, `Result`, `SchemaError`, `FakeProvider`, `ModelRequest`, `ModelResponse` |
| Tests | Valid and invalid files with line numbers; import boundary; offline guard; wheel install |
| Acceptance | A bad file names file, line and field, exit 2; clean install needs only Pydantic; both owners run the first case on the same input [plan] week 2 |
| Excludes | Metrics, server, live provider |

### M1 — Standalone evaluator (week 3)

| | |
|---|---|
| Objective | Score saved results from any application |
| Scope | Five metrics, outcome states, runner, per-scenario summary, `report.json` and `report.md`, `eval run`, `capture`, custom metrics, neutral example, first procurement baseline captured from draft cases [plan] week 3 |
| Depends on | M0 |
| Files | `evaluation/{metrics,runner,report,capture}.py`, `cli.py`, `examples/standalone-eval/`, `examples/procurement/{baseline,evals}/` |
| Public APIs | `evaluate`, `Report`, `Metric`, `Outcome`, `capture` |
| Tests | Hand-computed metric values; missing results and labels; golden report; determinism |
| Acceptance | A non-procurement app is evaluated with no runtime or network |
| Excludes | Diagnostics, comparison, gates, model judge |

### M2 — Diagnostics, comparison, gates (week 4)

| | |
|---|---|
| Objective | Explain failures and block regressions |
| Scope | Diagnostic rules, `eval compare`, gate file, `--case`, review import |
| Depends on | M1; thresholds (O6) for the reference example only |
| Files | `evaluation/{diagnostics,compare,gates}.py` |
| Public APIs | `compare`, `Comparison`, `Diagnostic` |
| Tests | Four seeded faults; undetermined paths; mismatched-run refusal; stale review; empty gate |
| Acceptance | **All four faults surface with evidence**; exit codes correct; teammate traces each finding to an input [plan] week 4 |
| Excludes | Significance statistics, HTML |

### M3 — Runtime and container (week 5)

| | |
|---|---|
| Objective | The same function runs in process, locally and in Docker |
| Scope | `App`, run context, ASGI, logging, config, `run`, `doctor`, Docker target, procurement workflow adapter, a second non-procurement `App` example [plan] §5.1 |
| Depends on | M0; handler signature agreed |
| Files | `runtime.py`, `_asgi.py`, `_logging.py`, `config.py`, `deployment/{__init__,docker}.py`, Dockerfile, `examples/procurement/app/`, `examples/standalone-eval/` |
| Public APIs | `App`, `RunResult`, `current_run`, `ConfigError`, `HandlerTimeout` |
| Tests | Sync and async; timeout; error mapping; no secrets in logs; mount test; container health |
| Acceptance | The same input gives the same output offline and in a container |
| Excludes | Cloud, auth, streaming |

### M4 — Live provider and cloud deploy (week 6, private alpha)

| | |
|---|---|
| Objective | One real model call and one real deployment |
| Scope | Anthropic adapter; Cloud Run `deploy up`; health and version output |
| Depends on | M3; O4, O5 and account access |
| Files | `providers/anthropic.py`, `deployment/cloud_run.py` |
| Public APIs | `AnthropicProvider`, `ProviderError`, `ProviderTimeout`, `DeploymentError`, `DeploymentRecord` |
| Tests | Faked SDK and `gcloud` in CI; manual live smoke with saved evidence |
| Acceptance | A second person deploys from the instructions and uses the URL; no secret in image, log or output |
| Excludes | Second cloud, infrastructure provisioning |

### M5 — Operate and recover (week 7)

| | |
|---|---|
| Objective | Failures are traceable and reversible |
| Scope | Usage logging, `deploy rollback` and `down`, failure documentation, duplicate-event example |
| Depends on | M4; procurement app for the duplicate-event rehearsal |
| Files | `deployment/cloud_run.py`, `runtime.py`, `sdk/docs/`, `examples/procurement/` |
| Public APIs | CLI subcommands only |
| Tests | Provider timeout; duplicate event; live rollback and cleanup, recorded |
| Acceptance | Prior revision answers after rollback; cleanup leaves no service behind |
| Excludes | Idempotency framework, alerting |

### M6 — Independent use and release candidate (weeks 8–9)

| | |
|---|---|
| Objective | Someone else succeeds from the docs |
| Scope | Fix install and adapter friction; finish docs; `release.yml`; candidate artifact |
| Depends on | M1–M5; an outside tester |
| Files | `sdk/docs/`, `sdk/README.md`, `.github/workflows/release.yml` |
| Public APIs | None new |
| Tests | Clean install of the candidate on Windows and Linux |
| Acceptance | [plan] §5 checklist rehearsed and recorded |
| Excludes | New features |

### M7 — Freeze and baseline (week 10)

| | |
|---|---|
| Objective | Fixed scope and a measured Python baseline |
| Scope | API freeze, supported-combinations table, profiling, choice of Rust candidate |
| Depends on | M6 |
| Files | `sdk/benchmarks/`, docs |
| Public APIs | None new |
| Tests | Full regression |
| Acceptance | Benchmark is reproducible; threshold for shipping native code is written down first |
| Excludes | Any Rust code |

### Protected block (weeks 11–12)

Regression fixes, the Rust prototype and benchmark, cross-platform checks, rebuilt artifacts, deployment and rollback re-verification, sign-off. **No new features and no carried-over milestone work**; slipped features are cut instead [plan] §1, §7.

---

## 15. Open decisions requiring approval

| ID | Decision | Recommendation | Needed by |
|---|---|---|---|
| O1 | Evidence ID granularity and versioning | Opaque string, version inside the ID, one level per dataset | M0 freeze |
| O2 | How abstention is reported | Explicit `abstained` field | M0 freeze |
| O3 | Is "escalate to a human" distinct from abstaining? | Same for v1; separate by `scenario` | M0 freeze |
| O4 | Cloud target, account, budget, cleanup owner | Cloud Run | Week 4 |
| O5 | First live provider | Anthropic | Week 4 |
| O6 | Thresholds and who fixes them | Set before any candidate run | Week 2 [plan] |
| O7 | Python floor | `>=3.12` | M0 |
| O8 | Minimal dependencies (no Typer, Rich, FastAPI) | Approve | M0 |
| O9 | Label-driven `answer_checks` | Approve, with limits documented | M0 |
| O10 | Licence for `examples/` | Apache 2.0 | Before others reuse it |
| O11 | Distribution and import name | Keep `applied-ai` / `applied_ai` for now | Before publishing |
| O12 | Meaning of "workflow adapter" and "SDK runtime provider" | "Adapter" = the example calling `App`; "provider" = the live model | Week 4 |

### Not verified

- Uvicorn, pytest, Ruff and Rich versions; the Pydantic version floor.
- Cloud Run first-deploy behaviour, required IAM roles and delete commands.
- The maturin project layout page (fetch timed out).
- Whether RAGChecker is still actively maintained.
- Anthropic adapter details against the live API.
