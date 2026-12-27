# Quickstart

Everything here runs without an account, key, paid service or Docker. Kernvix is **not published**,
so `pip install kernvix` does not install it. Use a wheel or this repository.

Tested with Python 3.12, 3.13 and 3.14 on Windows and Linux. macOS is not tested. Installing
downloads dependencies from the Python package index; the commands afterwards need no network.

## 1. Install

From the repository root, in a new virtual environment.

Windows PowerShell:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip wheel --no-deps .\sdk -w dist
python -m pip install .\dist\kernvix-0.1.0rc1-py3-none-any.whl
```

Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip wheel --no-deps ./sdk -w dist
python -m pip install ./dist/kernvix-0.1.0rc1-py3-none-any.whl
```

- Given a wheel file? Skip the `pip wheel` line and install that file.
- `python -m pip install ./sdk` installs straight from the source.
- If PowerShell refuses the activation script, run
  `Set-ExecutionPolicy -Scope Process RemoteSigned` in that window first.

Check what was installed. The commands below are the same in both shells.

```console
kernvix --version
kernvix doctor
python -c "import kernvix; print(kernvix.__file__)"
```

The path is inside `.venv`, not inside `sdk/src`.

### Base install or `[serve]`

The base install evaluates files, calls an `App` from Python and runs it once with
`kernvix run --input`. Only serving over HTTP needs the `serve` extra (it adds Uvicorn).
Quote the brackets:

```console
python -m pip install "./dist/kernvix-0.1.0rc1-py3-none-any.whl[serve]"
```

## 2. Run an example

A Python script, then the same rule through the command line:

```console
cd examples/procurement
python demo.py
kernvix run service:app --input requests/missing-quote.json
```

The second command prints one JSON result. Its `output` is
`{"request_id": "REQ-002", "status": "Missing required quote"}`.

With `[serve]` installed, serve it and call it from a second terminal (`curl.exe` in Windows
PowerShell). Stop it with Ctrl+C.

```console
kernvix run service:app --port 8000
```

```console
curl.exe http://127.0.0.1:8000/health
curl.exe -H "content-type: application/json" -d "@requests/missing-quote.json" http://127.0.0.1:8000/invoke
```

On Linux, type `curl` instead of `curl.exe`. Go back with `cd ../..`.

## 3. Evaluate saved results

The evaluator reads files. It needs no `App`, server or model. These use the made-up library
help desk in [`examples/standalone-eval`](../../examples/standalone-eval/README.md), from the
repository root.

Validate the files, then save a baseline report:

```console
kernvix eval check examples/standalone-eval/cases.jsonl examples/standalone-eval/seeded/baseline.jsonl --corpus examples/standalone-eval/corpus.json
kernvix eval run examples/standalone-eval/cases.jsonl examples/standalone-eval/seeded/baseline.jsonl --corpus examples/standalone-eval/corpus.json --k 2 --out reports/baseline
```

Score a run with a seeded fault against it, with release gates. It exits 1 and says why:

```console
kernvix eval run examples/standalone-eval/cases.jsonl examples/standalone-eval/seeded/broken-c-generation.jsonl --corpus examples/standalone-eval/corpus.json --k 2 --baseline reports/baseline/report.json --gates examples/standalone-eval/seeded/gates.toml --out reports/broken
```

`reports/broken/report.md` shows the evidence: expected IDs with the ranks they came back at,
the answer and the citations.

To look at one case, score only it, into its own folder, without `--baseline` or `--gates`. Such
a report is marked partial: it is not compared with a complete run and passes no gate.

```console
kernvix eval run examples/standalone-eval/cases.jsonl examples/standalone-eval/seeded/broken-c-generation.jsonl --corpus examples/standalone-eval/corpus.json --k 2 --case loan-period --out reports/loan-period
```

Score the repair and compare the two complete runs:

```console
kernvix eval run examples/standalone-eval/cases.jsonl examples/standalone-eval/seeded/repaired.jsonl --corpus examples/standalone-eval/corpus.json --k 2 --baseline reports/baseline/report.json --gates examples/standalone-eval/seeded/gates.toml --out reports/repaired
kernvix eval compare reports/broken/report.json reports/repaired/report.json
```

