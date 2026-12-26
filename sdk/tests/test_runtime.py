"""App, run context, usage, configuration and what gets logged."""

import asyncio
import contextvars
import json
import logging
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

from applied_ai import App, RunResult, Usage, current_run
from applied_ai._logging import _Json, _Text
from applied_ai.config import Config, load_config
from applied_ai.errors import ConfigError, HandlerTimeout


def echo(payload: Any) -> Any:
    return payload


async def async_echo(payload: Any) -> Any:
    await asyncio.sleep(0)
    return payload


def app(handler: Callable[[Any], Any], **options: Any) -> App:
    return App(handler, name="t", version="1", **options)


@pytest.mark.parametrize("handler", [echo, async_echo], ids=["sync", "async"])
@pytest.mark.parametrize("value", [{"a": [1, 2.5, None, True]}, "مرحبا", 3, None, []])
def test_both_kinds_of_handler_return_the_same(handler: Callable[[Any], Any], value: Any) -> None:
    one = app(handler).invoke(value)
    two = asyncio.run(app(handler).ainvoke(value))
    assert isinstance(one, RunResult)
    assert one.output == two.output == value
    assert one.run_id != two.run_id
    assert one.latency_ms >= 0 and one.usage is None


def test_values_pass_through_json_and_are_detached() -> None:
    def change(payload: dict[str, Any]) -> tuple[Any, ...]:
        payload["seen"] = True
        return (payload["items"],)

    given = {"items": [1]}
    assert app(change).invoke(given).output == [[1]]
    assert given == {"items": [1]}
    assert app(echo).invoke({1: (2,)}).output == {"1": [2]}


@pytest.mark.parametrize("value", [object(), {1, 2}, float("nan"), float("inf")])
def test_values_that_are_not_json_are_refused(value: object) -> None:
    calls: list[object] = []

    def handler(payload: object) -> object:
        calls.append(payload)
        return value

    with pytest.raises(ConfigError, match=r"^payload"):
        app(handler).invoke(value)
    assert calls == []
    with pytest.raises(ConfigError, match=r"^handler"):
        app(handler).invoke(1)
    with pytest.raises(ConfigError, match=r"^handler"):
        asyncio.run(app(handler).ainvoke(1))


@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
def test_handler_exceptions_reach_the_caller_unchanged(is_async: bool) -> None:
    error = KeyError("quote")
    calls = []

    def fail(payload: object) -> None:
        calls.append(1)
        raise error

    async def fail_later(payload: object) -> None:
        fail(payload)

    wrapped = app(fail_later if is_async else fail)
    for call in (wrapped.invoke, lambda value: asyncio.run(wrapped.ainvoke(value))):
        with pytest.raises(KeyError) as caught:
            call({})
        assert caught.value is error
        assert current_run() is None
    assert len(calls) == 2  # never retried


def test_invoke_inside_a_running_event_loop() -> None:
    async def scenario() -> None:
        # A plain function simply runs, blocking the loop.
        assert app(echo).invoke(1).output == 1
        with pytest.raises(ConfigError, match="ainvoke"):
            app(async_echo).invoke(1)
        assert (await app(async_echo).ainvoke(1)).output == 1

    asyncio.run(scenario())


def test_a_callable_object_with_an_async_call_is_async() -> None:
    class Handler:
        async def __call__(self, payload: object) -> object:
            return payload

    assert app(Handler()).invoke(2).output == 2


def test_concurrent_runs_keep_their_own_context_and_usage() -> None:
    barrier = threading.Barrier(4, timeout=10)

    def handler(number: int) -> list[Any]:
        run = current_run()
        assert run is not None
        barrier.wait()  # all four are inside their handlers at once, in four threads
        run.add_usage(input_tokens=number, output_tokens=1, cost_usd=0.5, model=f"m{number}")
        barrier.wait()
        assert current_run() is run
        return [run.run_id, threading.get_ident()]

    async def scenario() -> list[RunResult]:
        service = app(handler)
        return await asyncio.gather(*(service.ainvoke(number) for number in range(4)))

    results = asyncio.run(scenario())
    assert len({result.run_id for result in results}) == 4
    for number, result in enumerate(results):
        assert result.output[0] == result.run_id  # the worker thread saw this run
        assert result.output[1] != threading.get_ident()
        assert result.usage == Usage(number, 1, 0.5, (f"m{number}",))


