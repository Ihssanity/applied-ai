# Applied AI course and Python SDK

## 1. The agreement

Abdelrahman owns the written course. Mitchy owns the Python SDK. Both review the other person's work and help maintain the shared example. Start in one GitHub repository with a single procurement case that demonstrates both deliverables. Keep the course readable on its own, and make the package installable without the course.

**Public release goal.** A developer can work through a realistic client problem, run a reference workflow locally, deploy the same application to infrastructure they control, and use an evaluation report to explain what improved or regressed. Another developer can use the RAG evaluator with an existing Python application.

**Planning assumption.** Each person contributes 10–12 hours per week. Plan for 10 weeks of build and integration, followed by two protected weeks for testing, a scoped Rust conversion, and release. Weeks are relative to kickoff. If the team starts below that capacity, adjust the release date after the first demo or cut optional scope. Keep the final two-week block intact.

**First audience.** Developers and data practitioners who can read basic Python and SQL and want to own the full path from a client conversation through deployment. The course teaches the decisions and handoffs across business analysis, architecture, data engineering, analytics, data science, AI engineering, and automation.

## 2. One case for both tracks

A purchasing team asks for an AI assistant to speed up approvals. Give learners a simulated interview transcript, a small request history, quotes, and dated policy documents. The first task is to investigate where requests actually wait. The worked case tests whether missing quotes explain delays and uses an intake rule to catch incomplete requests. Policy lookup with cited evidence is the first AI feature. Quote extraction is a course exercise or later feature if time allows.

Use a fictional organization and synthetic materials. Include complete and incomplete submissions, resubmissions, duplicates, late events, missing attachments, outdated policy, and ambiguous or unanswerable questions. Seed the fixtures so two people can reproduce the same run. The course labels measured results, assumptions, and simulated observations.

- **Business outcome.** Compare median and 90th-percentile time from submission to approval, share of complete first submissions, and rework or review effort. Define which records enter the denominator. Report completion and rejection separately so faster rejection cannot masquerade as faster approval.
- **Workflow outcome.** A complete request returns the relevant guidance and evidence. An incomplete request explains what is missing. Ambiguous policy or missing evidence routes to a human. The demo records the review outcome in a sandboxed workflow.
- **Pilot decision.** Compare the manual checklist, rules-only intake, and rules plus AI on the same relevant cases. Use the result to decide what to keep, revise, or test with real users. Simulated performance supports a course exercise and software validation. Impact on a real purchasing team requires a real pilot.

## 3. Repository and ownership

| Location | Primary owner | Contents |
|---|---|---|
| course/ | Abdelrahman | Lessons, worksheets, exercises, rubrics, and worked answers |
| sdk/ | Mitchy | Python package, CLI, evaluation, deployment adapter, tests, and developer docs |
| examples/procurement/ | Shared | Runnable example, synthetic fixtures, baseline, sample reports, and integration tests |
| .github/workflows/ | Mitchy | Automated checks for packaging, tests, examples, and broken references |
| README.md and plan.md | Shared | Project overview, two entry points, milestones, and decisions |

- Start with pull requests for release-bound work. The other collaborator reviews the evidence and marks the acceptance criteria as pass, fail, or blocked. Each unresolved blocker has an owner and a due week.
- Keep a short shared decision log for interface changes, scope changes, and release exceptions. For changes to a shared fixture, data contract, CLI output, or evaluator schema, update the associated lesson and example in the same change or link the companion pull request.
- Suggested weekly cadence is a 30-minute demo and review. Each owner brings a runnable result, a link to its evidence, and any decision needed from the other person.
- The repository is public. Apache License 2.0 applies to the SDK. At kickoff, agree on release access, course licensing, and the first cloud target and test budget.

### Proposed GitHub directory tree

