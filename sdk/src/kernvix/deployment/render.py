"""Deploy a commit to a Render web service that already exists on the free plan.

The SDK never creates or resizes anything on Render: you create the free service once in the
dashboard. (``_recovery`` can roll back or delete one named service.) A plan is a list of
requests made without a network or a credential. Applying it checks the service's plan first
and refuses anything it cannot confirm as free.

Applying is switched off (``LIVE_APPLY_ENABLED``) until a live acceptance run is approved; only a
stand-in transport reaches the code that would send requests.
"""

from __future__ import annotations

import json
import math
import re
import subprocess
import time
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

from kernvix import _http
from kernvix.errors import ConfigError, DeploymentError, _is_secret

__all__ = ["DeploymentRecord", "LocalRevision", "deploy", "local_revision", "plan"]

API = "https://api.render.com/v1"
LIVE_APPLY_ENABLED = False  # see the acceptance checklist in examples/protected-qa/README.md
_SERVICE_ID = re.compile(r"srv-[a-z0-9]+")
_COMMIT = re.compile(r"[0-9a-f]{40}")
_DEPLOY_ID = re.compile(r"dep-[a-z0-9]+")
_URL = re.compile(r"https://[A-Za-z0-9.-]+\.onrender\.com/?")
_FAILED = ("build_failed", "update_failed", "pre_deploy_failed", "canceled", "deactivated")
# Every deploy status Render documents. Anything else it sends is not copied into a record.
_STATUSES = (
    "created",
    "queued",
    "build_in_progress",
    "update_in_progress",
    "pre_deploy_in_progress",
    "live",
    *_FAILED,
)
_LATE = "render: the wait ended before the checks finished; check the dashboard"
_ATTESTED = "the operator states none is on file; Render's API cannot confirm it"


@dataclass(frozen=True)
class LocalRevision:
    """What the local clone knows. It is not a check of what Render can fetch."""

    commit: str
    uncommitted_changes: bool
    on_remote_tracking_branch: bool


@dataclass(frozen=True)
class DeploymentRecord:
    """What was meant to be deployed, and separately what was observed.

    ``mode`` is "dry-run" (nothing sent), "simulated" (a stand-in transport answered) or "live".
    Only a live record can be ``verified``. It never holds a credential or a response body.
    """

    mode: str
    service_id: str
    intended_commit: str
    local: LocalRevision
    requests: tuple[dict[str, Any], ...]
    service_plan: str | None = None
    payment_method: str = "not checked"
    observed: dict[str, Any] = field(default_factory=dict)
    verified: bool = False
    target: str = "render"
    schema_version: int = 1

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def local_revision(commit: str | None = None, directory: Path | None = None) -> LocalRevision:
    def git(*arguments: str) -> str:
        try:
            done = subprocess.run(
                ["git", *arguments],
                cwd=directory,
                capture_output=True,
                text=True,
                timeout=30,
                check=True,
            )
        except (OSError, subprocess.SubprocessError):
            raise ConfigError("git: cannot read the commit to deploy from this folder") from None
        return done.stdout.strip()

    if commit is not None and not _COMMIT.fullmatch(commit):
        raise ConfigError("--commit: must be a full 40-character lower-case commit SHA")
    found = git("rev-parse", "--verify", f"{commit or 'HEAD'}^{{commit}}")
    return LocalRevision(
        commit=found,
        uncommitted_changes=bool(git("status", "--porcelain")),
        on_remote_tracking_branch=bool(git("for-each-ref", "--contains", found, "refs/remotes")),
    )


def plan(service_id: str, revision: LocalRevision) -> DeploymentRecord:
    """The requests a deploy would make. No network, no credential, no account."""
    if service_id != "<service-id>" and not _SERVICE_ID.fullmatch(service_id):
        raise ConfigError("--service: must be a Render service ID, such as srv-abc123")
    service = f"{API}/services/{service_id}"
    requests = (
        {"method": "GET", "url": service, "purpose": "require plan 'free' and not suspended"},
        {
            "method": "POST",
            "url": f"{service}/deploys",
            "body": {"commitId": revision.commit},
            "purpose": "deploy exactly this commit",
        },
        {"method": "GET", "url": f"{service}/deploys/<deploy-id>", "purpose": "wait for 'live'"},
        {"method": "GET", "url": "<service-url>/health", "purpose": "version is the commit"},
        {
            "method": "POST",
            "url": "<service-url>/invoke",
            "purpose": "without a token, expect 401; the handler is not called",
        },
    )
    return DeploymentRecord("dry-run", service_id, revision.commit, revision, requests)