def test_usage_is_summed_and_never_guessed() -> None:
    def handler(reports: list[dict[str, Any]]) -> None:
        run = current_run()
        assert run is not None
        for report in reports:
            run.add_usage(**report)

    full = {"input_tokens": 3, "output_tokens": 2, "cost_usd": 0.25, "model": "a"}
    assert app(handler).invoke([]).usage is None
    assert app(handler).invoke([full, full]).usage == Usage(6, 4, 0.5, ("a",))
    partly = app(handler).invoke([full, {"input_tokens": 1, "model": "b"}]).usage
    assert partly == Usage(4, None, None, ("a", "b"))


@pytest.mark.parametrize(
    "report",
    [{"input_tokens": -1}, {"output_tokens": 1.5}, {"cost_usd": float("nan")}, {"model": 4}],
)
def test_nonsense_usage_is_refused(report: dict[str, Any]) -> None:
    def handler(payload: None) -> None:
        run = current_run()
        assert run is not None
        run.add_usage(**report)

    with pytest.raises(ConfigError):
        app(handler).invoke(None)


def test_context_is_reset_after_nesting_and_cancellation() -> None:
    seen: list[str] = []

    def inner(payload: None) -> str:
        run = current_run()
        assert run is not None
        return run.app_name

    def outer(payload: None) -> list[str]:
        before = current_run()
        name = App(inner, name="inner", version="1").invoke(None).output
        assert current_run() is before
        return [name, inner(None)]

    assert app(outer).invoke(None).output == ["inner", "t"]

    async def forever(payload: None) -> None:
        await asyncio.sleep(60)

    async def scenario() -> None:
        task = asyncio.create_task(app(forever).ainvoke(None))
        await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert current_run() is None
        with pytest.raises(HandlerTimeout):
            await app(forever)._ainvoke(None, timeout_s=0.01)
        assert current_run() is None

    asyncio.run(scenario())
    assert current_run() is None and seen == []


def test_a_thread_you_start_needs_the_context_copied() -> None:
    def handler(payload: None) -> list[bool]:
        with ThreadPoolExecutor(1) as pool:
            alone = pool.submit(current_run).result()
            copied = pool.submit(contextvars.copy_context().run, current_run).result()
        return [alone is None, copied is current_run()]

    assert app(handler).invoke(None).output == [True, True]


def test_the_handlers_own_timeout_is_not_reported_as_ours() -> None:
    def handler(payload: None) -> None:
        raise TimeoutError("provider")

    with pytest.raises(TimeoutError) as caught:
        asyncio.run(app(handler)._ainvoke(None, timeout_s=30))
    assert not isinstance(caught.value, HandlerTimeout)


def test_hooks_may_be_plain_or_async() -> None:
    calls = []

    async def stop() -> None:
        calls.append("stop")

    service = app(echo, on_startup=lambda: calls.append("start"), on_shutdown=stop)

    async def scenario() -> None:
        await service.startup()
        await service.shutdown()

    asyncio.run(scenario())
    assert calls == ["start", "stop"]


@pytest.mark.parametrize(
    ("options", "argument"),
    [
        ({"name": ""}, "name"),
        ({"version": "1\n2"}, "version"),
        ({"http_timeout_s": 0}, "http_timeout_s"),
        ({"http_timeout_s": True}, "http_timeout_s"),
    ],
)
def test_bad_arguments_are_named(options: dict[str, Any], argument: str) -> None:
    with pytest.raises(ConfigError, match=argument):
        App(echo, **{"name": "t", "version": "1", **options})
    with pytest.raises(ConfigError, match="handler"):
        App(None, name="t", version="1")  # type: ignore[arg-type]


