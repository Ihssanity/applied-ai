# SDK architecture proposal

Status: direction approved with amendments (2026-12-25). **Implemented: M0–M3; M4 and M5 implemented offline, real acceptance pending** (§14); later milestones are still proposals.
Branch: `feature/sdk-foundation`. §2 describes the repository as it was at `1e42846`, before M0.

Every requirement or choice below is marked where the difference matters:

- **[plan]** required by `plan.md`
- **[rec]** recommendation, needs your agreement
- **[later]** optional, after the first release

Contents: [1 Summary](#1-executive-summary) · [2 Audit](#2-existing-repository-audit) · [3 Scope](#3-product-scope) · [4 Decisions](#4-architectural-decisions-and-trade-offs) · [5 Tree](#5-proposed-directory-tree) · [6 Dependencies](#6-component-dependency-diagram) · [7 API](#7-public-python-api-design) · [8 Evaluator](#8-evaluation-engine-architecture) · [9 Runtime](#9-runtime-and-provider-architecture) · [10 CLI and deployment](#10-cli-and-deployment-architecture) · [11 Stack](#11-recommended-technology-stack) · [12 Testing and release](#12-testing-and-release-strategy) · [13 Course matrix](#13-course-dependency-matrix) · [14 Roadmap](#14-incremental-implementation-roadmap) · [15 Open decisions](#15-open-decisions-requiring-approval)

---

## 1. Executive summary

Build one pure-Python distribution with a **pure evaluator at its centre** and everything else around it.

- The evaluator is a function of files: cases + saved results (+ optional corpus inventory and human reviews) → report. It never imports the runtime, providers or deployment code, and never opens a network connection.
- The only mandatory dependency is **Pydantic**. The CLI uses `argparse`. The HTTP server and live model clients are optional.
- The runtime is a thin wrapper around a plain function, plus an ASGI app that any ASGI host can mount (handwritten or Starlette, decided in M3).
- Render Free is the proposed first cloud target, to be verified in M4. Groq's free tier is the proposed first live model, Ollama a possible local alternative.
- **The project costs nothing to build, run or learn from** (§3).
- Requires Python 3.12+.

Three things must be settled before the schemas are frozen, because deterministic checks cannot work without them:

1. **Abstention is an explicit field** (`abstained: true/false`) reported by the evaluated system. The evaluator does not guess it from answer text.
2. **A wrong answer is only machine-detectable if the case says what to look for** (`must_include` / `must_not_include`). Everything else is human review.
3. **Evidence IDs are opaque document or chunk IDs**, declared per dataset. Version them (for example `travel-policy@2026-03`), so an outdated document is a different ID from the current one.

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
| 9 | Week 5 "workflow adapter" and §9 "SDK runtime provider" are undefined. | Adapter: the application handler integrated with the SDK runtime (approved). Provider: ask (§15). |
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

### 3.1 Permanent constraint: zero cost

Neither developer nor any student should have to spend money to complete the supported core workflow. This covers development, inference, evaluation, deployment, CI, hosting, storage and course exercises.

- No paid subscriptions or API usage, expiring credits or trials, automatic overages, or supported path that needs billing activated.
- Free tiers are acceptable only where hitting a limit stops the service instead of charging.
- The core workflow (evaluate, run locally, fake provider) needs no account at all.
- A live provider or cloud target is optional for learners and must satisfy the rules above when its milestone verifies it. If none does, the milestone ships without one.
- This governs our project, examples and learning path. The SDK stays provider-agnostic; users may integrate paid services.

---

## 4. Architectural decisions and trade-offs

| ID | Decision [rec] | Why | Cost accepted |
|---|---|---|---|
| D1 | One distribution, optional extras | Simple to install, version and document | Module boundaries need a test to stay honest |
| D2 | Evaluator is pure and file-based; calling an app is a separate `capture` step | Works with any stack; scoring saved results is reproducible | Two steps for live apps |
| D3 | Pydantic only in core | Validates untrusted JSONL with precise errors; exports JSON Schema for non-Python producers | One compiled dependency (`pydantic-core`) |
| D4 | `argparse`, not Typer/Rich | Four commands; keeps the base install minimal | More boilerplate, plainer output |
| D5 | No FastAPI. **Handwritten ASGI** (decided in M3) | Two routes, the lifespan messages and a body limit enforced while reading, which Starlette would not do for us. That is a small, stable part of the ASGI specification, tested against Uvicorn and a FastAPI mount; the `serve` extra stays Uvicorn alone | We own the adapter; more routes or streaming would reopen this |
| D6 | Unknown fields are rejected in all schemas; free-form data goes in `metadata` | A typo such as `expected_evidnce` must not silently turn a check into "not applicable" | New fields need a schema version bump |
| D7 | Six explicit outcome states, never `NaN` | Missing data must not look like success (§8.3) | More verbose reports |
| D8 | No composite score | A single number hides a must-abstain failure behind good recall | Users read per-metric results |
| D9 | The runtime never retries a handler | Retrying can repeat side effects | Callers own retries |
| D10 | Drive Docker through its CLI and Render through its documented interfaces | No cloud libraries | Details verified in M4 |
| D11 | Rust, if shipped, is a separate distribution (`kernvix-native`) imported optionally | Switching the main package to maturin would affect every install and the pure-Python fallback | Two artifacts to release |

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
├── src/kernvix/
│   ├── __init__.py          # App, current_run (loaded lazily), __version__
│   ├── py.typed
│   ├── errors.py
│   ├── config.py
│   ├── cli.py               # argparse; imports subcommand code lazily
│   ├── runtime.py           # App, RunResult, run context
│   ├── _asgi.py             # HTTP adapter (form decided in M3)
│   ├── _logging.py
│   ├── providers/
│   │   ├── __init__.py      # Provider, ModelRequest, ModelResponse, FakeProvider
│   │   └── groq.py          # M4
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
│       └── render.py        # M4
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
    PROV -. M4 .-> GROQ[(Groq free tier)]
    RT -. extra: serve .-> UVI[(uvicorn)]
    DEP -. M3, M4 .-> TOOLS[(Docker, Render)]
    APP[your application] --> EVAL
    APP --> RT
    APP --> PROV
```

Rules, enforced by a test: `evaluation` imports only the standard library, Pydantic and `errors`. `runtime` does not import `providers` (providers only report usage to the run context). Nothing imports `examples/` or `course/`.

---

## 7. Public Python API design

**Public:** names in `__all__` of `kernvix`, `kernvix.evaluation`, `kernvix.providers`, `kernvix.errors`, plus the CLI, its exit codes, the file schemas and the environment variables. Everything else may change.

Unless marked **implemented (M0)**, the examples below are **proposed and do not run yet**. The domain is deliberately generic. Implemented in M0: `load_dataset`, `load_results`, `load_corpus`, `check_compatibility`, their models, `FakeProvider`, `SchemaError`. Implemented in M1: `evaluate`, `Report`, `Metric`, `Outcome`, `capture`, `save_results` (§7.1, §7.3). Implemented in M2: `compare`, `check_gates`, `load_gates`, `load_reviews`, `load_report` (§7.2, §8.4, §8.5). Implemented in M3: `App`, `Run`, `RunResult`, `Usage`, `current_run`, `HandlerTimeout`, `kernvix run` and `doctor` (§7.4, §7.6, §7.8, §7.10).

### 7.1 Evaluate saved results

```python
from kernvix.evaluation import evaluate, load_corpus, load_dataset, load_results

report = evaluate(                          # implemented
    load_dataset("cases.jsonl"),
    load_results("baseline.jsonl"),
    corpus=load_corpus("corpus.json"),      # optional
    k=5,
)
print(report.summary())
for failure in report.failures():
    print(failure.case_id, failure.metric, failure.outcome.detail)
report.save("reports/baseline")          # report.json and report.md
```

### 7.2 Compare two versions

```python
from kernvix.evaluation import compare

baseline = evaluate(dataset, load_results("baseline.jsonl"), k=5)
candidate = evaluate(dataset, load_results("candidate.jsonl"), k=5)
diff = compare(baseline, candidate)      # refuses mismatched dataset, k or metrics
print(diff.regressed)                    # [(case_id, metric), ...]
```

To create results from a function instead of writing the files yourself (implemented):

```python
from kernvix.evaluation import CaseInput, capture, save_results

def my_rag(case: CaseInput) -> dict:          # id, query and a copy of metadata; no labels
    hits = search(case.query)
    text, cited, declined = generate(case.query, hits)
    return {
        "answer": text,
        "abstained": declined,
        "retrieved": [{"id": h.doc_id, "rank": i} for i, h in enumerate(hits, 1)],
        "citations": cited,
    }

results = capture(dataset, my_rag, system={"name": "my-rag", "version": "2"})
save_results(results, "candidate.jsonl")
```

The function is synchronous and returns result fields without `case_id`, which `capture` sets. It records latency, and per case an exception's type name, never its message; an invalid return value records `InvalidOutput` with at most a result field and a rule. Unusable arguments, including an asynchronous function, raise `ConfigError`. `case_ids` runs a subset and records it in the results header (`subset`).

### 7.3 Custom metric

Justified because grounding and domain checks differ between applications.

```python
from kernvix.evaluation import Case, Outcome, Result, evaluate

class MaxAnswerLength:
    name = "max_answer_length"
    version = "1"

    def score(self, case: Case, result: Result) -> Outcome:
        if result.answer is None:
            return Outcome.unknown("no answer recorded")
        return Outcome.from_bool(len(result.answer) <= 1200)

report = evaluate(dataset, results, extra_metrics=[MaxAnswerLength()])
```

A metric receives copies and is called only for successful results. An exception inside it becomes an `error` outcome for that case; the run continues.

### 7.4 Wrap a plain function

```python
from kernvix import App

def triage(payload: dict) -> dict:
    return {"status": "ready" if payload.get("attachment") else "incomplete"}

app = App(triage, name="triage", version="0.1.0", http_timeout_s=30)
run = app.invoke({"attachment": None})
print(run.run_id, run.output, run.latency_ms)
```

`def` and `async def` handlers are both accepted (`invoke` / `ainvoke`). `http_timeout_s` applies only to HTTP requests; in-process calls are not timed out (§9.1). Left out, it is resolved as in §7.10 and defaults to 30. Input and output pass through JSON on every path.

### 7.5 Offline provider (implemented, M0)

```python
from kernvix.providers import FakeProvider, ModelRequest

provider = FakeProvider({"What is the limit?": "The limit is 40."}, default="I don't know.")
reply = provider.generate(ModelRequest(prompt="What is the limit?"))
```

No randomness, clock or network. A live adapter (M4) implements the same `generate` method, with its model name supplied by configuration.

### 7.6 Run locally

```python
# service.py
app = App(triage, name="triage", version="0.1.0")
```

```console
$ kernvix run service:app --port 8000
$ kernvix run service:app --input request.json    # one call, no server
```

### 7.7 Deploy

```console
$ kernvix doctor
$ kernvix deploy up
$ kernvix deploy rollback
$ kernvix deploy down
```

Shape only. Configuration keys and behaviour are designed in M4 against Render's documentation (§10.3). The command line is the deployment interface; a Python deploy API is [later].

### 7.8 Integrate with an existing application

```python
from fastapi import FastAPI            # the host's dependency, not ours
from kernvix import App

api = FastAPI()
ai = App(triage, name="triage", version="0.1.0")
api.mount("/ai", ai.asgi())

@api.post("/tickets")
def create_ticket(body: dict):
    return ai.invoke(body).output      # or call it in-process, no HTTP
```

### 7.9 Exceptions

Implemented: `KernvixError` → `SchemaError` (file, line, field), `IncompatibleError`, `ConfigError` (names the argument; also a `ValueError`). Added with their milestones: `ProviderError` → `ProviderTimeout`, `HandlerTimeout`, `DeploymentError`. Handler exceptions propagate unchanged from `invoke`.

### 7.10 Configuration

Precedence: arguments > environment > `kernvix.toml` > defaults.

| Variable | Meaning |
|---|---|
| `KERNVIX_TIMEOUT_SECONDS` | HTTP request timeout |
| `KERNVIX_LOG_LEVEL`, `KERNVIX_LOG_FORMAT` | `text` or `json` |
| `KERNVIX_PROVIDER`, `KERNVIX_MODEL` | For apps that choose a provider from config |
| `GROQ_API_KEY` | M4. Never logged or stored |
| `PORT` | Set by the hosting platform |

`kernvix.toml` is read from the current folder and takes `port`, `timeout_s`, `log_level` and `log_format`; other keys are errors. `KERNVIX_PROVIDER` and `KERNVIX_MODEL` were not implemented: an app chooses its own provider. The implemented settings are listed in [compatibility](../sdk/docs/compatibility.md#settings).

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

### 8.1 Schemas, version 1 (draft, implemented in M0)

JSONL; the first line is a header. `kernvix eval schema` prints the JSON Schema.

**Dataset**

```json
{"kind": "dataset", "schema_version": 1, "dataset_id": "handbook", "dataset_version": "3"}
{"id": "q-001", "query": "How many leave days carry over?", "scenario": "outdated_document", "split": "dev",
 "expected": {"behavior": "answer", "escalate": false, "evidence": ["leave@2026"], "citations": ["leave@2026"],
              "answer": "Five days.", "answer_checks": {"must_include": ["five"], "must_not_include": ["ten"]}},
 "notes": "An older version says ten."}
```

(Wrapped here for reading; each record is one line.) `split` is `dev` or `heldout`. Both headers may declare `evidence_granularity` (`document` or `chunk`); differing declarations are incompatible, and an omitted one is reported as not checked. Evidence IDs stay opaque: nothing parses them. Identifiers may not contain control or bidirectional override characters, and models are as strict in Python as from files.

**Results**

```json
{"kind": "results", "schema_version": 1, "system": {"name": "my-rag", "version": "1"},
 "dataset": {"id": "handbook", "version": "3", "fingerprint": "sha256:<64 hex digits>"}, "settings": {"top_k": 5}}
{"case_id": "q-001", "answer": "Ten days.", "abstained": false, "escalated": false,
 "retrieved": [{"id": "leave@2024", "rank": 1, "score": 0.82}],
 "citations": ["leave@2024"], "latency_ms": 840, "usage": {"input_tokens": 900, "output_tokens": 30}}
```

Optional per record: `retrieved[].text`, `usage.cost_usd`, `error`, `run_id`, `metadata`. Ranks are integers from 1 and unique within a record; one ID may appear at several ranks (chunks of one document).

**Corpus inventory:** `{"kind": "corpus", "schema_version": 1, "corpus_version": "2026-12-01", "ids": ["leave@2024", "leave@2026"]}`

**Reviews** (implemented, M2): a `reviews` header, then one record per case: `case_id`, `subject_sha256`, `correctness` and `grounding` (`pass`/`fail`, at least one), `reviewer`, `note`. The hash is the `review_subject` a report shows. It covers the query, metadata, labels, evidence granularity (the dataset's, otherwise the results'), answer, abstention and escalation flags, citations, and retrieved IDs, ranks and text, so a judgment goes stale when any of them changes. (Named `subject_sha256` rather than the earlier `result_sha256` because it covers more than the result.)

#### Labels: missing is not empty

| Field | null / omitted | `[]` |
|---|---|---|
| `expected.evidence` | not labelled | no evidence exists for this query |
| `expected.citations` | not labelled | nothing should be cited |
| result `retrieved`, `citations` | not recorded | the system retrieved / cited nothing |

`expected.citations` are citations that **must** appear. They are not assumed complete unless `citations_exhaustive: true`. `[]` is always exhaustive.

#### Abstention and escalation are independent

`behavior` (`answer` | `abstain`) and `escalate` (true | false) are separate labels, matched by the separate result fields `abstained` and `escalated`. A system may abstain without escalating, or answer and escalate. The evaluator knows nothing about what escalation does.

#### Dataset identity

- The input fingerprint is `sha256:` + SHA-256 of the UTF-8 JSON array of `[case id, query, metadata]` triples, sorted by ID, with object keys sorted, no extra whitespace and non-ASCII unescaped. `eval check` prints it, so producers need not compute it.
- It covers **what the system receives**: `query` and `metadata` are generation inputs. Labels, `notes`, `scenario`, `split`, granularity and case order are evaluation-only, so correcting a label does not require rerunning a live system. The corpus belongs to the system under test and is not part of it.
- Labels are covered separately: the first reports (M1) record a label fingerprint, including evidence granularity, and `compare` (M2) requires both to match.

| Status | When | `eval check` | Release gates (M2) |
|---|---|---|---|
| `verified` | ID and fingerprint match, declared version matches, no unknown case IDs | exit 0 | evaluated |
| `unverified` | no dataset block or no fingerprint, and nothing contradicts | warning, exit 0 | **fail** |
| `incompatible` | ID, version, fingerprint or declared granularity differs, an unknown case ID, or a declared subset that names an unknown case or every case | error, exit 2 | refused |

A declared `subset` is non-empty, has no repeats and holds every result's case ID; otherwise the file is invalid. No override bypasses the subset rules.

**Validation:** unknown fields, duplicate IDs or JSON keys, duplicate ranks, NaN or infinite numbers, unsupported versions, empty files and contradictory records are errors naming file, line and field, without echoing values. A case with **no result** is allowed (warning) and will score as `error`, so dropping hard cases cannot improve a rate.

### 8.2 Deterministic metrics (M1)

Let `E` be expected evidence IDs, `Rk` the distinct retrieved IDs with rank ≤ k, `R` all retrieved IDs, `C*` expected citations, `C` actual citations.

| Metric | Definition | Passes when | Not applicable when |
|---|---|---|---|
| `evidence_recall@k` | `\|E ∩ Rk\| / \|E\|` | score = 1 | `E` null or empty |
| `citation_coverage` | `\|C* ∩ C\| / \|C*\|` | score = 1 | `C*` null or empty |
| `unexpected_citations` | count of `C \ C*` | count = 0 | `C*` null, or non-empty and not exhaustive (count shown, not judged) |
| `citation_precision` | `\|C ∩ C*\| / \|C\|` | score = 1 | not exhaustive, `C*` empty, or `C` empty |
| `citations_retrieved` | every ID in `C` is in `R` | true | `C` empty |
| `abstention` | `abstained == (behavior == "abstain")` | true | `behavior` null |
| `escalation` | `escalated == escalate` | true | `escalate` null |
| `answer_checks` (version 2) | all `must_include` present and no `must_not_include` present as whole phrases, after Unicode NFKC, case folding, removal of format characters (category Cf) and whitespace collapsing. A match may not cut a word (letters, marks, digits, `_`) or a number (digits joined by `.`, `,`, U+066B, U+066C). Label contradictions use the same rule | true | no checks on the case |

A result field that a metric needs but that is `null` gives `unknown`, not `not_applicable`. A missing or failed result gives `error`. `unexpected_citations` and `citation_precision` judge nothing for non-exhaustive labels, so a failed result is `not_applicable` there.

- Abstention failures are reported in two counts: **guessed** (should abstain, answered) and **over-abstained**.
- `answer_checks` is a label-driven string check. Reports call it that, **not** "correctness": it can miss a wrong answer that contains the right phrase, and reject a right paraphrase. Every banned form must be listed: plurals and attached Arabic prefixes are different words. Scripts written without spaces are not supported.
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

Reports show counts of every state per metric and per scenario. **Applicable** means every state except `not_applicable`. `rate = pass / applicable`, shown beside its counts, so `error`, `unknown` and `needs_review` lower it. `min_pass_rate` uses this rate, and `max_failures` counts every applicable case that did not pass. Gates also fail closed (§8.5). With 20–30 cases, no significance tests or intervals: counts and individual failures are the evidence.

`mean_score` averages only the scored cases, so reports put `scored / applicable` (`scoring_coverage`) beside it and mark it incomplete below 1. Each scoring metric declares `score_type` (`mean_score` or `mean_count`) and `direction`; `unexpected_citations` is a count where lower is better, and a custom metric's direction is `unspecified`.

### 8.4 Diagnostics

Implemented in M2. Rules apply per case, and per missing evidence ID, so several can fire. A missing result or a system error yields only `system_error`. A returned ID is evidence that it was recorded as retrieved; if the inventory omits it, the discrepancy and rank are disclosed and nothing is claimed about indexing.

| Condition | Code | Hypothesis and next step |
|---|---|---|
| Expected ID not in the supplied inventory and never returned | `coverage_gap` | Not indexed, or the label has a typo. Check the ingestion log. |
| Expected ID returned below k, or in the inventory and never returned | `retrieval_miss` | Retrieval or filtering. Shows returned IDs and ranks, and notes if it appeared below k. |
| Expected ID not in `Rk`, **no inventory** | `retrieval_or_coverage` (undetermined) | Supply the inventory to separate the two. |
| `E` non-empty, `E ⊆ Rk`, and citation metrics, answer checks or review fail, or over-abstained; or anything cited was never retrieved | `generation_or_citation` | Check context assembly and answer constraints. |
| `E` null or empty, and citations, answer checks or review fail (not an abstention case) | `answer_failure` (undetermined) | Retrieval was not assessed. Label the expected evidence to separate the causes. |
| Should abstain, `abstained = false` | `abstention_failure` | Guessing. Shows the answer; test the review path. |
| `escalated` differs from `escalate` | `escalation_mismatch` | Check the hand-off condition. |
| A label-driven check is `unknown` | `insufficient_data` | Record the missing field. |

`abstention_failure` replaces `generation_or_citation` and `answer_failure` for the same case. Each diagnostic holds: code, certainty (`supported` / `undetermined`), observed facts, expected evidence with ranks, hypothesis, next experiment, and how to rerun the case. Rerunning takes two steps, because scoring saved results cannot show the effect of a change: regenerate that case (`capture(dataset, my_rag, system=..., case_ids=["q-001"])`, or the producer's own tooling), then `kernvix eval run … --case q-001`. Wording is always "likely", never a proven cause.

**Coverage of the four seeded faults [plan] §5.2:**

| Seeded fault | Detected by | Needs from labels/inputs |
|---|---|---|
| Current policy absent from corpus | `coverage_gap` | Inventory, `E` |
| Indexed but not in top results | `retrieval_miss` | Inventory, `E` |
| Right source, wrong answer or citation | `generation_or_citation` | `E`, plus `C*` or `answer_checks` |
| Guess on unanswerable question | `abstention_failure` | `behavior`, `abstained` |

### 8.5 Comparison and gates

Implemented in M2. `compare` joins by case ID and requires the same dataset ID, version, input and label fingerprints, evaluator version, metric versions, k, evidence granularity, metric directions and selected cases. Otherwise it refuses with the reason. A different corpus inventory is allowed (it may be the change under test) and is noted. Output: per case and metric `regressed` (`pass` to anything else, including `not_applicable`: the candidate stopped citing or answering), `improved` (any of those three to `pass`), `unchanged`, or `changed_state` (any other change, including to or from `needs_review`), with per-scenario counts. A candidate that crashes on a previously passing case is therefore a regression. The one exception: `citations_retrieved` going to `not_applicable` is `changed_state` when the labels require abstention with `citations: []` and the candidate recorded both. Score changes are reported apart from transitions, and a change of mean is judged only when the same cases applied and were scored. Loading a saved report recomputes built-in outcomes, the label fingerprint, totals and diagnostics and refuses a mismatch; custom metric outcomes and human judgments cannot be recomputed, and reports are not signed. A checksum over the exported report (`report_version` 4) catches accidental edits and authenticates nobody. A gate that counts regressions needs a usable baseline: no missing, `error`, `unknown`, `needs_review` or stale outcome in its scope. An unverified baseline fails every gate.

Gates are a small TOML file, agreed **before** looking at candidate results [plan]. Implemented in M2. Numbers are placeholders. `min_pass_rate` and `max_failures` need a `metric`. A gate without one covers every metric, plus human judgments recorded in either run:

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
max_regressions = 0         # needs a baseline
```

Gates fail closed:

| Condition | Outcome |
|---|---|
| Unknown gate key or metric name; rate outside 0–1; negative or non-integer count; no gates in the file | exit 2 |
| Results `incompatible` with the dataset, or baseline scored on different labels, k or metric versions | exit 2 |
| Results `unverified` | gate fails |
| A gate needs a baseline and none is given | gate fails |
| A gate matches zero applicable cases | gate fails |
| Partial evaluation (`--case` or any subset) | gates refused, exit 2: never a release result |
| Any missing result, system error or metric error among the gated cases | gate fails, whatever the threshold |
| Any `unknown` or `needs_review` among the gated cases, including a stale review | gate fails |

There is no override flag.

### 8.6 Reproducibility and CI

`report.json` records the report version, dataset ID, version, input and label fingerprints, a results hash, the corpus IDs when supplied, evaluator and metric versions and k, plus the selection, applied reviews and diagnostics (report version 3). `comparison.json` and `gates.json` are separate files. Both record `k` and the checksum of each evaluated report (`report_sha256`); `gates.json` also holds hashes of the gate rules and the results. The producer's `settings` are **not** exported, because they may hold secrets: the results hash covers them, and the saved results file keeps them. A report is immutable, and `to_dict()` returns a detached copy. Cases are ordered by ID and there is no timestamp, so the same inputs give identical bytes. A version-only difference can be rescored by explicit request when dataset ID and input fingerprint match; the report records both versions.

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
| Lifecycle | Optional `on_startup` / `on_shutdown`, run by ASGI lifespan and by one-shot `run`. `shutdown()` first waits, without a limit, for the App's outstanding handler work, so cleanup never runs under a live worker; work abandoned before it started is dropped, never run and not waited for; a worker that never returns needs forced termination. A host that only mounts the sub-app must call `startup()` / `shutdown()` itself (Starlette does not run mounted apps' lifespan) |
| Timeouts | Enforced at the HTTP boundary (504 at the deadline; late results are dropped). A thread running a sync handler **cannot be killed**, so its side effects may still happen, and code that blocks the event loop cannot be interrupted; document this. `invoke()` does not enforce one; provider calls have their own |
| Retries | None in the runtime (D9) |
| Failures | HTTP errors return `{run_id, error: <category>}`; no tracebacks or exception text to clients |
| Logging | Standard `logging`; nothing configured on import; JSON format in `run`. Fields: run ID, app version, outcome, latency, model, token usage. Payloads and answers are not logged by default |
| Cost | Recorded only when a provider reports it. No built-in price table |
| HTTP | `POST /invoke` (`application/json` only), `GET /health`, which makes no model call. Request body size limit, 1 MiB by default |
| Auth | None by default (local). `App(http_token_env=...)` requires a bearer token on `POST /invoke` and refuses to serve without one (§10.3) |

