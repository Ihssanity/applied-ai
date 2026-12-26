"""Deadlines, draining at shutdown, settings precedence, key collisions and numeric range."""

import asyncio
import json
import logging
import sys
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from test_http import app, lifespan, request

from applied_ai import App, Usage, current_run
from applied_ai.cli import main
from applied_ai.config import load_config
from applied_ai.errors import ConfigError

SETTINGS = ("PORT", "APPLIED_AI_TIMEOUT_SECONDS", "APPLIED_AI_LOG_LEVEL", "APPLIED_AI_LOG_FORMAT")


@pytest.fixture(autouse=True)
def clean(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in SETTINGS:
        monkeypatch.delenv(name, raising=False)


def outcomes(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.outcome for r in caplog.records if r.getMessage() == "run finished"]  # type: ignore[attr-defined]


def post(asgi: Any, body: bytes = b"1") -> Any:
    return request(asgi, "POST", "/invoke", body)


async def until(condition: Callable[[], object]) -> None:
    async with asyncio.timeout(10):
        while not condition():
            await asyncio.sleep(0.005)


# 1. An expired deadline is a 504, whatever the handler does with its cancellation


@pytest.mark.parametrize("ending", ["stops", "returns", "raises"])
def test_an_expired_async_request_is_answered_before_its_cleanup_ends(
    ending: str, caplog: pytest.LogCaptureFixture
) -> None:
    calls: list[object] = []
    unhandled: list[object] = []

    async def scenario() -> None:
        loop = asyncio.get_running_loop()
        loop.set_exception_handler(lambda loop, context: unhandled.append(context))
        release, ended = asyncio.Event(), asyncio.Event()
        safety = loop.call_later(2, release.set)

        async def late(payload: object) -> str:
            calls.append(payload)
            try:
                await asyncio.sleep(60)
            except asyncio.CancelledError:
                try:
                    await release.wait()
                    if ending == "returns":
                        return "late"
                    if ending == "raises":
                        raise ValueError("sk-secret-late") from None
                    raise
                finally:
                    ended.set()
            return "never"

        status, body, _ = await post(app(late, http_timeout_s=0.05).asgi())
        assert (status, body["error"]) == (504, "timeout") and body["run_id"]
        assert not release.is_set(), "the answer waited for the cleanup"
        release.set()
        safety.cancel()
        await ended.wait()
        await until(lambda: outcomes(caplog))

    with caplog.at_level(logging.INFO, logger="applied_ai"):
        asyncio.run(scenario())
    assert outcomes(caplog) == ["timeout"]
    assert len(calls) == 1 and unhandled == []


@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "blocks-the-loop"])
def test_a_result_that_arrives_after_the_deadline_is_not_published(
    is_async: bool, caplog: pytest.LogCaptureFixture
) -> None:
    def slow(payload: object) -> str:
        time.sleep(0.2)
        return "late"

    async def blocking(payload: object) -> str:
        return slow(payload)

    async def scenario() -> None:
        service = app(blocking if is_async else slow, http_timeout_s=0.05)
        status, body, _ = await post(service.asgi())
        assert (status, body["error"]) == (504, "timeout")
        await service.shutdown()

    with caplog.at_level(logging.INFO, logger="applied_ai"):
        asyncio.run(scenario())
    assert outcomes(caplog) == ["timeout"]


def test_the_handlers_own_timeout_before_the_deadline_is_a_handler_error() -> None:
    async def provider(payload: object) -> None:
        raise TimeoutError("provider")

    status, body, _ = asyncio.run(post(app(provider, http_timeout_s=30).asgi()))
    assert (status, body["error"]) == (500, "handler_error")


def test_cancelling_the_request_cancels_the_handler(caplog: pytest.LogCaptureFixture) -> None:
    seen: list[str] = []

    async def forever(payload: object) -> None:
        seen.append("start")
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            seen.append("cancelled")
            raise

    async def scenario() -> None:
        service = app(forever, http_timeout_s=30)
        waiting = asyncio.create_task(post(service.asgi()))
        await until(lambda: seen)
        waiting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiting
        await service.shutdown()
        assert current_run() is None

    with caplog.at_level(logging.INFO, logger="applied_ai"):
        asyncio.run(scenario())
    assert seen == ["start", "cancelled"] and outcomes(caplog) == ["cancelled"]


