# Protected question service

A separate example for anything that will be reachable by others: one question in, one answer
out, behind a bearer token. It answers with the offline fake provider unless you choose Groq, so
nothing here needs an account.

`GET /health` is open, calls no model and returns the version. `POST /invoke` answers 401,
without calling the handler, unless the request carries the token in `QA_TOKEN`. With no token,
or one shorter than 16 characters, the server does not start.

## Try it on your machine

Kernvix is not published yet. From this folder, install it from the repository, then start the
service:

```sh
python -m pip install "../../sdk[serve]"
export QA_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
kernvix run qa_service:app
```

In a second terminal with the same `QA_TOKEN`:

```sh
curl http://127.0.0.1:8000/health
curl -i -d @request.json -H "Content-Type: application/json" http://127.0.0.1:8000/invoke   # 401
curl -d @request.json -H "Content-Type: application/json" \
     -H "Authorization: Bearer $QA_TOKEN" http://127.0.0.1:8000/invoke
```

PowerShell uses `$env:QA_TOKEN = python -c "..."` and `curl.exe`.

In Docker, from the repository root:

```sh
docker build -f examples/protected-qa/Dockerfile -t kernvix-protected .
docker run --rm -e QA_TOKEN -p 127.0.0.1:8000:8000 kernvix-protected
```

## Use Groq (optional)

Set `QA_PROVIDER=groq`, `GROQ_MODEL` to a model ID from Groq's model list, and `GROQ_API_KEY`.
Nothing is chosen for you and a failed call is not retried; after one, the run's token totals are
unknown. The adapter's timeout limits I/O and is checked between reads, so it is not a hard
limit on the whole call. Groq has not been called by this
project yet: the adapter is tested against a stand-in only.

Before you create a key, check in your own account that it is on the Free plan with no payment
method. Groq's pages say that upgrading needs one and that exceeding a limit returns HTTP 429,
but do not say whether signing up asks for a card. If it does, do not use it here.

## Deploy to Render (optional, not yet accepted)

No deployment has been made from this code: the steps below are tested against stand-ins only.

**Never add a payment method to the workspace.** Without one, Render suspends free services or
disables builds when a monthly allowance runs out. With one, overages are billed. If signing up
or creating the service asks for a card, stop.

One-time setup in the Render dashboard (the SDK never creates a service):

1. New, Web Service, from your repository or a public repository URL.
2. Language: Docker. Dockerfile path `examples/protected-qa/Dockerfile`, build context the
   repository root, health check path `/health`.
3. Compute plan: **Free**. It is not the default.
4. Environment: add `QA_TOKEN` as a secret value. Turn auto-deploy off, so only the commit you
   name is deployed.
5. Copy the service ID (`srv-...`) from the service page.

A dry run needs no account and sends nothing:

```sh
kernvix deploy up qa_service:app
```

**Applying is switched off** in this release: `--apply` refuses before any request. It stays off
until the checklist below is done and a live acceptance run is approved. When it is on, it
reads `RENDER_API_KEY` (an account key: keep it out of files and shell history), requires
`--no-payment-method`, refuses unless the service reports the free plan, deploys exactly the
named commit, and marks the record verified only if that deploy is live, `/health` answers 200
with status `ok` and that commit, and a call without a token gets 401. Render's API cannot show
whether a card is on file, so that part is your statement, not a billing check.

Rollback, cleanup, provider-failure diagnosis and their offline rehearsals
(`rehearse_recovery.py`, `failing_provider.py`) are in
[Operate and recover](../../sdk/docs/operations.md).

### Acceptance checklist, before enabling `--apply`

Account, checked by hand in the dashboards:

- [ ] The Render workspace has no payment method, and nothing asked for one.
- [ ] The service is a web service on the **Free** compute plan, with auto-deploy off.
- [ ] `QA_TOKEN` is set as a secret value, and the Dockerfile path is this example's. The
      procurement Dockerfile has no token and must never be deployed.
- [ ] If Groq is used: a Free-plan account with no payment method, and a chosen model.
- [ ] The current Render and Groq terms have been re-read on their official pages.

The commit, checked before it is deployed, never afterwards:

- [ ] It can be fetched from the repository and branch the service is connected to: open it
      there. A remote-tracking branch in your clone may belong to another remote.
- [ ] Its own container requires a token. From the repository root, with the full SHA, in a
      POSIX shell:

```sh
git archive "$SHA" | docker build -f examples/protected-qa/Dockerfile -t kernvix-protected -
python .github/scripts/smoke_protected.py kernvix-protected
```

Then enable `LIVE_APPLY_ENABLED` in a reviewed change, run
`kernvix deploy up qa_service:app --service srv-... --commit "$SHA" --apply --no-payment-method`,
and keep the record.