### 9.2 Providers

```python
class Provider(Protocol):
    def generate(self, request: ModelRequest) -> ModelResponse: ...
```

- `ModelRequest`: `prompt`, `system`, `max_tokens`. No sampling parameters, which not all models accept.
- `ModelResponse`: `text`, `model` (the one that actually served), `stop_reason`, `input_tokens`, `output_tokens` (null when not reported).
- Async is a second method (`agenerate`), added when an async consumer exists.
- Retrieval, tools, streaming and structured output are not in the interface. Applications needing them use the vendor SDK directly; the runtime does not require a `Provider`.

**Providers [approved]:**

| Provider | Role | When |
|---|---|---|
| `FakeProvider` | Default, offline | M0 (done) |
| Groq free tier | Proposed first live provider | M4 |
| Ollama | Possible local, no-account alternative | [later] |

Checked on official pages on 2026-12-26 (the pages carry no date of their own):

| Question | Documented | Still to check in the account |
|---|---|---|
| Payment method | Upgrading to the Developer tier needs one ([billing](https://console.groq.com/docs/billing-faqs)). Nothing says whether free sign-up or an API key does | That no card is asked for. If one is, Groq is not used |
| Over the free limit | HTTP 429 with `retry-after` ([rate limits](https://console.groq.com/docs/rate-limits)). No page states whether a free organization can ever be charged | That the organization is on the Free plan with nothing on file |
| Quotas | Per organization. The free-plan figures were not captured; the page points to the account's limits page | The limits shown for the account |
| Expiring credits | Only "occasionally" promotional credits are mentioned | That the use does not depend on any |
| Availability and model | No country restriction is documented. [Models](https://console.groq.com/docs/models) lists current IDs | Access from your country; a model ID |

`GroqProvider` is implemented against a stand-in transport and has not called Groq. A failed call makes the run's token totals unknown, except HTTP 498, which [Groq says is not processed](https://console.groq.com/docs/errors). Its timeout limits I/O and is checked between reads; it is not a hard wall-clock bound. Re-check these facts at live acceptance. No model name is hardcoded, a limit error is a `ProviderError` and nothing retries. A second live provider is required before advertising portability [plan].

---

## 10. CLI and deployment architecture

### 10.1 Commands

| Command | Purpose |
|---|---|
| `kernvix doctor [--target docker\|render]` | Python version, config validity, extras, tools on PATH, login and permissions where checkable. Offline unless a target is given |
| `kernvix run MODULE:APP [--port N \| --input FILE]` | Local server or single call |
| `kernvix eval check CASES [RESULTS] [--corpus F]` | Validate files (implemented) |
| `kernvix eval run CASES RESULTS [--corpus F] [--reviews F] [--k 5] [--gates F] [--baseline F] [--case ID] [--out DIR]` | Score |
| `kernvix eval compare BASELINE_REPORT CANDIDATE_REPORT [--gates F] [--out DIR]` | Compare saved reports |
| `kernvix eval schema [dataset\|results\|corpus\|reviews]` | Print JSON Schema (implemented) |
| `kernvix deploy up\|rollback\|down` | Deploy, revert, clean up |

`MODULE:APP` imports and executes user code, which is expected for local tools.

### 10.2 Local and Docker

`run` serves on `127.0.0.1` by default; containers bind `0.0.0.0` explicitly. A documented Dockerfile ([examples/procurement/Dockerfile](../examples/procurement/Dockerfile), owned by the user, not generated): slim Python 3.12 base, install the built wheel with `[serve]`, non-root user, `kernvix run`. No secrets in the image; `.dockerignore` excludes `.env`.

### 10.3 Cloud target (M4)

**Proposed: Render Free web service**, to be re-verified in M4. From Render's documentation on 2026-12-25:

| Concern | Verified | Consequence |
|---|---|---|
| Limits ([free](https://render.com/docs/free)) | 750 instance hours per workspace per month; suspended when used up | Enough for exercises; document it |
| Cost | Bandwidth and build overages **can be billed if a payment method is on file**; without one, services are suspended or builds disabled | **Rule: never add a payment method.** Confirm none is required to sign up |
| Cold starts | Spins down after 15 idle minutes; about a minute to wake | Health checks and clients need long first-request timeouts |
| Storage | Ephemeral; no persistent disk | The runtime stores nothing locally it cannot lose |
| Restrictions | One instance, no shell or one-off jobs; may restart at any time | No background work |
| Health ([docs](https://render.com/docs/health-checks)) | HTTP path; 2xx/3xx healthy; a deploy that never passes is cancelled and the old one keeps serving | Use `/health` |
| Rollback ([docs](https://render.com/docs/rollbacks)) | Dashboard or API; disables auto-deploy; does not revert settings; free build artifacts expire after 7 days unless live | Rollback is **not guaranteed** to an old release; redeploying a recorded commit or image is the fallback |

Re-checked on 2026-12-26 from [free](https://render.com/docs/free), [pricing](https://render.com/pricing), [API reference](https://api-docs.render.com/reference/create-service) and [GitHub](https://render.com/docs/github):

| Question | Documented | Consequence |
|---|---|---|
| Payment method | No step for it in creating a free service. Adding a card triggers a $1 check | If sign-up or creation asks for one, stop |
| Overage | Hobby includes 5 GB bandwidth and 500 build minutes a month. Without a card: services suspended, builds disabled. With one: billed | Attested by the operator; no API field shows it |
| Workspace and compute plan | Separate. The API's default compute plan is paid (`0.5c-512mb`) | The SDK creates nothing and requires `plan: free` on the service |
| API | Needs an account key. No plan restriction is stated. Creating a free service through the API is not documented either way | Create once in the dashboard |
| Private repositories | Any repository you have access to can be deployed; no plan restriction is stated | Confirm in the account |
| Deployed commit | `commitId` on a deploy; `RENDER_GIT_COMMIT` in the service | `/health` reports the commit, which verifies the deploy |

Implemented against stand-ins (`kernvix deploy up`); no request has reached Render, and applying is switched off until a live acceptance run is approved. Decided:

- A version is the full commit SHA. The record keeps the intended commit apart from the observed one.
- The service is created in the dashboard; the SDK never creates one or manages a subscription.
- "No payment method" is the operator's statement, recorded as such. It is not a billing check.
- Verified means: that deploy is `live` at the intended commit, `/health` answers 200 `ok` with that commit, and a call without a token gets 401, within the wait. It does not show that an authorised call works.
- Only documented deploy statuses are recorded; other values become `unrecognized`.
- `--out` writes a new file only.
- Before applying is enabled, the [acceptance checklist](../examples/protected-qa/README.md) must pass, including a check that the exact commit's container requires a token.
- Protection is a shared bearer token checked before the body is read (`examples/protected-qa/`).
- Deploy from the repository with its Dockerfile; no image registry.

Added in M5, against stand-ins only ([operations](../sdk/docs/operations.md) records the sources, read 2026-12-27, and the assumptions):

- `deploy rollback` names the service, repository, earlier deploy and its commit. It requires a free, active web service with auto-deploy off (Render's pages disagree on whether an API rollback turns it off) and a `deactivated` target.
- Recovery is the named commit live and healthy, with 401 without a token. Redeploying the commit is a separate command the user runs; the SDK never substitutes it.
- `deploy down` deletes one named free service after `--confirm`, and succeeds only on 204 followed by 404 or 410.
- One `LIVE_APPLY_ENABLED` switch keeps `up`, `rollback` and `down` from sending anything.
- Run logs say whether token totals are complete; failed provider calls are logged with the run ID.

Verify that the account and the CI used stay within zero cost (§3.1). Docker Engine is free; Docker Desktop's licence terms depend on the organization.

---

## 11. Recommended technology stack

### 11.1 Dependencies

| Candidate | Placement | Why / is stdlib enough? | Alternative and trade-off | Recommendation |
|---|---|---|---|---|
| Python 3.12+ | requirement | §11.2 | 3.11 widens reach | **Adopt** |
| Pydantic v2 | **core** | Stdlib dataclasses give no validation or JSON Schema | msgspec (smaller audience); hand-written checks (error-prone) | **Adopt**, `>=2.9,<3` (M0: tests pass on 2.9.0) |
| Typer | — | `argparse` is enough. Typer [0.29.5](https://pypi.org/project/typer/) requires Python 3.11+ and installs Rich and others | Typer gives nicer help with less code | **Reject** |
| Rich | — | Markdown reports and plain text suffice | Prettier tables | **Reject** |
| HTTPX | — | `urllib` covers health checks. Choose any provider client in M4 | — | **Not a direct dependency** |
| FastAPI | dev only (M3) | Only to test mounting | — | **Not a runtime dependency** |
| Starlette | possible extra | Saves ASGI details | Handwritten ASGI | **Decide in M3** |
| Uvicorn | extra `serve` | `http.server` is not suited to production | Hypercorn, Granian | **Adopt** |
| Groq client | possible extra `groq` | Official client or `urllib` | — | **Decide in M4** |
| pytest | dev | `unittest` works but is wordier | — | **Adopt** |
| Ruff | dev | Lint and format in one | flake8 + black | **Adopt** |
| mypy (strict) | dev | Installs with pip, has a Pydantic plugin | Pyright: fast and strong, but needs a Node runtime | **mypy** |
| uv | contributor tool | Fast, locks dev environment | pip + venv | **Adopt for dev**; users need only pip |
| Build backend | build | Current setuptools works | [`uv_build`](https://docs.astral.sh/uv/concepts/build-backend/) is pure-Python only; hatchling | **Keep setuptools** |
| Docker | external tool | Required [plan] | Podman [later] | **Adopt** |
| GitHub Actions | CI | Already in use | — | **Keep** |
| Rust, PyO3, maturin | week 11 | §11.4 | — | **Prototype only** |

Base install (after publication; not published yet): `pip install kernvix`. Extras appear with their milestones; M0 defines none.

### 11.2 Python 3.10 versus 3.12

- The metadata says `>=3.10`; the plan says 3.12; CI tests only 3.12. So 3.10 support is currently claimed but unverified, which [plan] §5 does not allow ("supported Python/platform support matches the checks performed").
- Python 3.10 [reached end of life in October 2026](https://devguide.python.org/versions/). 3.11 and 3.12 are security-fix only; 3.13 likewise; 3.14 and 3.15 receive bug fixes.
- **Recommend `>=3.12`**, tested on 3.12, 3.13 and 3.14. Add 3.11 only if a real user needs it. Add 3.15 once CI passes on it.

### 11.3 Package name

**Decided (2026-12-26): the SDK is Kernvix.** Distribution, import package and command are all `kernvix`; the sources are in `sdk/src/kernvix/`; the config file is `kernvix.toml` and the SDK's variables start with `KERNVIX_`. The repository keeps its name. The owner reported no PyPI, npm or crates.io package, GitHub repository or product under the exact name that day. Nothing is reserved: check again before publishing. Until then, install from `sdk/` or a built wheel; `pip install kernvix` applies only after publication. The `--out` manifest keeps its name, `.applied-ai-outputs.json`, so earlier outputs stay recognised.

Earlier check, under the former name:

`applied-ai`, `appliedai` and `applied-ai-sdk` returned "not found" on PyPI on 2026-12-25. That does not guarantee PyPI will accept a registration, and the name is generic. Confirm before publishing [plan] §3.

### 11.4 Rust

Scoring tens of cases is dominated by file parsing and Python object work, so I expect no hot spot that meets the plan's gate (2× component, 10% end-to-end). Plan for the outcome the plan already allows: a small parity-tested prototype (text normalisation for `answer_checks` over a large synthetic batch), a recorded benchmark, and probably "defer". Keeping it a separate distribution (D11) means no effect on the main package. Nothing is created before week 11.

**Measured in M7** ([benchmarks](../sdk/benchmarks/README.md)): no component can be expected to meet the gate on every supported Python. Text normalisation, about 5.5% of an end-to-end run, stays the learning prototype; a shipping speedup is very unlikely.

---

## 12. Testing and release strategy

| Layer | Content |
|---|---|
| Unit | Each metric with hand-computed values and edge cases (empty vs null, duplicates, ranks, unicode), schema errors, gate logic, config redaction |
| Evaluator acceptance | Domain-neutral golden fixtures: clean baseline plus the **four seeded faults**; each must produce its diagnostic and fail its gate. Golden `report.json` comparison |
| Integration | CLI subprocess tests and exit codes; ASGI app driven in process; mount in FastAPI; Docker and Render calls faked |
| Boundaries | Importing `kernvix.evaluation` loads no runtime, provider, server or deployment module; base install works without extras |
| Offline | A test fixture blocks sockets for the whole default suite (allowing loopback where needed) |
| Live, opt-in | Real provider and real cloud smoke tests, run manually on free tiers only; never on pull requests |
| Cross-platform | Ubuntu and Windows on 3.12–3.14. Claim macOS only once exercised [plan] |

Windows specifics: explicit UTF-8 on every file, `pathlib`, resolve external tools with `shutil.which`, never `shell=True`.

**CI:** ruff, mypy, pytest matrix, build wheel and sdist, check their contents (licence and `py.typed` present; no tests, examples or course files in the wheel), install the **wheel** in a fresh environment and run the quickstart, run the offline examples, check Markdown links. Docker build job from M3. Standard GitHub-hosted runners on a public repository, no secrets.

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
| Cloud target and live provider accounts (zero cost) | B | Docker and fake provider proceed meanwhile |
| Gate thresholds, label ownership, held-out set | B | Mechanism is A |
| Licence for `examples/` | B | |
| 20–30 labelled procurement cases, documents, inventory | C | Jointly authored [plan] |
| Procurement app, baseline and candidate captures | C | |
| Demonstration that release thresholds are met | C | |
| Model judge, claim-level metrics, other targets, dashboards, orchestration | D | |

**Minimum needed from your teammate (by end of week 2):**

1. Whether the course's evidence is labelled by document or by chunk, and how versions appear in the ID.
2. Which of the course's cases should abstain, escalate, or both.
3. Three example cases (normal, missing evidence, unanswerable) with any made-up text.
4. Agreement on the cloud target, account, budget and live provider.
5. Who labels, who corrects labels, and the date thresholds get fixed.

None of these blocks M0–M2; draft schemas and neutral fixtures cover the gap.

---

## 14. Incremental implementation roadmap

Weeks follow [plan] §6. **Definition of done for every milestone:** tests pass on the CI matrix, lint and types clean, public names documented, the built wheel tested, reviewed by the other owner with each criterion marked pass/fail/blocked.

### M0 — Foundation and contracts (week 2) — implemented, awaiting review

| | |
|---|---|
| Objective | A typed, tested package and draft contracts |
| Scope | Python 3.12+, tooling, CI matrix and link check, errors, schema v1, loaders, dataset identity, `eval check`, `eval schema`, `FakeProvider`, procurement demo as a plain handler with unchanged output |
| Files | `sdk/pyproject.toml`, `sdk/src/kernvix/`, `sdk/tests/`, `.github/`, `examples/standalone-eval/`, `examples/procurement/demo.py` |
| Public APIs | `load_dataset`, `load_results`, `load_corpus`, `check_compatibility`, their models, `SchemaError`, `FakeProvider`, `ModelRequest`, `ModelResponse`, `Provider` |
| Acceptance | A bad file names file, line and field, exit 2; clean install needs only Pydantic; both owners run the example on the same input [plan] week 2 |
| Open | Model collections stay lists and dicts; checks and scoring revalidate a detached copy |
| Excludes | Scoring, reports, gates, runtime, server, live provider, deployment |

### M1 — Standalone evaluator (week 3) — implemented, awaiting review

| | |
|---|---|
| Objective | Score saved results from any application |
| Scope | The metrics in §8.2, the label fingerprint in reports, outcome states, runner, per-scenario summary, `report.json` and `report.md`, `eval run`, `capture`, custom metrics, neutral example, first procurement baseline captured from draft cases [plan] week 3 |
| Depends on | M0 |
| Files | `evaluation/{metrics,runner,report,capturing}.py`, `cli.py`, `examples/standalone-eval/` |
| Pending | The procurement baseline: there are no jointly agreed labels or data yet (shared task) |
| Public APIs | `evaluate`, `Report`, `CaseReport`, `Tally`, `Failure`, `Metric`, `Outcome`, `State`, `capture`, `CaseInput`, `save_results`, `IncompatibleError`, `ConfigError` |
| Tests | Hand-computed metric values; missing results and labels; golden report; determinism |
| Acceptance | A non-procurement app is evaluated with no runtime or network |
| Excludes | Diagnostics, comparison, gates, model judge |

### M2 — Diagnostics, comparison, gates (week 4) — implemented, awaiting review

| | |
|---|---|
| Objective | Explain failures and block regressions |
| Scope | Diagnostic rules, `eval compare`, gate file, `--case`, review import |
| Depends on | M1; thresholds (O6) for the reference example only |
| Files | `evaluation/{diagnostics,compare,gates,saved}.py` |
| Public APIs | `compare`, `Comparison`, `Change`, `Diagnostic`, `EvidenceRank`, `Gate`, `GateOutcome`, `GateResult`, `load_gates`, `check_gates`, `Review`, `load_reviews`, `load_report` |
| Tests | Four seeded faults; undetermined paths; mismatched-run refusal; stale review; empty gate |
| Acceptance | **All four faults surface with evidence**; exit codes correct; teammate traces each finding to an input [plan] week 4 |
| Excludes | Significance statistics, HTML |

### M3 — Runtime and container (week 5) — implemented, awaiting review

| | |
|---|---|
| Objective | The same function runs in process, locally and in Docker |
| Scope | `App`, run context, ASGI, logging, config, `run`, `doctor`, Docker target, procurement workflow adapter, a second non-procurement `App` example [plan] §5.1 |
| Depends on | M0; handler signature agreed |
| Files | `runtime.py`, `_asgi.py`, `_logging.py`, `_commands.py`, `config.py`, `examples/procurement/{service.py,Dockerfile}`, `examples/library-desk/`. No `deployment/` package yet: M3 needs a Dockerfile and a `doctor` check, so the `Target` protocol waits for M4 |
| Public APIs | `App`, `Run`, `RunResult`, `Usage`, `current_run`, `ConfigError`, `HandlerTimeout` |
| Tests | Sync and async; timeout; error mapping; no secrets in logs; mount test; container health |
| Acceptance | The same input gives the same output offline and in a container |
| Excludes | Cloud, auth, streaming |

### M4 — Live provider and cloud deploy (week 6, private alpha) — offline implemented; real acceptance pending

| | |
|---|---|
| Objective | One real model call and one real deployment |
| Scope | Verify Groq and Render free terms; Groq adapter; Render `deploy up`; endpoint protection; health and version output |
| Depends on | M3; free accounts without a payment method |
| Files | `providers/groq.py`, `deployment/render.py`, `_http.py`, `examples/protected-qa/` |
| Public APIs | `GroqProvider`, `ProviderError`, `ProviderTimeout`, `DeploymentError`, `DeploymentRecord` |
| Tests | Faked provider and Render in CI; manual live smoke with saved evidence |
| Acceptance | A second person deploys from the instructions and uses the URL; no secret in image, log or output |
| Excludes | Second cloud, infrastructure provisioning |

### M5 — Operate and recover (week 7) — offline implemented; real acceptance pending

| | |
|---|---|
| Objective | Failures are traceable and reversible |
| Scope | Usage logging, `deploy rollback` and `down`, failure documentation, duplicate-event example |
| Depends on | M4; procurement app for the duplicate-event rehearsal |
| Files | `deployment/{render,_recovery}.py`, `runtime.py`, `providers/groq.py`, `sdk/docs/`, `examples/procurement/events.py`, `examples/protected-qa/` |
| Public APIs | CLI subcommands only |
| Tests | Provider timeout; duplicate event; live rollback and cleanup, recorded |
| Acceptance | The prior version answers after rollback; cleanup leaves no service behind; nothing was billed |
| Excludes | Idempotency framework, alerting |

### M6 — Independent use and release candidate (weeks 8–9) — offline implemented; independent acceptance, CI run and live checks pending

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

### M7 — Freeze and baseline (week 10) — implemented offline, awaiting review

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

Offline part done, awaiting review (2026-12-28): the prototype is **deferred** ([record](../sdk/native/README.md)); [release readiness](../sdk/docs/release-readiness.md) lists what is open. Order of work:

1. **Week 11.** Repeat the Python baseline on the prototype machine. Build the text-normalisation prototype as a separate distribution (D11), with a Python fallback.
2. **Week 11.** Prove parity: equal results to `_normalize` over every code point and the benchmark and seeded fixtures (Arabic and other Unicode, format characters, empty and very long text), and unchanged report bytes, on each Python's Unicode version. Then compare timings against [the native gate](../sdk/docs/native-gate.md), on 3.12 and newer.
3. **Week 12.** Package and install on Windows and Linux, rerun the regression suite, artifact smoke and containers, and do the live checks only if approved.
4. **Week 12.** Both owners record ship or defer, and sign off the release.

---

## 15. Decisions

**Approved (2026-12-25):** single distribution; Python `>=3.12`; Pydantic as the only mandatory direct dependency; `argparse`; uv, setuptools, pytest, Ruff, strict mypy; optional server dependencies; standalone offline evaluator; versioned JSONL; explicit outcome states; no composite score; explicit abstention, independent of escalation; opaque versioned evidence IDs; label-driven answer checks; human review for subjective evaluation; no telemetry; Rust deferred; working names `applied-ai` / `applied_ai` (superseded by Kernvix, §11.3); zero cost (§3.1); FakeProvider by default, Groq proposed live, Ollama later; Render Free proposed.

**Approved after the M0 review (2026-12-25):** separate input and label fingerprints; unverified results warn but never satisfy a release gate; `citations_exhaustive`; mandatory `scenario`; first-error validation for M0; opaque evidence IDs with dataset-level granularity; "workflow adapter" means integrating the application handler with the SDK runtime.

**Still open:**

| ID | Decision | Recommendation | Needed by |
|---|---|---|---|
| O6 | Thresholds and who fixes them | Set before any candidate run | Week 2 [plan] |
| O10 | Licence for `examples/` | Apache 2.0; unchanged until both owners agree | Before others reuse it |
| O11 | Distribution and import name | Decided: `kernvix` (§11.3); recheck availability | First publish |
| O12 | Meaning of "SDK runtime provider" | The live model | Week 4 |

### Not verified

- Whether Render or Groq sign-up requires a payment method; Render bandwidth and build allowances.
- The maturin project layout page (fetch timed out).
- Whether RAGChecker is still actively maintained.
- Any live provider or deployment behaviour.