def test_a_request_that_expired_while_waiting_for_a_thread_never_runs() -> None:
    release = threading.Event()
    calls: list[int] = []

    def slow(number: int) -> None:
        calls.append(number)
        release.wait(10)

    async def scenario() -> None:
        asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(1))
        service = app(slow, http_timeout_s=0.05)
        asgi = service.asgi()
        first, second = await asyncio.gather(post(asgi, b"1"), post(asgi, b"2"))
        assert (first[0], second[0]) == (504, 504)
        release.set()
        await service.shutdown()

    asyncio.run(scenario())
    assert calls == [1]


# 2. The cleanup hook runs after the work it cleans up for


@pytest.mark.parametrize("fails", [False, True], ids=["returns", "raises"])
def test_shutdown_waits_for_a_thread_the_client_gave_up_on(fails: bool) -> None:
    release = threading.Event()
    events: list[str] = []

    def slow(payload: object) -> None:
        events.append("start")
        release.wait(10)
        events.append("finish")
        if fails:
            raise ValueError("sk-secret")

    service = app(slow, http_timeout_s=0.05, on_shutdown=lambda: events.append("hook"))
    other = app(on_shutdown=lambda: events.append("other hook"))

    async def scenario() -> None:
        asgi = service.asgi()
        assert (await post(asgi))[0] == 504
        stop = asyncio.create_task(lifespan(asgi, "shutdown"))
        await asyncio.sleep(0.05)
        await asyncio.wait_for(other.shutdown(), 5)  # another App is not held up
        assert not stop.done() and "hook" not in events
        release.set()
        assert (await stop)[0]["type"] == "lifespan.shutdown.complete"

    asyncio.run(scenario())
    assert events == ["start", "other hook", "finish", "hook"]
    assert not service._outstanding


def test_shutdown_waits_for_async_cleanup_left_by_a_504() -> None:
    events: list[str] = []

    async def scenario() -> None:
        release = asyncio.Event()

        async def handler(payload: object) -> None:
            try:
                await asyncio.sleep(60)
            finally:
                await release.wait()
                events.append("cleaned")

        service = app(handler, http_timeout_s=0.05, on_shutdown=lambda: events.append("hook"))
        safety = asyncio.get_running_loop().call_later(2, release.set)
        assert (await post(service.asgi()))[0] == 504
        stop = asyncio.create_task(service.shutdown())
        await asyncio.sleep(0.05)
        assert events == [] and not stop.done()
        release.set()
        safety.cancel()
        await stop
        assert not service._outstanding

    asyncio.run(scenario())
    assert events == ["cleaned", "hook"]


def test_shutdown_waits_for_a_thread_left_by_a_cancelled_ainvoke() -> None:
    release = threading.Event()
    events: list[str] = []

    def slow(payload: object) -> None:
        events.append("start")
        release.wait(10)
        events.append("finish")

    service = app(slow, on_shutdown=lambda: events.append("hook"))

    async def scenario() -> None:
        call = asyncio.create_task(service.ainvoke(1))
        await until(lambda: events)
        call.cancel()
        with pytest.raises(asyncio.CancelledError):
            await call
        stop = asyncio.create_task(service.shutdown())
        await asyncio.sleep(0.05)
        assert events == ["start"] and not stop.done()
        release.set()
        await stop

    asyncio.run(scenario())
    assert events == ["start", "finish", "hook"]


def test_finished_work_is_released() -> None:
    service = app()

    async def scenario() -> None:
        asgi = service.asgi()
        for _ in range(3):
            assert (await post(asgi, b"{}"))[0] == 200
        await asyncio.sleep(0)
        assert not service._outstanding

    asyncio.run(scenario())


# 3. Each setting is checked where it takes effect

SERVICE = """
from applied_ai import App

app = App(lambda payload: payload, name="scratch", version="1", http_timeout_s={timeout})
"""


