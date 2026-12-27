"""Cases found by the independent review of M5."""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import logging
import os
import subprocess
import sys
import threading
import time
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest
import test_deploy
from test_deploy import KEY, pushed, repository
from test_events import EVENT, RESULT, events
from test_operations import lines
from test_recovery import (
    COMMIT,
    DOWN,
    NAME,
    OTHER,
    REPO,
    SERVICE,
    Render,
    back,
    remove,
    rollback_args,
)

from kernvix import App, _commands, _http, _logging, cli, current_run
from kernvix.deployment import render as deployment_render
from kernvix.errors import ConfigError, HandlerTimeout
from kernvix.providers import GroqProvider, ModelRequest, ModelResponse

__all__ = ["events", "repository"]  # fixtures

# --- 1. a model name from the provider is not a log identifier ---

GROQ_KEY = "gsk_synthetic_test_secret"


@pytest.mark.parametrize(
    ("configured", "reported", "logged"),
    [
        ("test-model", "test-model", "test-model"),
        ("test-model", GROQ_KEY, "unrecognized"),
        ("test-model", "hunter2", "unrecognized"),  # the prompt, sent back
        ("test-model", "another-model", "unrecognized"),
        ("test-model", "two words", "unrecognized"),
        (GROQ_KEY, GROQ_KEY, "unrecognized"),  # the key pasted where the model belongs
        (f"x-{GROQ_KEY}", f"x-{GROQ_KEY}", "unrecognized"),
    ],
)
def test_only_the_configured_model_name_is_logged(
    configured: str, reported: str, logged: str, caplog: pytest.LogCaptureFixture
) -> None:
    answer = {
        "model": reported,
        "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 1, "completion_tokens": 2},
    }

    def transport(*_: object) -> tuple[int, Mapping[str, str], bytes]:
        return 200, {}, json.dumps(answer).encode()

    model = GroqProvider(model=configured, api_key=GROQ_KEY, transport=transport)
    responses: list[ModelResponse] = []

    def handler(prompt: str) -> str:
        responses.append(model.generate(ModelRequest(prompt=prompt)))
        return responses[-1].text

    with caplog.at_level(logging.DEBUG, "kernvix"):
        result = App(handler, name="a", version="1").invoke("hunter2")
    (finished,) = lines(caplog)
    assert finished["models"] == logged
    written = json.dumps(finished) + _logging._Text().format(caplog.records[0])
    assert f"models={logged}" in written
    assert GROQ_KEY not in written and "hunter2" not in written
    # What the provider said is still what the caller gets.
    assert responses[0].model == reported
    assert result.usage is not None and result.usage.models == (reported,)


# --- 2. a handler that was cancelled did not finish, whatever it does next ---


def usage_of(finished: dict[str, Any]) -> tuple[Any, ...]:
    names = ("outcome", "usage", "input_tokens", "output_tokens", "cost_usd")
    return tuple(finished.get(name) for name in names)


def spend() -> None:
    run = current_run()
    assert run is not None
    run.add_usage(input_tokens=10, output_tokens=20, cost_usd=0.1)


@pytest.mark.parametrize("cleanup", ["escapes", "returns", "raises", "uncancels"])
def test_a_timed_out_handler_is_incomplete_however_it_ends(
    cleanup: str, caplog: pytest.LogCaptureFixture
) -> None:
    async def handler(_: object) -> str:
        spend()
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            if cleanup == "escapes":
                raise
            if cleanup == "raises":
                raise ValueError("during cleanup") from None
            if cleanup == "uncancels":
                task = asyncio.current_task()
                assert task is not None
                task.uncancel()
        return "late"

    async def call() -> None:
        app = App(handler, name="a", version="1")
        with pytest.raises(HandlerTimeout):
            await app._ainvoke(None, "run-1", 0.2)  # long enough to start
        await app.shutdown()

    with caplog.at_level(logging.INFO, "kernvix"):
        asyncio.run(call())
    (finished,) = lines(caplog)
    assert finished["run_id"] == "run-1"
    assert usage_of(finished) == ("timeout", "incomplete", None, None, None)


