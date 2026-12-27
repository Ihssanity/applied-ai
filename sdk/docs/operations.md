# Operate and recover

Everything on this page runs offline. No request has been made to Groq or Render by this project,
and `--apply` refuses before any request for `deploy up`, `rollback` and `down`.

Install first, from the repository root: `python -m pip install "./sdk[serve]"`.

## Find a run and its usage

Every run has a `run_id`. `kernvix run MODULE:APP --input FILE` prints it with the result, or in
the error line. `POST /invoke` answers carry it; search the server's stderr for that ID. Only
requests that reached the handler are logged: the ID in a 400, 401, 404, 405, 413 or 415 answer,
or after a startup error, matches no line, and `GET /health` has none.

```console
kernvix run service:app --input requests/missing-quote.json
```

(from `examples/procurement`). With `log_format = "json"` in `kernvix.toml` each line is one JSON
object.

| Line | When | Fields |
|---|---|---|
| `run finished` | Once, when the handler ends | `run_id`, `app`, `app_version`, `outcome`, `error_type`, `latency_ms`, `models`, `usage`, `input_tokens`, `output_tokens`, `cost_usd` |
| `provider call failed` | Each failed `GroqProvider` call, also one your handler catches | `run_id`, `provider`, `error_type`, `http_status`, `latency_ms` |
| `request timed out` | The HTTP caller was answered 504 | `run_id` |

A field with no value is left out. `outcome` is `ok`, `error`, `timeout` or `cancelled`.

`usage` is about the token counts:

- `complete`: every report gave both totals.
- `incomplete`: something was not reported, a `GroqProvider` call was still under way, or the
  handler was cancelled. A missing total is unknown, not zero. Calls your own code makes without
  reporting them cannot be seen.
- `not_reported`: no provider reported anything.

No cost or charge is estimated. Groq reports no cost, so `cost_usd` is absent. Check the
provider's own usage page for what was billed. Logs hold no prompt, answer, key or provider
response. `GroqProvider` logs the model name only when Groq answers with the one you configured;
anything else is `unrecognized`, while `usage.models` in the result keeps what Groq said. Your own
labels are trusted: app name and version, and a `model` you pass to `add_usage`, are logged (free
text is replaced, secrets are not detected). A handler that catches its cancellation is still
logged as cancelled or timed out, without totals. One exception: with no HTTP or run timeout,
a handler that calls `uncancel()` on its own task hides the caller's cancellation.

## Diagnose a provider timeout

From `examples/protected-qa`. The provider here is a stand-in that always times out:

```console
kernvix run failing_provider:app --input request.json
```