class _Client:
    def __init__(self, api_key: str, transport: _http.Transport) -> None:
        self._transport = transport
        self._headers = {
            "Authorization": f"Bearer {api_key}",
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": "kernvix",
        }

    def request(
        self, method: str, path: str, body: Mapping[str, Any] | None = None
    ) -> tuple[int, bytes]:
        """One request to the API, sent once. Status 0 means no answer."""
        sent = None if body is None else json.dumps(body).encode("ascii")
        try:
            status, _, content = self._transport(method, API + path, self._headers, sent, 30.0)
        except Exception:  # whatever went wrong may quote what was sent or received
            return 0, b""
        return status, content

    def api(self, method: str, path: str, body: Mapping[str, Any] | None = None) -> Any:
        expected = 200 if method == "GET" else 201
        status, content = self.request(method, path, body)
        if status == 0:
            raise DeploymentError(f"render: no response to {method} {path}")
        if status == 202 and method == "POST":
            raise DeploymentError(
                "render: the deploy was queued without an ID; follow it in the dashboard"
            )
        if status != expected:
            raise DeploymentError(f"render: {method} {path} answered HTTP {status}")
        try:
            answer = json.loads(content)
        except (ValueError, RecursionError):
            raise DeploymentError(f"render: {method} {path} sent an unreadable answer") from None
        if not isinstance(answer, dict):
            raise DeploymentError(f"render: {method} {path} sent an unexpected answer")
        return answer

    def public(self, method: str, url: str, body: bytes | None = None) -> tuple[int, Any]:
        """A request to the deployed service itself: no credential. Status 0 means no answer."""
        headers = {"Content-Type": "application/json", "User-Agent": "kernvix"}
        try:
            status, _, content = self._transport(method, url, headers, body, 60.0)
        except Exception:
            return 0, None
        try:
            return status, json.loads(content)
        except (ValueError, RecursionError):
            return status, None


def _free_service_url(service: Mapping[str, Any]) -> str:
    details = service.get("serviceDetails")
    details = details if isinstance(details, dict) else {}
    if service.get("type") != "web_service":
        raise DeploymentError("render: the service is not a web service")
    if details.get("plan") != "free":
        raise DeploymentError(
            "render: refused, the service is not confirmed to be on the free plan"
        )
    if service.get("suspended") != "not_suspended":
        raise DeploymentError("render: refused, the service is not confirmed to be active")
    url = details.get("url")
    if not isinstance(url, str) or not _URL.fullmatch(url):
        raise DeploymentError("render: the service has no onrender.com address")
    return url.rstrip("/")


def deploy(
    planned: DeploymentRecord,
    *,
    api_key: str,
    no_payment_method: bool,
    transport: _http.Transport | None = None,
    wait_s: float = 900.0,
    poll_s: float = 10.0,
    sleep: Callable[[float], None] = time.sleep,
) -> DeploymentRecord:
    """Apply a plan. The deploy request is sent once and never retried.

    Without a stand-in ``transport`` this is refused while ``LIVE_APPLY_ENABLED`` is False.

    A record is returned once Render accepted the deploy, whatever happens next. ``verified``
    needs all of: that deploy "live" with the intended commit, ``/health`` answering 200 with
    status "ok" and that commit, a call without a token answering 401, all within ``wait_s``.
    The call without a token is made only after that healthy answer.

    ``wait_s`` (0 to 3600) and ``poll_s`` (0.1 to 300) limit the requests after the deploy. No
    new one is started once ``wait_s`` has passed, and ``observed["error"]`` says so when that
    cut the checks short; a request already under way can end later. With ``wait_s=0`` the
    status is read once and nothing else is checked.
    """
    _check_waits(wait_s, poll_s)
    if transport is _http.send:
        transport = None  # the real sender is a real run, however it was passed
    if not _SERVICE_ID.fullmatch(planned.service_id):
        raise ConfigError("--service: a service ID is needed to deploy")
    if not no_payment_method:
        raise DeploymentError(
            "render: refused. With a payment method on file, bandwidth and build overages are "
            "billed. Deploy only from a workspace without one, and say so explicitly."
        )
    if not planned.local.on_remote_tracking_branch:
        raise DeploymentError(
            "render: refused, no remote-tracking branch contains the commit; push it first"
        )
    if transport is None and not LIVE_APPLY_ENABLED:
        raise DeploymentError(
            "render: live deployment is disabled until a live acceptance run is approved; "
            "nothing was sent"
        )
    if not _is_secret(api_key):
        raise ConfigError("RENDER_API_KEY: not set, or not a key")
    client = _Client(api_key, transport or _http.send)
    path = f"/services/{planned.service_id}"
    url = _free_service_url(client.api("GET", path))
    created = client.api("POST", f"{path}/deploys", {"commitId": planned.intended_commit})
    deploy_id = created.get("id")
    if not isinstance(deploy_id, str) or not _DEPLOY_ID.fullmatch(deploy_id):
        raise DeploymentError("render: the deploy has no ID; follow it in the dashboard")

    observed: dict[str, Any] = {"deploy_id": deploy_id, "url": url, "status": "unknown"}
    deadline = time.monotonic() + wait_s
    healthy = _follow(
        client, path, planned.intended_commit, observed, deadline, wait_s, poll_s, sleep
    )

    mode = "live" if transport is None else "simulated"
    verified = (
        mode == "live"
        and observed["status"] == "live"
        and observed.get("commit") == planned.intended_commit
        and healthy
        and observed.get("without_token_status") == 401
        and "error" not in observed  # nothing failed and nothing came too late
    )
    return replace(
        planned,
        mode=mode,
        service_plan="free",
        payment_method=_ATTESTED,
        observed=observed,
        verified=verified,
    )