# Configuration

FILE = 'port = 1111\ntimeout_s = 11\nlog_level = "error"\nlog_format = "json"\n'


def test_precedence_is_argument_environment_file_default(tmp_path: Path) -> None:
    assert load_config(environ={}, directory=tmp_path) == Config(8000, 30.0, "info", "text")
    (tmp_path / "applied-ai.toml").write_text(FILE, encoding="utf-8")
    assert load_config(environ={}, directory=tmp_path) == Config(1111, 11.0, "error", "json")
    environment = {
        "PORT": "2222",
        "APPLIED_AI_TIMEOUT_SECONDS": "2.5",
        "APPLIED_AI_LOG_LEVEL": "DEBUG",
        "APPLIED_AI_LOG_FORMAT": "text",
    }
    assert load_config(environ=environment, directory=tmp_path) == Config(2222, 2.5, "debug")
    chosen = load_config({"port": 3333}, environ=environment, directory=tmp_path)
    assert chosen.port == 3333
    empty = load_config({"port": None}, environ={"PORT": ""}, directory=tmp_path)
    assert empty.port == 1111


@pytest.mark.parametrize(
    ("environment", "content", "named"),
    [
        ({"PORT": "sk-very-secret"}, "", "PORT"),
        ({"PORT": "70000"}, "", "PORT"),
        ({"APPLIED_AI_TIMEOUT_SECONDS": "inf"}, "", "APPLIED_AI_TIMEOUT_SECONDS"),
        ({"APPLIED_AI_LOG_LEVEL": "sk-very-secret"}, "", "APPLIED_AI_LOG_LEVEL"),
        ({}, 'port = "sk-very-secret"', "port"),
        ({}, "timeout_s = -1", "timeout_s"),
        ({}, 'sk_key = "sk-very-secret"', "unknown setting"),
        ({}, 'log_level = "sk-very-secret', "not valid TOML"),
    ],
)
def test_configuration_errors_name_the_setting_not_the_value(
    environment: dict[str, str], content: str, named: str, tmp_path: Path
) -> None:
    (tmp_path / "applied-ai.toml").write_text(content, encoding="utf-8")
    with pytest.raises(ConfigError, match=named) as caught:
        load_config(environ=environment, directory=tmp_path)
    assert "very-secret" not in str(caught.value)


def test_dot_env_is_not_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / ".env").write_text("PORT=9999\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("PORT", raising=False)
    assert load_config().port == 8000


# Logs


@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
def test_logs_hold_identifiers_and_numbers_only(
    is_async: bool, caplog: pytest.LogCaptureFixture
) -> None:
    def handler(payload: dict[str, str]) -> str:
        run = current_run()
        assert run is not None
        run.add_usage(input_tokens=7, model="m")
        if payload["mode"] == "fail":
            raise ValueError("sk-secret-in-message")
        return "private answer"

    async def later(payload: dict[str, str]) -> str:
        return handler(payload)

    service = app(later if is_async else handler)
    with caplog.at_level(logging.INFO, logger="applied_ai"):
        good = service.invoke({"mode": "ok", "note": "private payload"})
        with pytest.raises(ValueError):
            service.invoke({"mode": "fail", "note": "private payload"})
    text = "\n".join(
        style.format(record) for record in caplog.records for style in (_Text(), _Json())
    )
    assert "private" not in text and "sk-secret" not in text and "Traceback" not in text
    assert f"run_id={good.run_id}" in text and "outcome=ok" in text and "input_tokens=7" in text
    assert "outcome=error error_type=ValueError" in text
    ok = json.loads(_Json().format(caplog.records[0]))
    assert (ok["level"], ok["app"], ok["models"]) == ("info", "t", "m")
    assert "output_tokens" not in ok and "cost_usd" not in ok


def test_importing_and_invoking_configure_no_handlers() -> None:
    app(echo).invoke(1)
    handlers = logging.getLogger("applied_ai").handlers
    assert [type(handler) for handler in handlers] == [logging.NullHandler]
