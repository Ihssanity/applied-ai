# Independent acceptance checklist

For a person who did not write the SDK. Start on a machine or folder without a previous install,
use only the [quickstart](quickstart.md), and write down anything you had to guess. Do not use
keys, accounts or `--apply`.

Tester: ______  Date: ______  OS and shell: ______  Python: ______  Commit or wheel SHA-256: ______

Mark each row **Pass**, **Fail** or **Blocked**, with a note. A row someone else filled in does
not count, and neither do the author's own rehearsal or a script the author wrote.

| Check (plan §5) | Do | Expect | Pass / Fail / Blocked and note |
|---|---|---|---|
| Clean install | Quickstart §1 and §2 in a new virtual environment | `kernvix --version` works, the path is inside `.venv`, the result says `Missing required quote`, no key asked for | |
| Base and serve | `kernvix run service:app --port 8000` before and after installing `[serve]` | Before: exit 2 naming the `serve` extra. After: `/health` and `/invoke` answer | |
| Existing agent integration | Quickstart §4, both parts | Your script's results are scored without a server or `demo.py` | |
| Configuration errors | Quickstart §5 | Exit 2, the setting named, no value repeated, no traceback | |
| RAG evaluation | Quickstart §3, then the other broken files listed in the [seeded failures](../../examples/standalone-eval/README.md#seeded-failures) | Each fault is reported with its diagnosis and evidence; the gates fail for broken runs and pass for `repaired` | |
| One case | The `--case loan-period` command in §3 | Exit 0, a partial report in its own folder | |
| Human review | Apply `reviews.jsonl` to `repaired`, then to `broken-c-generation` | Applied to the first; `loan-period` stale in the second | |
| Failure and recovery (offline part) | Quickstart §6 | One `run_id` ties the timeout together; 2 sends without an inbox, 1 with it; records say `simulated` and `"verified": false` | |
| Release install | Repeat the first row with the released wheel file, its SHA-256 checked | Same results from the shipped file | |
| Real deployment | **Not available.** Needs the owners' approval and the [live checklist](operations.md#before-the-first-live-run) | | Blocked |
| Real rollback | **Not available.** Same | | Blocked |
| Real model call | **Not available.** Needs an approved free-tier key | | Blocked |

Things you had to guess, or that the quickstart got wrong:

1.

## Still to be decided by the owners

All release blockers are listed in [release readiness](release-readiness.md).

- Release thresholds. `gates.toml` in the example is illustrative.
- The first release version, and approval of the [compatibility policy](compatibility.md).
  `0.1.0rc1` is a local candidate, not a public release. Reports record it as `evaluator_version`
  and `compare` refuses different ones, so a changed version means scoring the saved results
  again to form a new baseline.
- Course integration and any course-coupled fixtures.