@pytest.fixture
def cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., Any]:
    """``applied-ai run`` in this process, with a server that only records its settings."""
    uvicorn = pytest.importorskip("uvicorn")
    from applied_ai import _asgi

    seen: dict[str, Any] = {}
    build = _asgi.asgi_app

    def recording(app: App, **options: Any) -> Any:
        seen["timeout_s"] = options["timeout_s"]
        return build(app, **options)

    class Server:
        started = True

        def __init__(self, config: Any) -> None:
            seen["port"] = config.port

        def run(self) -> None:
            pass

    monkeypatch.setattr(_asgi, "asgi_app", recording)
    monkeypatch.setattr(uvicorn, "Server", Server)
    monkeypatch.setattr("applied_ai._logging.configure", lambda level, style: None)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "path", list(sys.path))

    def run(*args: str, timeout: float | None = None, file: str = "") -> tuple[int, Any]:
        seen.clear()
        (tmp_path / "scratch.py").write_text(SERVICE.format(timeout=timeout), encoding="utf-8")
        (tmp_path / "applied-ai.toml").write_text(file, encoding="utf-8")
        (tmp_path / "input.json").write_text("1", encoding="utf-8")
        monkeypatch.delitem(sys.modules, "scratch", raising=False)
        monkeypatch.setattr(sys, "dont_write_bytecode", True)
        return main(["run", "scratch:app", *args]), (seen.get("port"), seen.get("timeout_s"))

    return run


@pytest.mark.parametrize(
    ("args", "timeout", "environment", "file", "effective"),
    [
        ((), None, {}, "", (8000, 30.0)),
        ((), None, {}, "port = 1111\ntimeout_s = 5", (1111, 5.0)),
        (
            (),
            None,
            {"PORT": "2222", "APPLIED_AI_TIMEOUT_SECONDS": "7"},
            'port = "bad"\ntimeout_s = -1',
            (2222, 7.0),
        ),
        (
            ("--port", "3333"),
            10,
            {"PORT": "sk-secret", "APPLIED_AI_TIMEOUT_SECONDS": "sk-secret"},
            'port = "bad"\ntimeout_s = -1',
            (3333, 10.0),
        ),
    ],
    ids=["default", "file", "environment", "argument"],
)
def test_serving_checks_only_the_value_that_wins(
    cli: Callable[..., Any],
    monkeypatch: pytest.MonkeyPatch,
    args: tuple[str, ...],
    timeout: float | None,
    environment: dict[str, str],
    file: str,
    effective: tuple[int, float],
) -> None:
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    assert cli(*args, timeout=timeout, file=file) == (0, effective)


@pytest.mark.parametrize("name", ["PORT", "APPLIED_AI_TIMEOUT_SECONDS"])
def test_an_invalid_value_that_wins_still_exits_2_unquoted(
    cli: Callable[..., Any],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    name: str,
) -> None:
    monkeypatch.setenv(name, "sk-secret")
    for args in ((), ("--input", "input.json")):
        assert cli(*args)[0] == 2
        err = capsys.readouterr().err
        assert name in err and "sk-secret" not in err