```text
applied-ai/
├── README.md
├── plan.md
├── CONTRIBUTING.md
├── LICENSE                     # Apache License 2.0 for the SDK
├── .gitignore
├── .github/
│   ├── CODEOWNERS              # Add actual GitHub handles at kickoff
│   ├── pull_request_template.md
│   ├── ISSUE_TEMPLATE/
│   │   ├── bug_report.yml
│   │   └── course_feedback.yml
│   └── workflows/
│       ├── ci.yml              # Package, tests, offline example, Markdown links
│       └── release.yml         # Build release artifacts from an approved tag
├── course/
│   ├── README.md               # Start here, prerequisites, learning path
│   ├── lessons/
│   │   ├── 01-client-discovery.md
│   │   ├── 02-solution-design.md
│   │   ├── 03-data-pipeline.md
│   │   ├── 04-analysis-and-pilot.md
│   │   ├── 05-ai-and-evaluation.md
│   │   └── 06-deploy-and-operate.md
│   ├── templates/              # Problem brief, data contract, decision memo, runbook
│   ├── rubrics/                # Observable completion criteria by module
│   └── solutions/              # Worked answers and expected outputs
├── sdk/
│   ├── README.md               # Install, quickstart, supported providers and targets
│   ├── pyproject.toml
│   ├── src/
│   │   └── applied_ai/         # Working import name, confirm before publishing
│   │       ├── __init__.py
│   │       ├── cli.py          # doctor, run, eval, deploy
│   │       ├── config.py
│   │       ├── runtime.py
│   │       ├── providers/      # Offline fake and first live provider
│   │       ├── evaluation/     # Input schema, checks, diagnostics, reports
│   │       └── deployment/     # Local Docker and one cloud adapter
│   ├── tests/
│   │   ├── unit/
│   │   └── integration/
│   └── native/                 # Add in Week 11 for the Rust prototype
│       ├── Cargo.toml
│       ├── src/
│       │   └── lib.rs
│       └── benchmarks/        # Reproducible Python vs. Rust measurements
└── examples/
    ├── procurement/
    │   ├── README.md
    │   ├── .env.example        # Names and placeholders
    │   ├── Dockerfile
    │   ├── data/
    │   │   ├── raw/            # Synthetic request records and policy documents
    │   │   └── schema/         # Shared data contract
    │   ├── baseline/           # Plain Python workflow, rules, and SQL
    │   ├── app/                # Same workflow integrated with the SDK
    │   ├── evals/
    │   │   ├── cases.jsonl     # Labeled cases used during development
    │   │   ├── heldout.jsonl   # Reserved for release evaluation
    │   │   └── expected/       # Reference outputs used for comparison
    │   └── tests/              # End-to-end exercise and deployment smoke checks
    └── standalone-eval/
        ├── README.md
        └── sample-run.jsonl    # Evaluate saved results from any Python app
```

- **Abdelrahman** owns `/course/`. **Mitchy** owns `/sdk/` and the CI workflows. Both own `/examples/` and review changes to the shared data or evaluation contract. Use GitHub rules to require one approval from the other collaborator on release-bound pull requests. Use `CODEOWNERS` to route reviews.
- The root README gives readers two starting points. The course links to the shared example and never needs a second copy of its data. The SDK quickstart runs independently. Commit only the fixtures and reference outputs needed to reproduce checks. Write generated reports and deployment logs to ignored output directories or CI artifacts.
- **Week 1 scaffold.** Create the root files, the course outline, the SDK package skeleton, an offline example, and minimal CI. Add the lesson files, cloud adapter, held-out cases, and Rust directory during their scheduled milestones. The directory tree describes the intended release layout.

## 4. Abdelrahman's course

Each chapter includes an outcome, a short explanation, a worked example, a learner exercise with inputs, a deliverable, and a rubric with observable checks. Give the learner one primary reference where it adds value. Keep worked answers available separately from the exercise. Each deliverable becomes the next chapter's input.

| Module | Work in order | Learner deliverable and Mitchy's validation |
|---|---|---|
| 1. Discover the client problem | Identify buyer, user, approver, and owner. Follow a normal request and a delayed one. Map work time and wait time. Check root-cause hypotheses against the records. | Process map and one-page brief. Mitchy can trace the suspected bottleneck to evidence and identify the owner, baseline, desired outcome, and scope. |
| 2. Design the solution | Compare improving intake, deterministic rules, conventional ML, and an LLM where relevant. Make the business case using the cost of delay, review, and errors. Sketch data flow, dependencies, fallbacks, and approval boundaries. | Decision memo, architecture diagram, and acceptance cases. Mitchy can walk through one normal request, one missing quote, and one ambiguous policy without inventing steps. |
| 3. Build the data pipeline | Inventory inputs and owners. Define identifiers, grain, timestamps, acceptable values, and freshness. Ingest, clean, validate, and publish. Handle reprocessing, invalid records, and duplicate requests. | Data dictionary, runnable pipeline exercise, and quality report. Mitchy follows a clean setup, reruns the pipeline, and sees stable outputs with invalid rows accounted for. |
| 4. Analyze and decide | Use SQL to measure where requests wait. Compare complete and incomplete cases. Show limitations and possible confounders. Design a pilot and explain when a predictive model would be worth testing. | Reproducible queries and a one-page recommendation. Mitchy recomputes three figures, verifies denominators, and can name what the analysis supports and what still needs testing. |
| 5. Integrate AI and evaluate it | Build policy retrieval with citations. Define expected answers, expected evidence, and abstentions. Compare the baseline with a change and inspect individual failures. Use human review for ambiguity. | Evaluation dataset, before-and-after report, and a short decision memo. Mitchy checks that the expected sources support the answers and that the exercise can demonstrate a meaningful failure. |
| 6. Deploy, operate, and hand over | Run locally and deploy. Trace a request and its failure path. Rehearse a repeated event. Define operational ownership, when to escalate, when to pause, and how to revert. | Deployment instructions, runbook, and pilot recommendation. Mitchy can follow the lesson, diagnose an injected failure using the run ID, and explain the release or rollback decision. |