It exits 1. One `run_id` appears three times: `provider call failed` (`ProviderTimeout`), `run
finished` (`outcome=error`, `usage=incomplete`) and the error line. Read it as: the call got no
answer, the provider may or may not have processed it, so its tokens are unknown. Nothing was
retried. Before retrying something with an effect, see
[duplicate events](../../examples/procurement/README.md#duplicate-events).

### HTTP timeout

A 504 means the caller stopped waiting. A plain function that already started **keeps running**
in its thread, and its `run finished` line appears when it ends, with `outcome=timeout`. If it
never ends there is no such line, only `request timed out`. An async handler is cancelled, which
does not undo anything it already sent.

## Rehearse rollback and cleanup

From `examples/protected-qa`, with a folder name that does not exist yet:

```console
python rehearse_recovery.py rehearsal
```

A stand-in answers as Render's documentation describes. The requests are listed on stderr and
four records are written. Read them:

| Record | Expected | Meaning |
|---|---|---|
| `rollback.json` | `succeeded` | Earlier commit live, healthy, closed without a token |
| `rollback-wrong-version.json` | `failed` | Healthy, but another commit: not recovered |
| `down.json` | `succeeded` | Deletion accepted, then 404 |
| `down-no-answer.json` | `unknown` | No answer to the deletion: never counted as success |

All say `"mode": "simulated"` and `"verified": false`. They show how the SDK reacts, not how
Render behaves.

## The commands

Both print a plan and send nothing. `--out FILE` also writes it to a new file, saved before
anything is printed. No folder on the way to it may be a symbolic link or a junction (on macOS
this includes `/tmp`; use `/private/tmp`).

```console
kernvix deploy rollback --service srv-abc123 --repo https://github.com/OWNER/REPO \
    --deploy dep-abc123 --commit FULL_40_CHARACTER_SHA
kernvix deploy down --service srv-abc123 --name my-service --repo https://github.com/OWNER/REPO
```

`rollback` runs in a clone that has the commit. `--deploy` and `--commit` come from the record
that `deploy up --out` kept (`observed.deploy_id`, `intended_commit`) or from the dashboard.

When applying is enabled one day, `rollback` also needs `--apply --no-payment-method`, `down`
needs `--apply --confirm srv-abc123`, and both read `RENDER_API_KEY`. They then refuse unless:

- the service has that ID and repository, is a web service and reports the `free` plan;
- for `rollback`: it is not suspended and its auto-deploy is off; the target deploy has that
  commit and the status `deactivated`; `/health` does not already report the commit;
- for `down`: the name matches `--name`.

A change is sent once. A record's `outcome` is `planned`, `succeeded`, `failed` or `unknown`;
only a live success is `verified`. Success also needs its evidence within the wait (15 minutes
for a rollback, 2 for a deletion); what arrives later is `unknown`. No new request is started
after the wait, but one already under way is not cut off, so a command can run longer than that.
`/invoke` is called without a token only after `/health` confirmed the intended commit. Library
callers passing `wait_s=0` get one status read and never a success. After `unknown`, look in the
dashboard before doing anything
else. Exit codes: 0 dry run or verified, 1 not verified, 2 refused or invalid.

`down` removes that one service. It does not touch the repository, other services or resources,
the account or local files. That the service's settings, secrets and deploy history go with it
is an assumption: Render's API page does not say.

### When rollback is not possible

A free service's earlier build is kept for 7 days unless it is the live one, and only a few are
kept. If Render refuses, the SDK stops. To rebuild the old commit instead, decide that yourself:

```console
kernvix deploy up qa_service:app --service srv-abc123 --commit FULL_40_CHARACTER_SHA
```

This builds again (using build minutes) and can give a different result from the old build,
for example through newer dependencies. It is a new deploy, not a rollback.

## What Render documents, and what is assumed

Read on 2026-12-27.

| Documented | Source |
|---|---|
| Free web services support rollbacks; their old build artifacts expire after 7 days | [free](https://render.com/docs/free) |
| A rollback starts a new deploy from the old artifact; the target was live and has been replaced | [rollbacks](https://render.com/docs/rollbacks) |
| Only recent `deactivated` deploys can be eligible through the API | [rollbacks](https://render.com/docs/rollbacks) |
| `POST /services/{id}/rollback` with `deployId` answers 201 with a deploy | [API](https://api-docs.render.com/reference/rollback-deploy) |
| `DELETE /services/{id}` answers 204 | [API](https://api-docs.render.com/reference/delete-service) |
| Service fields `repo`, `name`, `autoDeploy` (`yes` or `no`, deprecated) | [API](https://api-docs.render.com/reference/retrieve-service) |

The two rollback pages **disagree** on whether an API rollback turns auto-deploy off, so the SDK
requires it to be off already.

Assumed, to be checked live: the rollback deploy reports the old commit and a new ID;
`RENDER_GIT_COMMIT` in it is that commit; a deleted service answers 404 or 410; `autoDeploy` is
still returned.

## Before the first live run

Not part of this release. Each step needs the owner's approval.

- [ ] Re-read Render's free, pricing, rollback and API pages. Confirm the plans are still free.
- [ ] Confirm the workspace has no payment method and nothing asked for one.
- [ ] Complete the [deploy acceptance checklist](../../examples/protected-qa/README.md#acceptance-checklist-before-enabling---apply).
- [ ] Create the API key, keep it out of files and history, and revoke it afterwards.
- [ ] Check the service ID, name, repository, plan and auto-deploy setting in the dashboard.
- [ ] Deploy version A, then version B. Record both commits and deploy IDs.
- [ ] Enable `LIVE_APPLY_ENABLED` in a reviewed change.
- [ ] Roll back to A. Check the new deploy ID, its commit, `/health`, a 401 without a token and
      an authorised answer. Note what happened to auto-deploy.
- [ ] Run `down`. Check the dashboard shows no service and note the status a later GET returns.
- [ ] Check billing and usage pages show no charge. Switch `LIVE_APPLY_ENABLED` off again.