def test_one_shot_prefers_the_apps_timeout(
    cli: Callable[..., Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("APPLIED_AI_TIMEOUT_SECONDS", "sk-secret")
    assert cli("--input", "input.json", timeout=10)[0] == 0


def test_a_mounted_adapter_reads_only_its_timeout(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "applied-ai.toml").write_text('log_level = "bad"', encoding="utf-8")
    monkeypatch.setenv("PORT", "sk-secret")
    app().asgi()
    monkeypatch.setenv("APPLIED_AI_TIMEOUT_SECONDS", "sk-secret")
    app(http_timeout_s=10).asgi()
    with pytest.raises(ConfigError, match="APPLIED_AI_TIMEOUT_SECONDS") as caught:
        app().asgi()
    assert "sk-secret" not in str(caught.value)


# 4. Keys that collide once they are JSON

COLLIDING = [
    {1: "A", "1": "B"},
    {"outer": [{True: 1, "true": 2}]},
    [{"a": {None: 1, "null": 2}}],
]


@pytest.mark.parametrize("value", COLLIDING, ids=["top", "nested", "deeper"])
@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
def test_colliding_keys_are_refused_both_ways(value: Any, is_async: bool) -> None:
    calls: list[object] = []

    def echo(payload: object) -> object:
        calls.append(payload)
        return payload

    def produce(payload: object) -> object:
        return value

    async def echo_async(payload: object) -> object:
        return echo(payload)

    async def produce_async(payload: object) -> object:
        return value

    taking = app(echo_async if is_async else echo)
    with pytest.raises(ConfigError, match=r"^payload"):
        taking.invoke(value)
    with pytest.raises(ConfigError, match=r"^payload"):
        asyncio.run(taking.ainvoke(value))
    assert calls == []
    giving = app(produce_async if is_async else produce)
    with pytest.raises(ConfigError, match=r"^handler"):
        giving.invoke(1)
    status, body, _ = asyncio.run(post(giving.asgi()))
    assert (status, body["error"]) == (500, "invalid_output")
    assert app(echo).invoke({1: (2,)}).output == {"1": [2]}


# 5. Numbers that JSON cannot carry


def strict(data: bytes) -> Any:
    def refuse(constant: str) -> None:
        raise AssertionError(f"not JSON: {constant}")

    return json.loads(data, parse_constant=refuse)


async def raw(asgi: Any) -> tuple[int, Any]:
    sent: list[Any] = []

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"1"}

    async def send(message: Any) -> None:
        sent.append(message)

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/invoke",
        "headers": [(b"content-type", b"application/json")],
    }
    await asgi(scope, receive, send)
    return sent[0]["status"], strict(sent[1]["body"])


def reporting(*reports: dict[str, Any], swallow: bool = False) -> App:
    def handler(payload: object) -> None:
        run = current_run()
        assert run is not None
        for report in reports:
            try:
                run.add_usage(**report)
            except ConfigError:
                if not swallow:
                    raise

    return app(handler)


@pytest.mark.parametrize(
    "reports",
    [
        [{"cost_usd": 1e308}, {"cost_usd": 1e308}],
        [{"input_tokens": 2**62}, {"input_tokens": 2**62}],
        [{"cost_usd": 10**400}],
        [{"input_tokens": 10**400}],
        [{"output_tokens": 10**400}],
    ],
    ids=["cost-total", "token-total", "cost", "input", "output"],
)
def test_usage_out_of_range_is_a_controlled_error(
    reports: list[dict[str, Any]], caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger="applied_ai"):
        with pytest.raises(ConfigError):
            reporting(*reports).invoke(1)
        status, body = asyncio.run(raw(reporting(*reports).asgi()))
    assert (status, body["error"]) == (500, "handler_error")
    assert outcomes(caplog) == ["error", "error"]


def test_a_refused_report_leaves_that_total_unknown() -> None:
    big = {"cost_usd": 1e308, "input_tokens": 1}
    result = reporting(big, big, big, swallow=True).invoke(1)
    assert result.usage == Usage(3, None, None, ())
    status, body = asyncio.run(raw(reporting(big, big, swallow=True).asgi()))
    assert status == 200 and body["usage"]["cost_usd"] is None


def test_large_but_representable_usage_is_kept() -> None:
    result = reporting({"cost_usd": 1e308, "input_tokens": 2**63 - 1}).invoke(1)
    assert result.usage == Usage(2**63 - 1, None, 1e308, ())


def test_a_timeout_too_large_for_a_float_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    huge = "9" * 400
    (tmp_path / "applied-ai.toml").write_text(f"timeout_s = {huge}", encoding="utf-8")
    with pytest.raises(ConfigError, match="timeout_s"):
        load_config()
    assert main(["doctor"]) == 2
    out = capsys.readouterr().out
    assert "timeout_s" in out and "999999" not in out and "Traceback" not in out
    with pytest.raises(ConfigError, match="http_timeout_s"):
        app(http_timeout_s=10**400)
