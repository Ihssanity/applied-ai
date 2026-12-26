"""Render deployment planning and applying, against a stand-in transport."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from kernvix import _http, cli
from kernvix.deployment import DeploymentRecord, LocalRevision, deploy, local_revision, plan
from kernvix.deployment import render as deployment_render
from kernvix.errors import ConfigError, DeploymentError

COMMIT = "a" * 40
OTHER = "b" * 40
KEY = "rnd-fake-key"
URL = "https://demo.onrender.com"
PUSHED = LocalRevision(COMMIT, uncommitted_changes=False, on_remote_tracking_branch=True)


class Render:
    """Answers as the documented API would. ``changes`` override parts of the answers."""

    def __init__(self, **changes: Any) -> None:
        self.changes = changes
        self.calls: list[tuple[str, str, dict[str, str], bytes | None]] = []

    def __call__(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        body: bytes | None,
        timeout_s: float,
    ) -> tuple[int, Mapping[str, str], bytes]:
        self.calls.append((method, url, dict(headers), body))
        given = self.changes
        if url == f"{URL}/health":
            healthy = {"status": "ok", "version": given.get("version", COMMIT)}
            status, answer = given.get("health", (200, healthy))
            if isinstance(answer, bytes):
                return status, {}, answer
        elif url == f"{URL}/invoke":
            status, answer = given.get("open", 401), {"error": "unauthorized"}
        elif method == "POST":
            status, answer = given.get("created", (201, {"id": "dep-1"}))
        elif "/deploys/" in url:
            if "poll_error" in given:
                return given["poll_error"], {}, b"sk-secret-upstream"
            statuses = given.setdefault("statuses", ["build_in_progress", "live"])
            current = statuses.pop(0) if len(statuses) > 1 else statuses[0]
            commit = {"id": given.get("commit", COMMIT)}
            found = given.get("deploy_id", "dep-1")
            status, answer = 200, {"id": found, "status": current, "commit": commit}
        else:
            details = {"plan": "free", "url": URL, **given.get("details", {})}
            service = {"type": "web_service", "suspended": "not_suspended"}
            status, answer = (
                given.get("status", 200),
                {
                    **service,
                    **given.get("service", {}),
                    "serviceDetails": details,
                },
            )
        return status, {}, json.dumps(answer).encode()

    def posts(self) -> list[str]:
        return [url for method, url, _, _ in self.calls if method == "POST" and "api." in url]


def apply(render: Render, **options: Any) -> DeploymentRecord:
    planned = plan("srv-abc123", options.pop("revision", PUSHED))
    merged: dict[str, Any] = {"api_key": KEY, "no_payment_method": True, "sleep": lambda _: None}
    return deploy(planned, transport=render, **{**merged, **options})


def test_a_plan_needs_no_network_or_credential() -> None:
    record = plan("<service-id>", PUSHED)
    assert (record.mode, record.verified, record.observed) == ("dry-run", False, {})
    assert record.intended_commit == COMMIT and record.service_plan is None
    posts = [r for r in record.requests if r["method"] == "POST" and "body" in r]
    assert posts == [
        {
            "method": "POST",
            "url": "https://api.render.com/v1/services/<service-id>/deploys",
            "body": {"commitId": COMMIT},
            "purpose": "deploy exactly this commit",
        }
    ]
    assert "authorization" not in json.dumps(record.to_dict()).lower()


@pytest.mark.parametrize("service", ["abc", "srv-ABC", "srv-a/../b", "srv-a?x=1", ""])
def test_the_service_id_cannot_change_the_address(service: str) -> None:
    with pytest.raises(ConfigError, match="--service"):
        plan(service, PUSHED)


def test_a_simulated_deploy_is_never_verified() -> None:
    render = Render()
    record = apply(render)
    assert (record.mode, record.verified, record.service_plan) == ("simulated", False, "free")
    assert record.observed["status"] == "live" and record.observed["commit"] == COMMIT
    assert record.observed["without_token_status"] == 401
    assert "cannot confirm" in record.payment_method
    saved = json.dumps(record.to_dict())
    assert KEY not in saved and "Bearer" not in saved
    assert render.posts() == ["https://api.render.com/v1/services/srv-abc123/deploys"]
    for _, url, headers, _ in render.calls:
        assert ("Authorization" in headers) == url.startswith("https://api.render.com/")


def test_a_live_record_is_verified_only_when_everything_matches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cases: list[tuple[dict[str, Any], bool]] = [
        ({}, True),
        ({"commit": OTHER}, False),
        ({"version": OTHER}, False),
        ({"open": 200}, False),
        ({"statuses": ["build_failed"]}, False),
        ({"poll_error": 500}, False),
    ]
    monkeypatch.setattr(deployment_render, "LIVE_APPLY_ENABLED", True)
    for changes, verified in cases:
        monkeypatch.setattr(_http, "send", Render(**changes))
        record = deploy(
            plan("srv-abc123", PUSHED),
            api_key=KEY,
            no_payment_method=True,
            wait_s=0.05,
            sleep=lambda _: None,
        )
        assert (record.mode, record.verified) == ("live", verified), changes
        assert "sk-secret" not in json.dumps(record.to_dict())


@pytest.mark.parametrize(
    ("options", "message"),
    [
        ({"no_payment_method": False}, "payment method"),
        ({"revision": LocalRevision(COMMIT, False, False)}, "push it first"),
        ({"api_key": ""}, "RENDER_API_KEY"),
        ({"api_key": "rnd key"}, "RENDER_API_KEY"),
    ],
)
def test_refusals_happen_before_any_request(options: dict[str, Any], message: str) -> None:
    render = Render()
    with pytest.raises((ConfigError, DeploymentError), match=message):
        apply(render, **options)
    assert render.calls == []


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"details": {"plan": "starter"}}, "free plan"),
        ({"details": {"plan": "0.5c-512mb"}}, "free plan"),
        ({"details": {"plan": None}}, "free plan"),
        ({"service": {"type": "background_worker"}}, "web service"),
        ({"service": {"suspended": "suspended"}}, "active"),
        ({"details": {"url": "https://evil.example"}}, "onrender.com"),
        ({"status": 401}, "HTTP 401"),
    ],
)
def test_a_service_not_confirmed_free_is_left_alone(changes: dict[str, Any], message: str) -> None:
    render = Render(**changes)
    with pytest.raises(DeploymentError, match=message):
        apply(render)
    assert render.posts() == []


@pytest.mark.parametrize(
    ("created", "message"),
    [
        ((202, {}), "queued"),
        ((402, {"message": "sk-secret-upstream"}), "HTTP 402"),
        ((500, {}), "HTTP 500"),
        ((201, {"id": "../x"}), "no ID"),
    ],
)
def test_the_deploy_request_is_sent_once(created: tuple[int, object], message: str) -> None:
    render = Render(created=created)
    with pytest.raises(DeploymentError, match=message) as caught:
        apply(render)
    assert len(render.posts()) == 1 and "sk-secret" not in str(caught.value)


def test_waiting_ends_and_keeps_what_is_known() -> None:
    record = apply(Render(statuses=["build_in_progress"]), wait_s=0)
    assert record.observed["status"] == "build_in_progress" and not record.verified
    assert "health_status" not in record.observed


def git(folder: Path, *arguments: str) -> None:
    identity = ("-c", "user.name=t", "-c", "user.email=t@example.invalid")
    subprocess.run(["git", *identity, *arguments], cwd=folder, check=True, capture_output=True)


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    git(tmp_path, "init", "-q")
    source = (
        "from kernvix import App\n"
        "open_app = App(str, name='a', version='1')\n"
        "app = App(str, name='a', version='1', http_token_env='QA_TOKEN')\n"
    )
    (tmp_path / "svc.py").write_text(source, encoding="utf-8")
    (tmp_path / ".gitignore").write_text("__pycache__/\n", encoding="utf-8")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "one")
    return tmp_path


def test_the_local_revision_is_reported_as_the_clone_knows_it(repository: Path) -> None:
    found = local_revision(directory=repository)
    assert len(found.commit) == 40
    assert not found.uncommitted_changes and not found.on_remote_tracking_branch
    git(repository, "update-ref", "refs/remotes/origin/main", "HEAD")
    (repository / "new.txt").write_text("x", encoding="utf-8")
    found = local_revision(found.commit, directory=repository)
    assert found.uncommitted_changes and found.on_remote_tracking_branch
    for bad in ("HEAD", "--all", "f" * 40):
        with pytest.raises(ConfigError):
            local_revision(bad, directory=repository)


def command(folder: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    environment = {
        name: value
        for name, value in os.environ.items()
        if name not in ("RENDER_API_KEY", "QA_TOKEN", "GROQ_API_KEY")
    }
    return subprocess.run(
        [sys.executable, "-m", "kernvix.cli", "deploy", "up", *arguments],
        cwd=folder,
        env=environment,
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_the_dry_run_command_needs_no_account(repository: Path) -> None:
    done = command(repository, "svc:app", "--out", "record.json")
    assert done.returncode == 0, done.stderr
    assert "DRY RUN" in done.stderr and "no remote-tracking branch" in done.stderr
    record = json.loads(done.stdout)
    assert record["mode"] == "dry-run" and record["verified"] is False
    assert json.loads((repository / "record.json").read_text(encoding="utf-8")) == record


def test_the_command_refuses_an_open_app_and_an_unconfirmed_apply(repository: Path) -> None:
    done = command(repository, "svc:open_app")
    assert done.returncode == 2 and "http_token_env" in done.stderr and done.stdout == ""
    done = command(repository, "svc:app", "--service", "srv-abc", "--apply")
    assert done.returncode == 2 and "payment method" in done.stderr and done.stdout == ""
    done = command(repository, "svc:app", "--apply", "--no-payment-method")
    assert done.returncode == 2 and "service ID" in done.stderr


def live(monkeypatch: pytest.MonkeyPatch, render: Render, **options: Any) -> DeploymentRecord:
    """The path a real run takes, with the sender replaced and the offline lock lifted."""
    monkeypatch.setattr(deployment_render, "LIVE_APPLY_ENABLED", True)
    monkeypatch.setattr(_http, "send", render)
    options = {"wait_s": 0.3, "poll_s": 0.1, "sleep": lambda _: None, **options}
    return deploy(plan("srv-abc123", PUSHED), api_key=KEY, no_payment_method=True, **options)


HEALTHY = {"status": "ok", "version": COMMIT}


@pytest.mark.parametrize(
    ("changes", "verified"),
    [
        ({}, True),
        ({"health": (503, {"status": "unavailable", "version": COMMIT})}, False),
        ({"health": (503, HEALTHY)}, False),
        ({"health": (200, {"status": "unavailable", "version": COMMIT})}, False),
        ({"health": (200, {"version": COMMIT})}, False),
        ({"health": (200, [HEALTHY])}, False),
        ({"health": (200, b"<html>sk-secret-upstream</html>")}, False),
        ({"version": OTHER}, False),
        ({"commit": OTHER}, False),
        ({"deploy_id": "dep-2"}, False),
        ({"open": 200}, False),
    ],
)
def test_verification_needs_a_healthy_answer_from_the_right_deploy(
    monkeypatch: pytest.MonkeyPatch, changes: dict[str, Any], verified: bool
) -> None:
    render = Render(**changes)
    record = live(monkeypatch, render)
    assert (record.mode, record.verified) == ("live", verified)
    assert len(render.posts()) == 1 and "sk-secret" not in json.dumps(record.to_dict())


def test_polling_stops_after_a_bounded_number_of_requests(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stuck: list[dict[str, Any]] = [{"statuses": ["build_in_progress"]}, {"health": (503, {})}]
    for changes in stuck:
        render = Render(**changes)
        record = live(monkeypatch, render, wait_s=0.5, poll_s=0.1)
        polled = [url for _, url, _, _ in render.calls if "/deploys/" in url or "/health" in url]
        assert not record.verified and len(polled) <= 8 and len(render.posts()) == 1


def test_a_check_that_finishes_after_the_deadline_is_not_verified(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    render = Render(statuses=["live"])

    def slow(*args: Any) -> Any:
        if args[1].endswith("/invoke"):
            time.sleep(0.3)
        return render(*args)

    monkeypatch.setattr(deployment_render, "LIVE_APPLY_ENABLED", True)
    monkeypatch.setattr(_http, "send", slow)
    record = deploy(
        plan("srv-abc123", PUSHED),
        api_key=KEY,
        no_payment_method=True,
        wait_s=0.2,
        sleep=lambda _: None,
    )
    assert record.observed["without_token_status"] == 401 and not record.verified


@pytest.mark.parametrize(
    "options",
    [
        {"wait_s": -1},
        {"wait_s": float("nan")},
        {"wait_s": float("inf")},
        {"wait_s": 3601},
        {"wait_s": "1"},
        {"wait_s": True},
        {"poll_s": 0},
        {"poll_s": -1},
        {"poll_s": float("nan")},
        {"poll_s": float("inf")},
        {"poll_s": 301},
        {"poll_s": None},
    ],
)
def test_wait_and_poll_must_be_sensible(options: dict[str, Any]) -> None:
    render = Render(statuses=["live"])
    with pytest.raises(ConfigError, match=next(iter(options))):
        apply(render, **options)
    assert render.calls == []


@pytest.mark.parametrize(
    "status",
    ["synthetic-private-upstream-value", "LIVE", "", 5, None, ["sk-secret"], {"s": "sk-secret"}],
)
def test_an_unknown_status_is_never_copied_into_the_record(status: object) -> None:
    record = apply(Render(statuses=[status]), wait_s=0)
    assert record.observed["status"] == "unrecognized" and not record.verified
    saved = json.dumps(record.to_dict())
    assert "sk-secret" not in saved and "synthetic-private" not in saved
    assert record.observed["commit"] == COMMIT  # well-formed fields are still useful


@pytest.mark.parametrize("status", ["queued", "update_failed", "live"])
def test_a_documented_status_is_kept(status: str) -> None:
    assert apply(Render(statuses=[status]), wait_s=0).observed["status"] == status


def test_cloud_changes_are_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    render = Render()
    monkeypatch.setattr(_http, "send", render)
    for transport in (None, render):
        if transport is render:
            monkeypatch.setattr(_http, "send", transport)  # the real sender, passed explicitly
        with pytest.raises(DeploymentError, match="disabled"):
            deploy(
                plan("srv-abc123", PUSHED),
                api_key=KEY,
                no_payment_method=True,
                transport=transport,
            )
    assert render.calls == []


def pushed(repository: Path) -> str:
    git(repository, "update-ref", "refs/remotes/origin/main", "HEAD")
    return local_revision(directory=repository).commit


def refused(done: subprocess.CompletedProcess[str]) -> None:
    assert done.returncode == 2 and "--out" in done.stderr
    assert "Traceback" not in done.stderr and done.stdout == ""


def test_a_fresh_record_file_is_written_once(repository: Path) -> None:
    assert command(repository, "svc:app", "--out", "record.json").returncode == 0
    first = (repository / "record.json").read_bytes()
    assert json.loads(first)["mode"] == "dry-run"
    refused(command(repository, "svc:app", "--out", "record.json"))
    assert (repository / "record.json").read_bytes() == first


@pytest.mark.parametrize("name", ["owned.txt", "svc.py", ".", "missing/record.json", "x\0y"])
def test_an_existing_or_unusable_path_is_left_alone(repository: Path, name: str) -> None:
    (repository / "owned.txt").write_text("user data", encoding="utf-8")
    before = (repository / "svc.py").read_bytes()
    if "\0" in name:
        return  # a NUL cannot be passed on a command line; covered in process below
    refused(command(repository, "svc:app", "--out", name))
    assert (repository / "owned.txt").read_text(encoding="utf-8") == "user data"
    assert (repository / "svc.py").read_bytes() == before


def test_a_hard_link_is_never_written_through(repository: Path) -> None:
    (repository / "owned.txt").write_text("user data", encoding="utf-8")
    os.link(repository / "owned.txt", repository / "linked.json")
    refused(command(repository, "svc:app", "--out", "linked.json"))
    assert (repository / "owned.txt").read_text(encoding="utf-8") == "user data"


@pytest.mark.parametrize("target", ["owned.txt", "nowhere.txt", "folder"])
def test_a_symbolic_link_is_refused(repository: Path, target: str) -> None:
    (repository / "owned.txt").write_text("user data", encoding="utf-8")
    (repository / "folder").mkdir()
    name = "link/record.json" if target == "folder" else "link"
    try:
        os.symlink(repository / target, repository / "link", target_is_directory=target == "folder")
    except OSError:
        pytest.skip("symbolic links are not available")
    refused(command(repository, "svc:app", "--out", name))
    assert (repository / "owned.txt").read_text(encoding="utf-8") == "user data"
    assert not (repository / "nowhere.txt").exists()
    assert list((repository / "folder").iterdir()) == []


def in_process(monkeypatch: pytest.MonkeyPatch, repository: Path, render: Render) -> None:
    monkeypatch.chdir(repository)
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    monkeypatch.delitem(sys.modules, "svc", raising=False)
    monkeypatch.setattr(deployment_render, "LIVE_APPLY_ENABLED", True)
    monkeypatch.setattr(_http, "send", render)
    monkeypatch.setenv("RENDER_API_KEY", KEY)


APPLY = ("deploy", "up", "svc:app", "--service", "srv-abc123", "--apply", "--no-payment-method")


def test_an_unusable_record_file_stops_the_deploy_before_any_request(
    monkeypatch: pytest.MonkeyPatch, repository: Path
) -> None:
    head = pushed(repository)
    (repository / "owned.txt").write_text("user data", encoding="utf-8")
    render = Render(version=head, commit=head)
    in_process(monkeypatch, repository, render)
    for name in ("owned.txt", "missing/record.json", "x\0y"):
        assert cli.main([*APPLY, "--out", name]) == 2
    assert render.calls == []
    assert (repository / "owned.txt").read_text(encoding="utf-8") == "user data"


def test_a_refused_deploy_leaves_no_record_file(
    monkeypatch: pytest.MonkeyPatch, repository: Path
) -> None:
    pushed(repository)
    render = Render(details={"plan": "starter"})
    in_process(monkeypatch, repository, render)
    assert cli.main([*APPLY, "--out", "record.json"]) == 2
    assert render.posts() == [] and not (repository / "record.json").exists()