### What Mitchy checks before approving the course

- Start from a clean clone and follow the instructions as a learner. Record any assumed access, missing input, command that fails, or step that requires asking Abdelrahman.
- Complete the core exercise in every module. For longer work, use the provided reference output to check the reproducibility of key results. Confirm that each step has a clear purpose and the deliverable is assessable using the stated rubric.
- Cross-check the claims made in prose against the fixtures, query outputs, and evaluator report. The examples and commands must match the SDK version used in the release.
- Confirm there is a complete plain-Python learning path for the first implementation and a documented offline path for learners without cloud or model credentials.
- Invite at least one reviewer outside the team to complete a chapter handoff or the capstone setup. Record where they got stuck and fix steps that prevent completion.

## 5. Mitchy's SDK

### 5.1 Build the smallest usable core

1. Package a Python 3.12 library and CLI. Make it possible to wrap a plain Python handler or mount it in an existing application. Start with the shared workflow and one small second example to test that the API works outside procurement.
2. Provide commands for checking setup, running locally, evaluating, and deploying. Proposed names are `doctor`, `run`, `eval`, and `deploy`. Include a configuration example, a fake model/provider for offline runs, and one live provider for the reference workflow.
3. Add a portable container with a health endpoint. Deploy to local Docker and one real cloud target in the developers' account. Pick the cloud during kickoff based on access, budget, and familiarity. Use an existing target setup or a documented one-time setup. The deploy command validates permissions and config where possible, deploys the artifact, checks health, and reports the URL and version.
4. Keep provider, deployment, and evaluation integration points narrow. Start with the reference implementations and document how a developer would add a provider or deployment adapter. Prove model or cloud portability with a second implementation before advertising that particular combination as supported.
5. Add structured logs with a run ID, outcome, latency, and model usage or cost when available. Use environment variables or the deployment target's secret store. Document timeout and retry behavior. For actions that could be repeated, include an example of preventing duplicate effects. Keep business rules and authorization decisions in the application.
6. Verify health after deployment, record the deployed version, and document how to revert to the preceding stable image. Have a repeatable cleanup procedure for the test deployment.

**First-release scope.** Local run, one real cloud deploy, one live model adapter plus an offline fake, a small set of runtime primitives, and a standalone RAG evaluator. Hosted dashboards, billing, a connector marketplace, managed multi-tenancy, durable workflow orchestration, universal cloud provisioning, and a catalog of integrations can follow after the first release. Capture requested infrastructure features from trial users before expanding.

### 5.2 Build the standalone RAG evaluator first

Define a versioned input schema for question ID, query, expected evidence IDs, expected answer or abstention, scenario label, and optional notes. The evaluated system supplies the answer, retrieved evidence IDs and ranks, and citations. When available, include latency and usage. Accept saved results so a developer can evaluate any RAG stack without deploying through the SDK.

1. Create 20–30 hand-labeled cases with both owners. Include routine queries, an older document that can outrank a current one, missing evidence, ambiguous evidence, and unanswerable cases. Reserve a held-out subset. Record who owns label corrections.
2. Capture a baseline and a candidate. Start with deterministic checks for evidence recall@k, expected citations, and correct abstention where the case supports it. Report answer correctness and grounding separately. Use human review for subjective outcomes at first. If a model judge is added, record its model and prompt version and spot-check its judgments against human labels.
3. Report metrics by scenario and show individual failures. A human-readable report explains observed evidence, likely causes, and the next experiment. A machine-readable report supports comparison in CI. Record the dataset version, evaluator version, and run settings.
4. Seed at least four controlled failures so the team can verify the report itself.

