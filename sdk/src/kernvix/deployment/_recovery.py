"""Roll back or delete one named free Render service.

Both are planned without a network or a credential. Applying is switched off by the same
``LIVE_APPLY_ENABLED`` as a deploy, so only a stand-in transport reaches the code below that would
send requests. A change is sent once. After it was sent a record is always returned, and only
positive evidence makes it "succeeded".
"""

from __future__ import annotations

import json
import math
import re
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace
from typing import Any

from kernvix import _http
from kernvix.deployment import render
from kernvix.errors import ConfigError, DeploymentError, _is_secret

_REPOSITORY = re.compile(
    r"https://(github\.com|gitlab\.com|bitbucket\.org)/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+"
)
_REFUSED = (400, 401, 403, 404, 406, 429)  # nothing was changed
_NOT_TOUCHED = (
    "the Git repository and its branches",
    "every other service, database and environment group in the workspace",
    "the Render account, workspace and API keys",
    "local files, containers and images",
)


@dataclass(frozen=True)
class RecoveryRecord:
    """What was meant, and separately what was observed.

    ``mode`` is "dry-run", "simulated" or "live". ``outcome`` is "planned", "succeeded", "failed"
    or "unknown". Only a live record that succeeded is ``verified``.
    """

    action: str  # "rollback" or "down"
    service_id: str
    repository: str
    requests: tuple[dict[str, Any], ...]
    mode: str = "dry-run"
    outcome: str = "planned"
    verified: bool = False
    service_name: str | None = None  # down
    target_deploy: str | None = None  # rollback
    expected_commit: str | None = None  # rollback
    removes: tuple[str, ...] = ()
    not_touched: tuple[str, ...] = ()
    service_plan: str | None = None
    payment_method: str = "not checked"
    observed: dict[str, Any] = field(default_factory=dict)
    target: str = "render"
    schema_version: int = 1

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _repository(value: object) -> str | None:
    """A repository address in a comparable form, or None when it is not one."""
    if not isinstance(value, str):
        return None
    found = value.rstrip("/").removesuffix(".git")
    return found.casefold() if _REPOSITORY.fullmatch(found) else None


def _check_target(service_id: str, repository: str) -> None:
    if not render._SERVICE_ID.fullmatch(service_id):
        raise ConfigError("--service: must be a Render service ID, such as srv-abc123")
    if _repository(repository) is None:
        raise ConfigError("--repo: must be an https address such as https://github.com/owner/name")


def plan_rollback(service_id: str, repository: str, deploy_id: str, commit: str) -> RecoveryRecord:
    _check_target(service_id, repository)
    if not render._DEPLOY_ID.fullmatch(deploy_id):
        raise ConfigError("--deploy: must be a Render deploy ID, such as dep-abc123")
    if not render._is_commit(commit):
        raise ConfigError("--commit: must be a full 40-character lower-case commit SHA")
    service = f"{render.API}/services/{service_id}"
    requests = (
        {"method": "GET", "url": service, "purpose": "same repo, free, active, auto-deploy off"},
        {
            "method": "GET",
            "url": f"{service}/deploys/{deploy_id}",
            "purpose": "an earlier ('deactivated') deploy of exactly this commit",
        },
        {"method": "GET", "url": "<service-url>/health", "purpose": "not already this commit"},
        {
            "method": "POST",
            "url": f"{service}/rollback",
            "body": {"deployId": deploy_id},
            "purpose": "roll back, once",
        },
        {"method": "GET", "url": f"{service}/deploys/<new-id>", "purpose": "wait for 'live'"},
        {"method": "GET", "url": "<service-url>/health", "purpose": "version is the commit"},
        {
            "method": "POST",
            "url": "<service-url>/invoke",
            "purpose": "without a token, expect 401; the handler is not called",
        },
    )
    return RecoveryRecord(
        "rollback",
        service_id,
        repository,
        requests,
        target_deploy=deploy_id,
        expected_commit=commit,
    )


