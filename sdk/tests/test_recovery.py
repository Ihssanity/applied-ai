"""Rollback and cleanup, against a stand-in transport."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
from test_deploy import KEY, URL, git, repository

from kernvix import _http, cli
from kernvix.deployment import _recovery
from kernvix.deployment import render as deployment_render
from kernvix.errors import ConfigError, DeploymentError

__all__ = ["repository"]  # the fixture

COMMIT, OTHER = "a" * 40, "b" * 40
SERVICE, NAME, REPO = "srv-abc123", "demo", "https://github.com/me/demo"
API = f"https://api.render.com/v1/services/{SERVICE}"
EXAMPLES = Path(__file__).resolve().parents[2] / "examples"


class Render:
    """One service that was rolled forward to ``OTHER``; ``changes`` override the answers."""

    def __init__(self, **changes: Any) -> None:
        self.changes: dict[str, Any] = changes
        self.calls: list[tuple[str, str, dict[str, str], bytes | None]] = []
        self.rolled = self.deleted = False

    def __call__(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        body: bytes | None,
        timeout_s: float,
    ) -> tuple[int, Mapping[str, str], bytes]:
        self.calls.append((method, url, dict(headers), body))
        status, answer = self.answer(method, url)  # a status and a JSON value or bytes
        if status == 0:
            raise OSError("sk-secret-upstream")
        return status, {}, answer if isinstance(answer, bytes) else json.dumps(answer).encode()

    def answer(self, method: str, url: str) -> Any:
        given = self.changes
        if url == f"{URL}/health":
            if not self.rolled:
                return given.get("before", (200, {"status": "ok", "version": OTHER}))
            healthy = {"status": "ok", "version": given.get("version", COMMIT)}
            return given.get("health", (200, healthy))
        if url == f"{URL}/invoke":
            return given.get("open", 401), {}
        if method == "DELETE":
            status = given.get("delete", 204)
            self.deleted = status == 204 and not given.get("remains")
            return status, b"sk-secret-upstream" if status != 204 else b""
        if url == f"{API}/rollback":
            self.rolled = True
            return given.get("rollback", (201, {"id": "dep-new"}))
        if url == f"{API}/deploys/dep-old":
            target = {"id": "dep-old", "status": "deactivated", "commit": {"id": COMMIT}}
            status, extra = given.get("target", (200, {}))
            return status, {**target, **extra}
        if url == f"{API}/deploys/dep-new":
            found = {"id": "dep-new", "status": given.get("status", "live")}
            return 200, {**found, "commit": {"id": given.get("commit", COMMIT)}}
        assert url == API, url
        if self.deleted:
            return given.get("after", (404, {}))
        details = {"plan": "free", "url": URL, **given.get("details", {})}
        service = {
            "id": SERVICE,
            "name": NAME,
            "repo": REPO,
            "type": "web_service",
            "suspended": "not_suspended",
            "autoDeploy": "no",
            **given.get("service", {}),
        }
        return given.get("get", 200), {**service, "serviceDetails": details}

    def sent(self) -> list[tuple[str, str]]:
        return [(method, url) for method, url, _, _ in self.calls]

    def mutations(self) -> int:
        return sum(m in ("POST", "DELETE") and u.startswith(API) for m, u in self.sent())


def back(render: Render, **options: Any) -> _recovery.RecoveryRecord:
    planned = _recovery.plan_rollback(SERVICE, REPO, "dep-old", COMMIT)
    merged: dict[str, Any] = {"api_key": KEY, "no_payment_method": True, "sleep": lambda _: None}
    merged |= {"wait_s": 0.3, "poll_s": 0.1, **options}
    return _recovery.rollback(planned, transport=render, **merged)


def remove(render: Render, **options: Any) -> _recovery.RecoveryRecord:
    planned = _recovery.plan_down(SERVICE, NAME, REPO)
    merged: dict[str, Any] = {"api_key": KEY, "confirm": SERVICE, "sleep": lambda _: None}
    merged |= {"wait_s": 0.3, "poll_s": 0.1, **options}
    return _recovery.down(planned, transport=render, **merged)


def clean(record: _recovery.RecoveryRecord) -> bool:
    saved = json.dumps(record.to_dict())
    return KEY not in saved and "Bearer" not in saved and "sk-secret" not in saved


def test_a_simulated_rollback_makes_these_requests_in_order_and_is_never_verified() -> None:
    render = Render()
    record = back(render)
    assert (record.mode, record.outcome, record.verified) == ("simulated", "succeeded", False)
    assert render.sent() == [
        ("GET", API),
        ("GET", f"{API}/deploys/dep-old"),
        ("GET", f"{URL}/health"),
        ("POST", f"{API}/rollback"),
        ("GET", f"{API}/deploys/dep-new"),
        ("GET", f"{URL}/health"),
        ("POST", f"{URL}/invoke"),
    ]
    assert render.calls[3][3] == b'{"deployId": "dep-old"}'
    assert record.observed["previous_version"] == OTHER
    assert record.observed["health_version"] == record.observed["commit"] == COMMIT
    assert record.observed["without_token_status"] == 401 and clean(record)
    for _, url, headers, _ in render.calls:
        assert ("Authorization" in headers) == url.startswith("https://api.render.com/")


@pytest.mark.parametrize(
    "changes",
    [
        {"get": 401},
        {"get": 404},
        {"get": 0},
        {"service": {"id": "srv-other"}},
        {"service": {"repo": "https://github.com/me/another"}},
        {"service": {"repo": None}},
        {"service": {"type": "static_site"}},
        {"service": {"suspended": "suspended"}},
        {"service": {"autoDeploy": "yes"}},
        {"service": {"autoDeploy": None}},
        {"details": {"plan": "starter"}},
        {"details": {"plan": None}},
        {"target": (404, {})},
        {"target": (403, {})},
        {"target": (200, {"id": "dep-else"})},
        {"target": (200, {"commit": {"id": OTHER}})},
        {"target": (200, {"commit": None})},
        {"target": (200, {"status": "live"})},
        {"target": (200, {"status": "build_failed"})},
        {"target": (200, {"status": "sk-secret"})},
        {"before": (200, {"status": "ok", "version": COMMIT})},
    ],
)
def test_a_rollback_that_cannot_be_confirmed_changes_nothing(changes: dict[str, Any]) -> None:
    render = Render(**changes)
    with pytest.raises(DeploymentError) as caught:
        back(render)
    assert render.mutations() == 0 and "sk-secret" not in str(caught.value)


@pytest.mark.parametrize("before", [(0, {}), (503, b"starting"), (200, [1])])
def test_a_broken_service_can_still_be_rolled_back(before: tuple[int, Any]) -> None:
    record = back(Render(before=before))
    assert record.outcome == "succeeded" and record.observed["previous_version"] is None


@pytest.mark.parametrize(
    ("changes", "outcome"),
    [
        ({"rollback": (400, {"message": "sk-secret-upstream"})}, "failed"),
        ({"rollback": (403, {})}, "failed"),
        ({"rollback": (429, {})}, "failed"),
        ({"rollback": (0, {})}, "unknown"),
        ({"rollback": (500, {})}, "unknown"),
        ({"rollback": (202, {})}, "unknown"),
        ({"rollback": (201, {})}, "unknown"),
        ({"rollback": (201, b"<html>")}, "unknown"),
        ({"rollback": (201, {"id": "dep-old"})}, "unknown"),
        ({"rollback": (201, {"id": "../x"})}, "unknown"),
        ({"status": "update_failed"}, "failed"),
        ({"status": "build_in_progress"}, "unknown"),
        ({"status": "sk-secret"}, "unknown"),
        ({"commit": OTHER}, "failed"),
        ({"version": OTHER}, "failed"),
        ({"health": (503, {"status": "ok", "version": COMMIT})}, "failed"),
        ({"health": (0, {})}, "failed"),
        ({"open": 200}, "failed"),
        ({"open": 0}, "failed"),
    ],
)
def test_only_the_named_version_healthy_and_closed_is_recovery(
    changes: dict[str, Any], outcome: str
) -> None:
    render = Render(**changes)
    record = back(render)
    assert (record.outcome, record.verified) == (outcome, False)
    assert render.mutations() == 1 and clean(record)


@pytest.mark.parametrize(
    ("status", "outcome"), [(401, "failed"), (429, "failed"), (409, "unknown")]
)
def test_only_an_ineligible_target_suggests_redeploying(status: int, outcome: str) -> None:
    record = back(Render(rollback=(status, {})))
    assert record.outcome == outcome and "deploy up" not in record.observed["error"]


def test_a_refused_rollback_names_the_explicit_alternative_and_does_not_take_it() -> None:
    render = Render(rollback=(400, {}))
    record = back(render)
    assert "deploy up --commit" in record.observed["error"]
    assert not [url for _, url in render.sent() if url == f"{API}/deploys"]


def test_a_simulated_cleanup_deletes_one_service_and_checks_it_is_gone() -> None:
    render = Render()
    record = remove(render)
    assert (record.mode, record.outcome, record.verified) == ("simulated", "succeeded", False)
    assert render.sent() == [("GET", API), ("DELETE", API), ("GET", API)]
    assert SERVICE in record.removes[0] and record.not_touched and clean(record)


def test_a_suspended_free_service_can_be_removed() -> None:
    assert remove(Render(service={"suspended": "suspended"})).outcome == "succeeded"


@pytest.mark.parametrize(
    "changes",
    [
        {"get": 401},
        {"get": 404},
        {"get": 0},
        {"service": {"id": "srv-other"}},
        {"service": {"name": "another"}},
        {"service": {"repo": "https://github.com/me/another"}},
        {"service": {"type": "background_worker"}},
        {"service": {"suspended": "unknown"}},
        {"details": {"plan": "starter"}},
        {"details": {"plan": None}},
    ],
)
def test_a_service_that_is_not_exactly_the_named_one_is_not_deleted(
    changes: dict[str, Any],
) -> None:
    render = Render(**changes)
    with pytest.raises(DeploymentError):
        remove(render)
    assert render.mutations() == 0


@pytest.mark.parametrize(
    ("changes", "outcome"),
    [
        ({"delete": 401}, "failed"),
        ({"delete": 403}, "failed"),
        ({"delete": 404}, "unknown"),
        ({"delete": 500}, "unknown"),
        ({"delete": 0}, "unknown"),
        ({"delete": 200}, "unknown"),
        ({"remains": True}, "failed"),
        ({"after": (401, {})}, "unknown"),
        ({"after": (403, {})}, "unknown"),
        ({"after": (500, {})}, "unknown"),
        ({"after": (0, {})}, "unknown"),
        ({"after": (410, {})}, "succeeded"),
    ],
)
def test_only_an_accepted_and_confirmed_deletion_succeeds(
    changes: dict[str, Any], outcome: str
) -> None:
    render = Render(**changes)
    record = remove(render)
    assert (record.outcome, record.verified) == (outcome, False)
    assert render.mutations() == 1 and clean(record)


def test_waiting_for_a_deletion_is_bounded() -> None:
    render = Render(remains=True)
    assert remove(render).outcome == "failed" and len(render.calls) <= 8


@pytest.mark.parametrize("confirm", [None, "", "srv-other", "demo"])
def test_cleanup_needs_the_service_id_repeated(confirm: str | None) -> None:
    render = Render()
    with pytest.raises(DeploymentError, match="--confirm"):
        remove(render, confirm=confirm)
    assert render.calls == []


def test_a_rollback_needs_the_payment_statement_and_a_key() -> None:
    render = Render()
    with pytest.raises(DeploymentError, match="payment method"):
        back(render, no_payment_method=False)
    for call in (back, remove):
        with pytest.raises(ConfigError, match="RENDER_API_KEY"):
            call(render, api_key="")
    with pytest.raises(ConfigError, match="wait_s"):
        back(render, wait_s=-1)
    assert render.calls == []


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        (("srv-a/..", REPO, "dep-1", COMMIT), "--service"),
        ((SERVICE, "https://token@github.com/me/demo", "dep-1", COMMIT), "--repo"),
        ((SERVICE, "me/demo", "dep-1", COMMIT), "--repo"),
        ((SERVICE, REPO, "dep-1/..", COMMIT), "--deploy"),
        ((SERVICE, REPO, "latest", COMMIT), "--deploy"),
        ((SERVICE, REPO, "dep-1", "abc123"), "--commit"),
    ],
)
def test_a_rollback_plan_needs_exact_identifiers(
    arguments: tuple[str, str, str, str], message: str
) -> None:
    with pytest.raises(ConfigError, match=message):
        _recovery.plan_rollback(*arguments)


@pytest.mark.parametrize("name", ["", "a\nb", "x" * 101])
def test_a_cleanup_plan_needs_the_name(name: str) -> None:
    with pytest.raises(ConfigError, match="--name"):
        _recovery.plan_down(SERVICE, name, REPO)


def test_the_repository_is_compared_without_case_or_suffix() -> None:
    assert remove(Render(service={"repo": "https://github.com/Me/Demo.git"})).outcome == "succeeded"


def test_live_recovery_is_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    render = Render()
    monkeypatch.setattr(_http, "send", render)
    for transport in (None, render):  # the real sender, however it is passed
        with pytest.raises(DeploymentError, match="disabled"):
            _recovery.rollback(
                _recovery.plan_rollback(SERVICE, REPO, "dep-old", COMMIT),
                api_key=KEY,
                no_payment_method=True,
                transport=transport,
            )
        with pytest.raises(DeploymentError, match="disabled"):
            _recovery.down(
                _recovery.plan_down(SERVICE, NAME, REPO),
                api_key=KEY,
                confirm=SERVICE,
                transport=transport,
            )
    assert render.calls == []


def rollback_args(commit: str) -> list[str]:
    target = ["--service", SERVICE, "--repo", REPO]
    return ["deploy", "rollback", *target, "--deploy", "dep-old", "--commit", commit]


DOWN = ["deploy", "down", "--service", SERVICE, "--name", NAME, "--repo", REPO]


def command(folder: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    environment = {k: v for k, v in os.environ.items() if k != "RENDER_API_KEY"}
    return subprocess.run(
        [sys.executable, "-m", "kernvix.cli", *arguments],
        cwd=folder,
        env=environment,
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_the_commands_are_dry_runs_and_refuse_to_apply(repository: Path) -> None:
    git(repository, "tag", "one")
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repository, capture_output=True, text=True, check=True
    ).stdout.strip()
    for arguments, extra in ((rollback_args(head), ["--no-payment-method"]), (DOWN, [])):
        done = command(repository, *arguments, "--out", f"{arguments[1]}.json")
        assert done.returncode == 0 and "DRY RUN" in done.stderr, done.stderr
        record = json.loads(done.stdout)
        assert (record["mode"], record["outcome"], record["verified"]) == (
            "dry-run",
            "planned",
            False,
        )
        confirm = ["--confirm", SERVICE] if arguments[1] == "down" else []
        done = command(repository, *arguments, *confirm, *extra, "--apply", "--out", "new.json")
        assert done.returncode == 2 and "disabled" in done.stderr and done.stdout == ""
        assert not (repository / "new.json").exists()
        again = command(repository, *arguments, "--out", f"{arguments[1]}.json")
        assert again.returncode == 2 and "--out" in again.stderr
    done = command(repository, *rollback_args(OTHER))
    assert done.returncode == 2 and "commit" in done.stderr


@pytest.mark.parametrize("apply", [False, True])
def test_no_request_is_made_by_the_commands(
    apply: bool, monkeypatch: pytest.MonkeyPatch, repository: Path
) -> None:
    render = Render()
    monkeypatch.setattr(_http, "send", render)
    monkeypatch.setenv("RENDER_API_KEY", KEY)
    monkeypatch.chdir(repository)
    extra = ["--apply", "--confirm", SERVICE] if apply else []
    assert cli.main([*DOWN, *extra]) == (2 if apply else 0)
    assert render.calls == []


def test_an_unusable_record_file_stops_before_any_request(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    render = Render()
    monkeypatch.setattr(deployment_render, "LIVE_APPLY_ENABLED", True)
    monkeypatch.setattr(_http, "send", render)
    monkeypatch.setenv("RENDER_API_KEY", KEY)
    (tmp_path / "owned.txt").write_text("user data", encoding="utf-8")
    out = str(tmp_path / "owned.txt")
    assert cli.main([*DOWN, "--apply", "--confirm", SERVICE, "--out", out]) == 2
    assert render.calls == [] and Path(out).read_text(encoding="utf-8") == "user data"


def test_the_rehearsal_writes_only_simulated_records(tmp_path: Path) -> None:
    script = EXAMPLES / "protected-qa" / "rehearse_recovery.py"
    done = subprocess.run(
        [sys.executable, str(script), str(tmp_path / "records")],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    found = {
        path.stem: json.loads(path.read_text(encoding="utf-8"))
        for path in (tmp_path / "records").iterdir()
    }
    assert {name: record["outcome"] for name, record in found.items()} == {
        "rollback": "succeeded",
        "rollback-wrong-version": "failed",
        "down": "succeeded",
        "down-no-answer": "unknown",
    }
    assert {(record["mode"], record["verified"]) for record in found.values()} == {
        ("simulated", False)
    }
    assert "refused" in done.stdout
