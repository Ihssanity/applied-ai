# Release readiness, 2026-12-28

**Offline SDK checks pass on this machine. The first release is blocked.** Candidate: `0.1.0rc1`
built from commit `8d29011`.

## SDK offline evidence (run by the author)

| Check | Result |
|---|---|
| Windows 11, Python 3.12 to 3.14: source and installed wheel | 1028 passed, 10 skipped each |
| Linux containers, 3.12 to 3.14: source and installed wheel | 1033 passed, 5 skipped each |
| Oldest direct dependencies, 3.12 | Windows 1028 passed, 10 skipped; Linux 1033, 5 |
| Wheel and sdist: base, `serve` and sdist installs, all six combinations | pass |
| Ruff, format, strict mypy, lock, links, `actionlint` | pass |
| Both example containers (Python 3.12) | pass |
| The 21 reference evaluator runs, 91 files | identical to the frozen `0.1.0rc1` baseline |
| `--apply` on `up`, `rollback`, `down` with networking blocked | all refuse, exit 2 |

The skips are Windows junction and symlink tests. The author's handoff script is not the
[independent acceptance](acceptance.md).

## Blockers (plan §5 and §8)

Nobody has marked these done. Leave a box empty until the evidence exists.

| Blocker | Owner action |
|---|---|
| [ ] GitHub CI and the release workflow have never run | Both: approve a push; run CI, then "Run workflow" on the release candidate |
| [ ] No second person has installed and used it | Abdelrahman: [acceptance checklist](acceptance.md) and the course handoff and capstone |
| [ ] No real Groq call | Both: confirm current terms, a free-plan account without a payment method, approve one call |
| [ ] No real Render deploy, rollback or cleanup | Both: prior written approval, confirm current terms, no payment method; follow the [live checklist](operations.md#before-the-first-live-run); keep billing and usage evidence |
| [ ] No agreed procurement cases, labels or held-out fixtures | Both |
| [ ] No official release thresholds | Both: fix them before testing the candidate. The example `gates.toml` is not one |
| [ ] Course content, dependency, integration and cold walkthrough | Abdelrahman, reviewed by Mitchy |
| [ ] Licensing of examples and course | Both |
| [ ] Version number, tag, publication, name availability at publish time | Both |

The Rust decision (defer) resolves none of these.