def _check_waits(wait_s: float, poll_s: float) -> None:
    for name, value, low, high in (("wait_s", wait_s, 0, 3600), ("poll_s", poll_s, 0.1, 300)):
        if not (type(value) in (int, float) and math.isfinite(value) and low <= value <= high):
            raise ConfigError(f"{name}: must be a number of seconds from {low} to {high}")


def _pause(deadline: float, poll_s: float, sleep: Callable[[float], None]) -> bool:
    """Wait for the next attempt; False when the time is up."""
    left = deadline - time.monotonic()
    if left <= 0:
        return False
    sleep(min(poll_s, left))
    return time.monotonic() < deadline  # a sleep that used up the time allows nothing more


def _follow(
    client: _Client,
    path: str,
    commit: str,
    observed: dict[str, Any],
    deadline: float,
    wait_s: float,
    poll_s: float,
    sleep: Callable[[float], None],
) -> bool:
    """Follow ``observed["deploy_id"]`` and check the service. True when it serves ``commit``.

    What was seen is added to ``observed``, including an "error" that stopped the checks. An
    answer that arrives after ``deadline`` is kept, sets that error and is followed by nothing.
    """

    def late() -> bool:
        if time.monotonic() < deadline:
            return False
        observed.setdefault("error", _LATE)
        return True

    deploy_id, url = observed["deploy_id"], observed["url"]
    attempts = math.ceil(wait_s / poll_s) + 1  # a bound even if no time seems to pass
    try:
        for _ in range(attempts):
            current = client.api("GET", f"{path}/deploys/{deploy_id}")
            if current.get("id") != deploy_id:
                raise DeploymentError("render: the status answer is not about this deploy")
            status = current.get("status")
            known = isinstance(status, str) and status in _STATUSES
            observed["status"] = status if known else "unrecognized"
            observed["commit"] = _commit_of(current)
            done = observed["status"] in ("live", *_FAILED)
            if late() or done or not _pause(deadline, poll_s, sleep):
                break
    except DeploymentError as error:
        observed["error"] = str(error)  # the deploy exists: keep what is known about it

    healthy = False
    if observed["status"] == "live" and "error" not in observed and not late():
        for _ in range(attempts):  # a free service can take about a minute to wake
            status, version, healthy = _health(client, url, commit)
            if late() or healthy or not _pause(deadline, poll_s, sleep):
                break
        observed["health_status"] = status
        observed["health_version"] = version
        observed["healthy"] = healthy
        # Only a service confirmed to run this commit is sent the request without a token.
        if healthy and not late():
            observed["without_token_status"], _ = client.public("POST", f"{url}/invoke", b"{}")
            late()
    return healthy


def _health(client: _Client, url: str, commit: str) -> tuple[int, str | None, bool]:
    """``/health``: its status, the commit it reports, and whether it is healthy at ``commit``."""
    status, body = client.public("GET", f"{url}/health")
    body = body if isinstance(body, dict) else {}
    version = body.get("version")
    healthy = status == 200 and body.get("status") == "ok" and version == commit
    return status, version if _is_commit(version) else None, healthy


def _commit_of(deploy_answer: Mapping[str, Any]) -> str | None:
    commit = deploy_answer.get("commit")
    found = commit.get("id") if isinstance(commit, dict) else None
    return found if _is_commit(found) else None


def _is_commit(value: object) -> bool:
    return isinstance(value, str) and _COMMIT.fullmatch(value) is not None