The [other seeded faults](../../examples/standalone-eval/README.md#seeded-failures) run the same
way. The thresholds in `gates.toml` are examples, not a release standard.

**Human judgments.** Correctness and grounding need a person. Add
`--reviews examples/standalone-eval/seeded/reviews.jsonl` to the `repaired` run to apply two
example judgments. Each names the `review_subject` hash of the result it judged: if the answer
or evidence changes, the review is listed as stale and not applied.

**After upgrading Kernvix.** A report records the Kernvix version that scored it
(`evaluator_version`), and `compare` and `--baseline` refuse two different ones. Keep the saved
results files: score the baseline's results again with the new version, then compare.

**Versions and labels.** A results file records the dataset ID, version and fingerprint it was
made for. After correcting a label, score the same results again. If you also raised
`dataset_version`, add `--allow-version-mismatch`. `compare` refuses reports that differ in
dataset, labels, `k` or evaluator and metric versions, and says which. See
[the reference](../README.md#label-corrections-and-dataset-versions).

## 4. Use your own code

### An existing handler as an App

One function that takes and returns JSON values is enough. This is `service.py`:

```python
from demo import handle  # your existing function, unchanged

from kernvix import App

app = App(handle, name="procurement-intake", version="0.1.0")
```

Then `kernvix run service:app --input FILE`, or `app.invoke(value)` from Python.

If your handler records a model name with `add_usage(model=...)`, it is logged. Pass a name you
chose, not the one a provider sent back.

### An existing RAG system, evaluated only

Call your system once per case and save what it did. Nothing is deployed. Save this as
`evaluate_mine.py` in the repository root and replace `my_rag`. Return what your system really
did: what it retrieved, what it cited and whether it abstained. Do not derive citations from the
top retrieved documents, or abstention from the wording of the answer.

```python
from kernvix.evaluation import CaseInput, capture, load_dataset, save_results


def my_rag(question: str) -> dict:
    # Your system. This stand-in retrieves nothing, cites nothing and says that it abstains.
    return {"answer": "I do not know.", "retrieved": [], "citations": [], "abstained": True}


def answer(case: CaseInput) -> dict:
    observed = my_rag(case.query)
    return {
        "answer": observed["answer"],
        "abstained": observed["abstained"],
        "retrieved": [{"id": d, "rank": i} for i, d in enumerate(observed["retrieved"], 1)],
        "citations": observed["citations"],
    }


dataset = load_dataset("examples/standalone-eval/cases.jsonl")
results = capture(
    dataset, answer, system={"name": "mine", "version": "1"}, evidence_granularity="document"
)
save_results(results, "mine.jsonl")
```

```console
python evaluate_mine.py
kernvix eval run examples/standalone-eval/cases.jsonl mine.jsonl --k 2 --out reports/mine
```

Failed cases are expected from a stand-in that always abstains. Systems not written in Python
can [write the same JSONL](../README.md#evaluation-files-draft-version-1).

## 5. Check that mistakes stop cleanly

In `examples/procurement`, set an invalid setting. The command exits 2, names the setting and
does not repeat the value.

Windows PowerShell:

```powershell
$env:KERNVIX_LOG_LEVEL = "loud"
kernvix run service:app --input requests/missing-quote.json
$LASTEXITCODE
Remove-Item Env:KERNVIX_LOG_LEVEL
```

Linux:

```bash
KERNVIX_LOG_LEVEL=loud kernvix run service:app --input requests/missing-quote.json
echo $?
```

In `examples/protected-qa`, ask for the real provider without its key. It exits 2 and names
`GROQ_MODEL` and `GROQ_API_KEY`. Nothing is sent.

```powershell
$env:QA_PROVIDER = "groq"
kernvix run qa_service:app --input request.json
Remove-Item Env:QA_PROVIDER
```

```bash
QA_PROVIDER=groq kernvix run qa_service:app --input request.json
```

## 6. Rehearse failures

In `examples/protected-qa`:

```console
kernvix run failing_provider:app --input request.json
python rehearse_recovery.py rehearsal
```

The first exits 1 with a provider timeout, traceable by `run_id`, with usage marked incomplete.
The second writes simulated rollback and cleanup records. `python events.py` in
`examples/procurement` shows a retried event acting twice without an inbox and once with it.
[Operate and recover](operations.md) explains all three.

**Render and Groq have not been used.** `deploy up`, `rollback` and `down` are dry runs, and
`--apply` is switched off. A rehearsal is not evidence that the real services behave this way.

## Optional and limits

- **Docker** is only needed for the [container examples](../README.md#in-a-container). Docker
  Desktop's licence terms depend on your organization.
- **Deploy record files** (`deploy ... --out`) may not be reached through a symbolic link or a
  junction. On macOS that includes `/tmp`.
- **Windows PowerShell 5.1** `>` writes UTF-16, which Kernvix does not read. Write input files
  with `Set-Content -Encoding utf8`.
- Full reference: [the SDK README](../README.md). Acceptance checklist:
  [acceptance.md](acceptance.md).