| Seeded failure | Expected diagnostic and evidence |
|---|---|
| Expected current policy absent from the available corpus | Flag a likely coverage or ingestion issue when the corpus inventory is supplied. Show the missing evidence ID and suggest checking what was indexed. |
| Current policy indexed but omitted from top results | Flag retrieval or filtering. Show the expected ID, returned IDs and ranks, and suggest checking filters or comparing a retrieval configuration. |
| Correct source retrieved but answer or citation is wrong | Flag a likely generation or citation issue. Show the answer and relevant evidence, then suggest checking context assembly or answer constraints. |
| Question cannot be answered from the corpus but the system guesses | Flag an abstention failure. Show the question, expected outcome, actual answer, and where to test the review path. |

When the evaluator lacks evidence to distinguish causes, report that uncertainty. Treat each recommendation as a hypothesis and show how to rerun the case. Agree on release thresholds in Week 2, before looking at candidate results. Use per-scenario counts alongside rates, particularly for small groups. Require the deterministic test suite to catch all seeded failures and treat any unsupported answer on the designated must-abstain held-out cases as a release blocker for the reference example.

### What Abdelrahman checks before approving the SDK

| Check | How Abdelrahman runs it | Pass evidence |
|---|---|---|
| Clean install | Follow only the quickstart from a fresh environment. Run setup and the offline example. | Package installs, workflow responds, and sample results can be reproduced without live keys. |
| Existing agent integration | Feed a saved RAG run or connect the second Python example using the documented interface. | Evaluator runs without deploying the app or depending on procurement code. |
| Configuration errors | Supply an invalid setting or omit a required value. | The CLI names the setting and stops cleanly. Output and logs contain no secret values. |
| Real deployment | Use the agreed test target, deploy the container, call its health and sample endpoints, and record the version. | A second person can deploy from the instructions and use the reported URL. |
| Failure and recovery | Test a provider timeout and a duplicate event. Revert a test deployment to the prior version. | Failure is traceable, event handling has the expected result, and the prior version responds after rollback. |
| RAG evaluation | Run the baseline and deliberately broken variants. Inspect the individual failures and summaries. | All four seeded faults are surfaced with supporting evidence. Reports compare runs and record dataset and configuration versions. |
| Release install | Install the built package in a fresh environment and rerun the quickstart. | Tests use the shipped artifact and the documented Python/platform support matches the checks performed. |

## 6. Schedule and weekly exit criteria

| Week | Abdelrahman | Mitchy | Review evidence before moving on |
|---|---|---|---|
| 1 | Outline the course, write the case brief, and draft the simulated client materials. | Set up repo structure, package skeleton, and offline handler. | Both approve the release scope and shared case. A clean clone can run a minimal demo. |
| 2 | Draft discovery and solution design. Define baseline metrics and start labeling evaluation cases. | Define the handler, versioned evaluation schema, and CLI commands. Wire the fake provider. | Both confirm acceptance thresholds, fixtures, and the baseline definition. Each can run the first case using the same inputs. |
| 3 | Draft the data pipeline module and exercise. | Build the evaluation runner and capture a baseline. | Repeat the pipeline and evaluate saved results. Outputs are reproducible and invalid inputs are visible. |
| 4 | Draft the analysis and pilot module. | Add comparison reports and test the seeded RAG failures. | Mitchy reproduces the core SQL results. Abdelrahman traces each report finding to an input or retrieved result. |
| 5 | Draft the AI integration module and rubrics. | Add local container support and the workflow adapter. | The same case runs offline and in a container. A learner can explain why the AI step was chosen. |
| 6 | Finish the first capstone pass and operational exercises. | Integrate the live model and cloud deploy. Add health checks and deployment version output. | Private alpha. A live deployment responds and the course's offline path is usable. |
| 7 | Review the cloud quickstart and finish pilot and handover materials. | Add usage logging, failure handling, and rollback instructions. | Rehearse provider timeout, duplicate event, and rollback. Capture evidence for each. |
| 8 | Run a learner walkthrough and incorporate feedback. | Test an independent handler and standalone eval input. Fix gaps in the install and adapter docs. | A tester completes the selected course handoff, and the evaluator runs independently of the example. |
| 9 | Check all lessons, answer keys, and cross-links against the package. | Build a release candidate and run the packaging and example CI. | Both can install the candidate and follow the updated docs from a fresh setup. |
| 10 | Cross-review the end-to-end case and freeze course content for release testing. | Freeze SDK scope, document supported targets, and capture a Python performance baseline. | All six modules and the SDK are feature-complete. Both agree on the possible Rust target and release checks. |
| 11 | Test the course cold, verify reference results, and review the performance test cases. | Run regression checks and convert one suitable CPU-bound component to Rust with PyO3 and maturin. | Python and Rust implementations agree on the reference and edge cases. A reproducible benchmark records end-to-end and component results. |
| 12 | Rerun the capstone using the release artifact and review the final benchmark and release notes. | Finish cross-platform checks, rebuild artifacts, validate fallback and deployment, and fix release blockers. | Joint sign-off on course, evaluator, deployment, and supported installation paths. Tag v0.1 after both approve the evidence. |