def plan_down(service_id: str, name: str, repository: str) -> RecoveryRecord:
    _check_target(service_id, repository)
    if not (name and name.isprintable() and len(name) <= 100):
        raise ConfigError("--name: must be the service's name, as the dashboard shows it")
    service = f"{render.API}/services/{service_id}"
    requests = (
        {"method": "GET", "url": service, "purpose": "same ID, name and repo, and free"},
        {"method": "DELETE", "url": service, "purpose": "delete this one service, once"},
        {"method": "GET", "url": service, "purpose": "expect 404 or 410: it is gone"},
    )
    return RecoveryRecord(
        "down",
        service_id,
        repository,
        requests,
        service_name=name,
        removes=(f"Render web service {service_id} ({name}), with its settings and deploys",),
        not_touched=_NOT_TOUCHED,
    )


def _client(api_key: str, transport: _http.Transport | None) -> tuple[render._Client, str]:
    """The last gate before any request: live changes are off unless a stand-in answers."""
    if transport is None and not render.LIVE_APPLY_ENABLED:
        raise DeploymentError(
            "render: live changes are disabled until a live acceptance run is approved; "
            "nothing was sent"
        )
    if not _is_secret(api_key):
        raise ConfigError("RENDER_API_KEY: not set, or not a key")
    mode = "live" if transport is None else "simulated"
    return render._Client(api_key, transport or _http.send), mode


def _same_service(client: render._Client, planned: RecoveryRecord) -> dict[str, Any]:
    """The service, if it is the one that was named."""
    service: dict[str, Any] = client.api("GET", f"/services/{planned.service_id}")
    if service.get("id") != planned.service_id:
        raise DeploymentError("render: refused, the answer is not about this service")
    if _repository(service.get("repo")) != _repository(planned.repository):
        raise DeploymentError("render: refused, the service is not connected to this repository")
    return service


def _finish(planned: RecoveryRecord, mode: str, outcome: str, **changes: Any) -> RecoveryRecord:
    verified = mode == "live" and outcome == "succeeded"
    return replace(planned, mode=mode, outcome=outcome, verified=verified, **changes)


def rollback(
    planned: RecoveryRecord,
    *,
    api_key: str,
    no_payment_method: bool,
    transport: _http.Transport | None = None,
    wait_s: float = 900.0,
    poll_s: float = 10.0,
    sleep: Callable[[float], None] = time.sleep,
) -> RecoveryRecord:
    """Roll one service back to a named earlier deploy. Nothing else is ever substituted."""
    render._check_waits(wait_s, poll_s)
    if transport is _http.send:
        transport = None
    target, commit = planned.target_deploy, planned.expected_commit
    assert planned.action == "rollback" and target is not None and commit is not None
    if not no_payment_method:
        raise DeploymentError(
            "render: refused. Roll back only from a workspace without a payment method, and say "
            "so explicitly."
        )
    client, mode = _client(api_key, transport)
    path = f"/services/{planned.service_id}"
    service = _same_service(client, planned)
    url = render._free_service_url(service)
    if service.get("autoDeploy") != "no":
        raise DeploymentError(
            "render: refused, auto-deploy is not confirmed off; a push could undo the rollback"
        )
    earlier = client.api("GET", f"{path}/deploys/{target}")
    if earlier.get("id") != target:
        raise DeploymentError("render: refused, the answer is not about the target deploy")
    if render._commit_of(earlier) != commit:
        raise DeploymentError("render: refused, the target deploy is not of the named commit")
    if earlier.get("status") != "deactivated":
        raise DeploymentError(
            "render: refused, the target is not an earlier deploy that was live and replaced"
        )
    _, version, _ = render._health(client, url, commit)
    if version == commit:
        raise DeploymentError("render: refused, the service already reports the named commit")

    observed: dict[str, Any] = {"url": url, "previous_version": version, "status": "unknown"}
    known = {"service_plan": "free", "payment_method": render._ATTESTED, "observed": observed}
    status, content = client.request("POST", f"{path}/rollback", {"deployId": target})
    observed["rollback_status"] = status
    if status != 201:
        refused = status in _REFUSED
        observed["error"] = (
            f"render: the rollback was refused (HTTP {status})"
            if refused
            else "render: it is unknown whether the rollback started; check the dashboard"
        )
        if status == 400:  # how Render answers a target that cannot be rolled back to
            observed["error"] += (
                ". A free build artifact expires after 7 days; to redeploy the commit instead, "
                "run 'kernvix deploy up --commit' yourself"
            )
        return _finish(planned, mode, "failed" if refused else "unknown", **known)
    try:
        new_id = json.loads(content)["id"]
    except (ValueError, KeyError, TypeError, RecursionError):
        new_id = None
    if not (isinstance(new_id, str) and render._DEPLOY_ID.fullmatch(new_id)) or new_id == target:
        observed["error"] = "render: the rollback has no new deploy ID; check the dashboard"
        return _finish(planned, mode, "unknown", **known)

    observed["deploy_id"] = new_id
    deadline = time.monotonic() + wait_s
    healthy = render._follow(client, path, commit, observed, deadline, wait_s, poll_s, sleep)
    recovered = (
        observed.get("commit") == commit
        and healthy
        and observed.get("without_token_status") == 401
        and "error" not in observed  # set for anything that failed or came too late
    )
    if recovered:
        outcome = "succeeded"
    elif "error" not in observed and observed["status"] in ("live", *render._FAILED):
        outcome = "failed"
    else:
        outcome = "unknown"
    return _finish(planned, mode, outcome, **known)