@pytest.mark.parametrize("cleanup", ["returns", "raises"])
def test_a_cancellation_by_the_caller_is_not_lost_when_swallowed(
    cleanup: str, caplog: pytest.LogCaptureFixture
) -> None:
    async def call() -> None:
        started = asyncio.Event()

        async def handler(_: object) -> str:
            spend()
            started.set()
            try:
                await asyncio.sleep(60)
            except asyncio.CancelledError:
                if cleanup == "raises":
                    raise ValueError("during cleanup") from None
            return "late"

        task = asyncio.create_task(App(handler, name="a", version="1").ainvoke(None))
        await started.wait()
        task.cancel()
        with contextlib.suppress(ValueError):
            await task

    with caplog.at_level(logging.INFO, "kernvix"):
        asyncio.run(call())
    (finished,) = lines(caplog)
    assert usage_of(finished) == ("cancelled", "incomplete", None, None, None)


def test_cancellation_the_handler_uses_itself_is_not_an_interruption(
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def fails() -> None:
        raise ValueError

    async def handler(_: object) -> str:
        spend()
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(0.01):
                await asyncio.sleep(60)
        try:
            async with asyncio.TaskGroup() as group:
                group.create_task(fails())
                await asyncio.sleep(60)
        except* ValueError:
            pass
        return "done"

    with caplog.at_level(logging.INFO, "kernvix"):
        App(handler, name="a", version="1").invoke(None)
    (finished,) = lines(caplog)
    assert usage_of(finished) == ("ok", "complete", 10, 20, 0.1)


def test_a_plain_function_that_finishes_after_the_504_reports_its_totals(
    caplog: pytest.LogCaptureFixture,
) -> None:
    release = threading.Event()

    def handler(_: object) -> str:
        release.wait(5)
        spend()
        return "late"

    async def call() -> None:
        app = App(handler, name="a", version="1")
        with pytest.raises(HandlerTimeout):
            await app._ainvoke(None, "run-1", 0.2)
        release.set()
        await app.shutdown()

    with caplog.at_level(logging.INFO, "kernvix"):
        asyncio.run(call())
    (finished,) = lines(caplog)
    assert usage_of(finished) == ("timeout", "complete", 10, 20, 0.1)


# --- 3. evidence that arrives after the wait is not success ---


class Slow(Render):
    """The answer to one kind of request arrives late."""

    def __init__(self, late: str, **changes: Any) -> None:
        super().__init__(**changes)
        self.late = late

    def answer(self, method: str, url: str) -> Any:
        if url.endswith(self.late) and (self.deleted or self.rolled):
            time.sleep(0.06)
        return super().answer(method, url)


@pytest.mark.parametrize("gone", [404, 410])
def test_a_late_confirmation_of_a_deletion_is_unknown(gone: int) -> None:
    render = Slow(f"/{SERVICE}", after=(gone, {}))
    record = remove(render, wait_s=0.01, poll_s=0.1)
    assert (record.outcome, record.verified) == ("unknown", False)
    assert record.observed["after_status"] == gone and record.observed["delete_status"] == 204
    assert render.mutations() == 1


@pytest.mark.parametrize(
    ("changes", "outcome"),
    [({}, "unknown"), ({"remains": True}, "failed"), ({"after": (0, {})}, "unknown")],
)
def test_no_wait_at_all_never_succeeds(changes: dict[str, Any], outcome: str) -> None:
    render = Render(**changes)
    record = remove(render, wait_s=0)
    assert record.outcome == outcome and render.mutations() == 1
    assert len(render.calls) == 3


def test_a_late_healthy_rollback_is_unknown_not_failed_or_succeeded() -> None:
    render = Slow("/invoke")
    record = back(render, wait_s=0.01)
    assert (record.outcome, record.verified) == ("unknown", False)
    assert record.observed["without_token_status"] == 401 and render.mutations() == 1


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Time that passes only while sleeping."""
    now = [0.0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    return now


def test_a_sleep_that_reaches_the_deadline_allows_no_further_request(clock: list[float]) -> None:
    def sleep(seconds: float) -> None:
        clock[0] += seconds

    waits: dict[str, Any] = {"wait_s": 1.0, "poll_s": 0.5, "sleep": sleep}
    render = Render(remains=True)
    assert remove(render, **waits).outcome == "failed"
    assert [method for method, _ in render.sent()] == ["GET", "DELETE", "GET", "GET"]

    clock[0] = 0.0
    deploying = test_deploy.Render(statuses=["build_in_progress"])
    record = test_deploy.apply(deploying, **waits)
    assert record.observed["status"] == "build_in_progress" and not record.verified
    assert sum("/deploys/" in url for _, url, _, _ in deploying.calls) == 2
    assert len(deploying.posts()) == 1


# --- no new request once the wait is over ---

PHASES = ("status", "health", "auth")
ENDS = {"status": "/deploys/dep-new", "health": "/health", "auth": "/invoke"}


class Ticking(Render):
    """One phase of the follow-up takes ten seconds on the fake clock."""

    def __init__(self, clock: list[float], phase: str | None, **changes: Any) -> None:
        super().__init__(**changes)
        self.clock, self.phase = clock, phase

    def answer(self, method: str, url: str) -> Any:
        if self.rolled and self.phase is not None and url.endswith(ENDS[self.phase]):
            self.clock[0] += 10
        return super().answer(method, url)

    def followed(self) -> list[str]:
        """What was asked after the rollback was sent."""
        sent = [url for _, url in self.sent()]
        after = sent[sent.index(f"https://api.render.com/v1/services/{SERVICE}/rollback") + 1 :]
        return [phase for url in after for phase in PHASES if url.endswith(ENDS[phase])]


@pytest.mark.parametrize(
    ("late", "asked"),
    [
        ("status", ["status"]),
        ("health", ["status", "health"]),
        ("auth", ["status", "health", "auth"]),
    ],
)
def test_a_late_answer_starts_nothing_further(
    late: str, asked: list[str], clock: list[float]
) -> None:
    render = Ticking(clock, late)
    record = back(render, wait_s=5.0, poll_s=1.0)
    assert (record.outcome, record.verified) == ("unknown", False)
    assert render.followed() == asked and render.mutations() == 1
    assert "wait ended" in record.observed["error"]
    assert record.observed["status"] == "live"  # what was seen is kept


@pytest.mark.parametrize(
    "changes",
    [{"status": "update_failed"}, {"open": 200}],
    ids=["terminal status", "open service"],
)
def test_a_late_failure_is_unknown(changes: dict[str, Any], clock: list[float]) -> None:
    late = "status" if "status" in changes else "auth"
    assert back(Ticking(clock, late, **changes), wait_s=5.0, poll_s=1.0).outcome == "unknown"


@pytest.mark.parametrize(
    "changes",
    [{"version": OTHER}, {"health": (503, {"status": "ok", "version": COMMIT})}],
    ids=["wrong version", "unhealthy"],
)
def test_a_service_not_confirmed_healthy_is_not_invoked(
    changes: dict[str, Any], clock: list[float]
) -> None:
    def sleep(seconds: float) -> None:
        clock[0] += seconds

    render = Ticking(clock, None, **changes)
    record = back(render, wait_s=2.0, poll_s=1.0, sleep=sleep)
    assert record.outcome == "failed"  # seen in time
    assert render.followed() == ["status", "health", "health"]
    assert "without_token_status" not in record.observed


def test_an_in_time_recovery_still_succeeds_and_is_probed(clock: list[float]) -> None:
    render = Ticking(clock, None)
    record = back(render, wait_s=5.0, poll_s=1.0)
    assert record.outcome == "succeeded" and "error" not in record.observed
    assert render.followed() == ["status", "health", "auth"]


@pytest.mark.parametrize("status", ["live", "update_failed", "queued"])
def test_without_a_wait_one_status_is_read_and_nothing_else(
    status: str, clock: list[float]
) -> None:
    render = Ticking(clock, None, status=status)
    record = back(render, wait_s=0)
    assert record.outcome == "unknown" and render.followed() == ["status"]
    assert record.observed["status"] == status


@pytest.mark.parametrize(
    ("late", "asked"),
    [("/deploys/dep-1", 0), ("/health", 1), ("/invoke", 2), (None, 2)],
)
def test_a_deploy_starts_nothing_after_the_wait_either(
    late: str | None, asked: int, clock: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    render = test_deploy.Render(statuses=["live"])

    def ticking(*request: Any) -> Any:
        if late is not None and request[1].endswith(late):
            clock[0] += 10
        return render(*request)

    monkeypatch.setattr(deployment_render, "LIVE_APPLY_ENABLED", True)
    monkeypatch.setattr(_http, "send", ticking)
    record = deployment_render.deploy(
        deployment_render.plan(SERVICE, test_deploy.PUSHED),
        api_key=KEY,
        no_payment_method=True,
        wait_s=5.0,
        poll_s=1.0,
        sleep=lambda _: None,
    )
    probed = [url for _, url, _, _ in render.calls if url.startswith(test_deploy.URL)]
    assert len(probed) == asked and len(render.posts()) == 1
    assert record.verified is (late is None)


# --- 4. a closed stdout does not lose the record ---


def commands(head: str) -> dict[str, list[str]]:
    return {
        "up": ["deploy", "up", "svc:app"],
        "rollback": rollback_args(head),
        "down": DOWN,
    }


@pytest.mark.parametrize("name", ["up", "rollback", "down"])
def test_closed_stdout_still_writes_the_record(name: str, repository: Path) -> None:
    command = [sys.executable, "-u", "-m", "kernvix.cli", *commands(pushed(repository))[name]]
    command += ["--out", "record.json"]
    read, write = os.pipe()
    os.close(read)
    try:
        done = subprocess.run(
            command, cwd=repository, stdout=write, stderr=subprocess.PIPE, timeout=60
        )
    finally:
        os.close(write)
    assert done.returncode == 1 and b"Traceback" not in done.stderr, done.stderr
    record = json.loads((repository / "record.json").read_bytes())
    assert record["target"] == "render" and record["verified"] is False


class Closed(io.TextIOBase):
    def write(self, text: str) -> int:
        raise BrokenPipeError


def applied(name: str, head: str, render: Any, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """A command that reaches a stand-in as a live run would."""
    monkeypatch.setattr(deployment_render, "LIVE_APPLY_ENABLED", True)
    monkeypatch.setattr(_http, "send", render)
    monkeypatch.setenv("RENDER_API_KEY", KEY)
    extra = {
        "up": ["--service", SERVICE, "--apply", "--no-payment-method"],
        "rollback": ["--apply", "--no-payment-method"],
        "down": ["--apply", "--confirm", SERVICE],
    }
    return [*commands(head)[name], *extra[name]]


@pytest.fixture
def clone(monkeypatch: pytest.MonkeyPatch, repository: Path) -> Iterator[str]:
    head = pushed(repository)
    monkeypatch.chdir(repository)
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    monkeypatch.delitem(sys.modules, "svc", raising=False)
    yield head


def stand_in(name: str, head: str) -> test_deploy.Render | Render:
    """Accepts the change and then leaves its result unclear."""
    if name == "up":
        return test_deploy.Render(poll_error=500)
    if name == "down":
        return Render(delete=0)
    return Render(target=(200, {"commit": {"id": head}}), rollback=(500, {}))


@pytest.mark.parametrize("name", ["up", "rollback", "down"])
def test_an_unclear_result_is_saved_before_it_is_printed(
    name: str, clone: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    render = stand_in(name, clone)
    arguments = applied(name, clone, render, monkeypatch)
    monkeypatch.setattr(sys, "stdout", Closed())
    assert cli.main([*arguments, "--out", "record.json"]) == 1
    record = json.loads(Path("record.json").read_bytes())
    assert record["observed"] and not record["verified"]
    assert sum(m != "GET" and "api." in url for m, url, _, _ in render.calls) == 1


@pytest.mark.parametrize("name", ["up", "rollback", "down"])
def test_the_file_and_stdout_hold_the_same_record(
    name: str, clone: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main([*commands(clone)[name], "--out", "record.json"]) == 0
    assert capsys.readouterr().out == Path("record.json").read_text(encoding="utf-8")


def test_a_record_that_cannot_be_saved_is_still_printed(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    @contextlib.contextmanager
    def full(out: str | None) -> Iterator[Any]:
        def write(body: str) -> None:
            raise ConfigError("--out: cannot be written")

        yield write

    monkeypatch.setattr(_commands, "_record_file", full)
    assert cli.main(DOWN) == 2
    assert json.loads(capsys.readouterr().out)["action"] == "down"


# --- 5. no link anywhere above the record file ---


def directory_link(kind: str, at: Path, to: Path) -> None:
    if kind == "junction":
        if sys.platform != "win32":
            pytest.skip("junctions are a Windows feature")
        else:
            import _winapi

            _winapi.CreateJunction(str(to), str(at))
    else:
        try:
            os.symlink(to, at, target_is_directory=True)
        except OSError:
            pytest.skip("symbolic links are not available")


@pytest.mark.parametrize("kind", ["symlink", "junction"])
@pytest.mark.parametrize(
    "out",
    [
        "linked/record.json",
        "linked/sub/record.json",
        "outer/linked/sub/record.json",
        "gone/sub/record.json",
        "linked/../record.json",
    ],
)
def test_a_record_is_never_written_through_a_link(
    kind: str, out: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "actual" / "sub").mkdir(parents=True)
    (tmp_path / "outer").mkdir()
    directory_link(kind, tmp_path / "linked", tmp_path / "actual")
    directory_link(kind, tmp_path / "outer" / "linked", tmp_path / "actual")
    directory_link(kind, tmp_path / "gone", tmp_path / "actual" / "sub")
    if out.startswith("gone"):
        (tmp_path / "actual" / "sub").rmdir()
    render = Render()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(deployment_render, "LIVE_APPLY_ENABLED", True)
    monkeypatch.setattr(_http, "send", render)
    monkeypatch.setenv("RENDER_API_KEY", KEY)
    for name in (out, str(tmp_path / out)):
        assert cli.main([*DOWN, "--apply", "--confirm", SERVICE, "--out", name]) == 2
        assert cli.main([*DOWN, "--out", name]) == 2
    assert render.calls == []
    assert not list(tmp_path.rglob("record.json"))


def test_a_record_can_be_written_into_ordinary_nested_folders(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "a" / "b" / "c").mkdir(parents=True)
    monkeypatch.chdir(tmp_path)
    for name in ("a/b/c/relative.json", str(tmp_path / "a" / "b" / "absolute.json")):
        assert cli.main([*DOWN, "--out", name]) == 0
        record = json.loads(Path(name).read_bytes())
        assert (record["service_id"], record["service_name"]) == (SERVICE, NAME)
        assert record["repository"] == REPO


# --- 6. the duplicate-event example keeps its own copy ---


@pytest.mark.parametrize(
    "request_",
    [
        {"request_id": {"id": "REQ-002"}, "quote_required": True, "quote": None},
        {"request_id": "", "quote_required": True, "quote": None},
        {"request_id": "r", "quote_required": "yes", "quote": None},
        {"request_id": "r", "quote": None},
        {"request_id": "r", "quote_required": True},
        {"request_id": "r", "quote_required": True, "quote": ["q.pdf"]},
    ],
)
def test_a_malformed_request_has_no_effect(events: Any, request_: dict[str, object]) -> None:
    sent: list[object] = []
    inbox = events.Inbox(sent.append)
    for _ in range(2):
        with pytest.raises(ValueError, match="quote_required"):
            inbox.process({"event_id": "evt-1", "request": request_})
    assert sent == []
    assert inbox.process(EVENT) == RESULT  # nothing was remembered for the ID


def test_the_request_is_copied_before_it_is_used(
    events: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    event = json.loads(json.dumps(EVENT))
    real = events.handle

    def meddling(request: dict[str, object]) -> object:
        event["request"]["request_id"] = "changed while processing"
        return real(request)

    monkeypatch.setattr(events, "handle", meddling)
    assert events.Inbox(lambda _: None).process(event) == RESULT


def test_a_quote_may_be_left_out_when_none_is_required(events: Any) -> None:
    request = {"request_id": "r", "quote_required": False}
    found = events.Inbox(lambda _: None).process({"event_id": "e", "request": request})
    assert found == {"request_id": "r", "status": "Ready for review"}


def test_nobody_outside_can_change_the_recorded_answer(events: Any) -> None:
    sent: list[dict[str, object]] = []

    def effect(notice: dict[str, object]) -> None:
        sent.append(dict(notice))
        notice["status"] = "changed by the effect"

    inbox = events.Inbox(effect)
    event = json.loads(json.dumps(EVENT))
    first = inbox.process(event)
    first["request_id"] = "changed by the caller"
    assert inbox.process(event) == RESULT and sent == [RESULT]