## 7. The two-week testing and Rust block

The SDK stays importable from Python. Scope the conversion to one module that is CPU-bound and can be tested against the Python implementation. Likely candidates are batch evaluation calculations or local document normalization. Select the component using the Week 10 measurements, with a small isolated routine as a learning prototype if profiling finds no meaningful hot spot.

- **Week 11.** Record the workload, inputs, environment, and Python timings. Build the native prototype. Compare outputs against Python on the same representative fixtures and edge cases. Benchmark warm runs across small and larger batches and include Python-to-Rust call and data-conversion overhead.
- **Week 12.** Verify the Python-only path and any intended native build on Windows and Linux. Claim macOS support only if exercised. Compare installation complexity and repeat the end-to-end tests, deployment smoke test, rollback, and RAG reports using release artifacts.
- **Native release decision.** Set the threshold before comparing results. Proposed starting point is at least 2× faster on the candidate component and at least 10% lower elapsed time in a representative CPU-heavy task, with equivalent outputs and a working Python fallback. If the prototype misses the gate or introduces packaging blockers, record the benchmark and ship the tested Python path. Keep the Rust work reviewable even if the native extension is deferred.

## 8. Joint release sign-off

| Evidence required | Owner | Reviewer |
|---|---|---|
| Six complete chapters, templates, worked answers, and a successful cold capstone walkthrough | Abdelrahman | Mitchy |
| Synthetic fixtures, data contract, baseline outputs, and held-out evaluation cases | Shared | Both |
| Installable Python artifact, passing CI, and offline demo | Mitchy | Abdelrahman |
| One verified cloud deploy into the user's account, one rollback, and a cleanup run | Mitchy | Abdelrahman |
| Reproducible RAG comparison with four diagnosed fault types and the agreed release thresholds met | Mitchy | Abdelrahman |
| Python and Rust parity results, benchmark, and a documented ship-or-defer decision | Mitchy | Abdelrahman |
| Project README, contribution instructions, licenses, version tag, and known supported combinations | Shared | Both |

Stop the release for a failed clean install, a broken core lesson, an evaluator that misses any required seeded failure, unintended duplicate effects in the tested workflow, accidental secret exposure, or a failed deployment or rollback. Record other known issues in the release notes with their impact and owner.

## 9. Kickoff decisions

- Pick the first cloud target and confirm who owns the account, the test budget, and cleanup.
- Confirm the first live model provider and the offline testing setup. Agree on the SDK runtime provider and keep runtime secrets in the project's secret store.
- Agree on the core evaluator thresholds, fixture ownership, weekly review slot, and expected hours per person.
- Confirm how to license the course. Put the first milestone and its review criteria into issues before feature work starts.

## 10. Reference material

- The portfolio roadmaps supply the lesson structure, proof artifacts, and completion tests. The 2027 LinkedIn plan supplies the procurement case and the progression through discovery, trade-offs, validation, pilot, operations, and handover.
- The local Cycls projects supplied patterns for deployment, bounded tool output, approval gates, offline integration tests, and data quality checks. Use original code and synthetic fixtures for the public repo.
- [Cycls SDK](https://github.com/Cycls/cycls)
- [Ragas metrics](https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/)
- [RAGChecker](https://github.com/amazon-science/RAGChecker)
- [PyO3](https://pyo3.rs/) and [maturin](https://www.maturin.rs/)