def down(
    planned: RecoveryRecord,
    *,
    api_key: str,
    confirm: str | None,
    transport: _http.Transport | None = None,
    wait_s: float = 120.0,
    poll_s: float = 5.0,
    sleep: Callable[[float], None] = time.sleep,
) -> RecoveryRecord:
    """Delete one service, then require the API to say it is gone."""
    render._check_waits(wait_s, poll_s)
    if transport is _http.send:
        transport = None
    assert planned.action == "down" and planned.service_name is not None
    if confirm != planned.service_id:
        raise DeploymentError(
            "render: refused. Deleting cannot be undone: repeat the service ID with --confirm"
        )
    client, mode = _client(api_key, transport)
    path = f"/services/{planned.service_id}"
    service = _same_service(client, planned)
    details = service.get("serviceDetails")
    if service.get("name") != planned.service_name:
        raise DeploymentError("render: refused, the service has another name")
    if service.get("type") != "web_service":
        raise DeploymentError("render: refused, the service is not a web service")
    if not isinstance(details, dict) or details.get("plan") != "free":
        raise DeploymentError(
            "render: refused, the service is not confirmed to be on the free plan"
        )
    if service.get("suspended") not in ("not_suspended", "suspended"):
        raise DeploymentError("render: refused, the state of the service is not recognised")

    observed: dict[str, Any] = {}
    known: dict[str, Any] = {"service_plan": "free", "observed": observed}
    status, _ = client.request("DELETE", path)
    observed["delete_status"] = status
    if status in _REFUSED and status != 404:  # gone already, or never visible: unknown
        observed["error"] = "render: the deletion was refused"
        return _finish(planned, mode, "failed", **known)

    deadline = time.monotonic() + wait_s
    for _ in range(math.ceil(wait_s / poll_s) + 1):  # a bound even if no time seems to pass
        after, _ = client.request("GET", path)
        in_time = time.monotonic() < deadline
        observed["after_status"] = after
        if after != 200 or status != 204 or not render._pause(deadline, poll_s, sleep):
            break
    if status == 204 and after in (404, 410) and in_time:
        return _finish(planned, mode, "succeeded", **known)
    if status == 204 and after == 200:
        observed["error"] = "render: the service is still there; check the dashboard"
        return _finish(planned, mode, "failed", **known)
    if status == 204 and after in (404, 410):
        observed["error"] = "render: the confirmation arrived after the wait ended"
        return _finish(planned, mode, "unknown", **known)
    observed["error"] = "render: it is unknown whether the service was deleted; check the dashboard"
    return _finish(planned, mode, "unknown", **known)
