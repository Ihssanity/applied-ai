"""Run one ordinary Python handler: in process, from the command line or over HTTP.

A handler takes one JSON-compatible value and returns one. Input and output pass through JSON
on every path, so the same handler sees and returns the same values everywhere. Nothing is
retried, and no usage or cost is estimated.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import re
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass
from typing import Any
from uuid import uuid4

from kernvix._json import finite, unique_keys
from kernvix.errors import ConfigError, HandlerTimeout, _setting_error

__all__ = ["App", "Run", "RunResult", "Usage", "current_run"]

MAX_BODY_BYTES = 1024 * 1024
MAX_TOKENS = 2**63 - 1  # what a signed 64-bit reader of the JSON can hold
_logger = logging.getLogger("kernvix.runtime")
# A label given to add_usage is the caller's own; this only keeps free text out of a log line.
_MODEL_NAME = re.compile(r"[A-Za-z0-9._:/@-]{1,100}")
# Importing configures nothing; without this, errors would reach stderr on their own.
logging.getLogger("kernvix").addHandler(logging.NullHandler())


@dataclass(frozen=True)
class Usage:
    """What providers reported during one run.

    A total is None when any report left that number out: a partial sum would understate it.
    """

    input_tokens: int | None = None
    output_tokens: int | None = None
    cost_usd: float | None = None
    models: tuple[str, ...] = ()


@dataclass(frozen=True)
class RunResult:
    run_id: str
    output: Any
    latency_ms: float
    usage: Usage | None  # None when nothing was reported

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "output": self.output,
            "latency_ms": self.latency_ms,
            "usage": None if self.usage is None else asdict(self.usage),
        }


# The numbers one report may hold: accepted types and the largest run total.
_LIMITS: dict[str, tuple[tuple[type, ...], float]] = {
    "input_tokens": ((int,), MAX_TOKENS),
    "output_tokens": ((int,), MAX_TOKENS),
    "cost_usd": ((int, float), sys.float_info.max),
}


class Run:
    """The run in progress, as ``current_run()`` returns it."""

    def __init__(self, run_id: str, app_name: str, app_version: str) -> None:
        self.run_id = run_id
        self.app_name = app_name
        self.app_version = app_version
        self._reports: list[Usage] = []
        self._calls = 0  # provider calls under way: what they use is not known yet
        self._labels: list[str] = []  # the model names a log may show
        self._lock = threading.Lock()

    @contextmanager
    def _call(self) -> Iterator[None]:
        with self._lock:
            self._calls += 1
        try:
            yield
        finally:
            with self._lock:
                self._calls -= 1

    def add_usage(
        self,
        *,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        cost_usd: float | None = None,
        model: str | None = None,
    ) -> None:
        """Record what one model call reported. Pass None for what it did not report.

        A number, or a run total, that is negative or out of range raises ``ConfigError``. The
        report is kept with that number left out, so the total becomes unknown, not partial.
        ``model`` is also written to the run's log: pass a name you trust, not provider text.
        """
        self._record(model, model, input_tokens, output_tokens, cost_usd)

    def _record(
        self,
        model: str | None,
        label: str | None,
        input_tokens: int | None,
        output_tokens: int | None,
        cost_usd: float | None = None,
    ) -> None:
        """``add_usage``, where the name to log can differ from the name reported."""
        if model is not None and not isinstance(model, str):
            raise ConfigError("model: must be text or None")
        numbers: dict[str, Any] = {
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cost_usd": cost_usd,
        }
        refused = []
        with self._lock:
            for name, value in numbers.items():
                if value is None:
                    continue
                kinds, limit = _LIMITS[name]
                # Comparisons only: converting a huge int to float would overflow.
                valid = type(value) in kinds and 0 <= value <= limit
                if valid:
                    values = [getattr(report, name) for report in self._reports] + [value]
                    valid = None in values or sum(values) <= limit
                if not valid:
                    refused.append(name)
                    numbers[name] = None
            models = () if model is None else (model,)
            self._reports.append(Usage(**numbers, models=models))
            if label is not None:
                self._labels.append(label)
        if refused:
            raise ConfigError(f"{refused[0]}: the value or the run total is out of range")

    @property
    def usage(self) -> Usage | None:
        with self._lock:
            reports, under_way = list(self._reports), self._calls
        if under_way:
            reports.append(Usage())  # makes every total unknown
        if not reports:
            return None

        def total(name: str) -> Any:
            values = [getattr(report, name) for report in reports]
            return None if None in values else sum(values)

        models = dict.fromkeys(model for report in reports for model in report.models)
        return Usage(
            total("input_tokens"), total("output_tokens"), total("cost_usd"), tuple(models)
        )


_CURRENT: ContextVar[Run | None] = ContextVar("kernvix_run", default=None)


def current_run() -> Run | None:
    """The run this code is part of, or None outside one.

    It follows ``await``, tasks and ``asyncio.to_thread``. A thread you start yourself needs
    ``contextvars.copy_context()``.
    """
    return _CURRENT.get()


def _parse_json(data: bytes) -> Any:
    """Strict JSON from outside the process. Raises ValueError without quoting the input."""
    try:
        return json.loads(
            data.decode("utf-8"),
            object_pairs_hook=unique_keys,
            parse_float=finite,
            parse_constant=finite,
        )
    except (ValueError, RecursionError):
        raise ValueError("not a valid JSON value") from None


def _json_copy(value: Any) -> Any:
    """What the value looks like after a trip through JSON, detached from the original.

    Keys that differ in Python but not in JSON, such as 1 and "1", are refused.
    """
    return json.loads(json.dumps(value, allow_nan=False), object_pairs_hook=unique_keys)


class _InvalidOutput(ConfigError):
    pass


def _output(value: Any) -> Any:
    if inspect.iscoroutine(value):
        value.close()  # a plain function handed back a coroutine; do not leave it dangling
    try:
        return _json_copy(value)
    except (TypeError, ValueError, RecursionError):
        raise _InvalidOutput("handler: returned a value that is not JSON-compatible") from None


def _payload(value: Any) -> Any:
    try:
        return _json_copy(value)
    except (TypeError, ValueError, RecursionError):
        raise ConfigError("payload: not a JSON-compatible value") from None


class _Caller:
    """Whoever waits for a run that can outlive them, and why they stopped waiting."""

    def __init__(self, timeout_s: float | None) -> None:
        self.deadline = None if timeout_s is None else time.monotonic() + timeout_s
        self.gave_up: str | None = None  # "timeout" or "cancelled"
        self.cancelled_handler = False  # an async handler that had started was cancelled
        self._started = False
        self._lock = threading.Lock()  # the handler starting and the caller leaving: one wins

    def start(self) -> bool:
        """Claim the handler call. False once the caller has given up or the time is up."""
        with self._lock:
            self._started = self.check() is None
            return self._started

    def give_up(self, why: str) -> bool:
        """Stop waiting. True when the handler has not started, and now never will."""
        with self._lock:
            self.gave_up = self.gave_up or why
            return not self._started

    def check(self) -> str | None:
        if self.gave_up is None and self.deadline is not None and time.monotonic() >= self.deadline:
            self.gave_up = "timeout"
        return self.gave_up


async def _call_hook(hook: Callable[[], object] | None) -> None:
    if hook is not None:
        result = hook()
        if inspect.isawaitable(result):
            await result


class App:
    """One handler with a name, a version and three ways to call it.

    ``http_timeout_s`` applies to HTTP requests only. Left as None it comes from
    ``KERNVIX_TIMEOUT_SECONDS``, then ``kernvix.toml``, then 30 seconds.
    ``http_token_env`` names an environment variable holding a bearer token. With it, ``POST
    /invoke`` answers 401 without that token, and serving refuses to start when the variable is
    unset or shorter than 16 characters. ``GET /health`` stays open.
    ``on_startup`` and ``on_shutdown`` take no arguments and may be async. The server and
    ``kernvix run`` call them; other callers use ``startup()`` and ``shutdown()``.
    """

    def __init__(
        self,
        handler: Callable[[Any], Any],
        *,
        name: str,
        version: str,
        http_timeout_s: float | None = None,
        http_token_env: str | None = None,
        on_startup: Callable[[], object] | None = None,
        on_shutdown: Callable[[], object] | None = None,
    ) -> None:
        if not callable(handler):
            raise _setting_error("handler: must be callable")
        for argument, value in (("name", name), ("version", version)):
            if not isinstance(value, str) or not value or not value.isprintable():
                raise _setting_error(f"{argument}: must be non-empty printable text")
        if http_timeout_s is not None and not (
            type(http_timeout_s) in (int, float) and 0 < http_timeout_s <= sys.float_info.max
        ):
            raise _setting_error("http_timeout_s: must be a positive number")
        if http_token_env is not None and not (
            isinstance(http_token_env, str) and http_token_env.isidentifier()
        ):
            raise _setting_error("http_token_env: must be the name of an environment variable")
        self.name = name
        self.version = version
        self.http_timeout_s = http_timeout_s
        self.http_token_env = http_token_env
        self._handler = handler
        self._is_async = inspect.iscoroutinefunction(handler) or inspect.iscoroutinefunction(
            getattr(handler, "__call__", None)  # noqa: B004 - an object with an async __call__
        )
        self._on_startup = on_startup
        self._on_shutdown = on_shutdown
        # Runs that may still be working after their caller stopped waiting.
        self._outstanding: set[asyncio.Task[RunResult]] = set()

    async def startup(self) -> None:
        await _call_hook(self._on_startup)

    async def shutdown(self) -> None:
        """Wait for handler work still running on this event loop, then call ``on_shutdown``.

        That covers HTTP requests and plain functions started by ``ainvoke``, also after a 504
        or a cancellation. Work that never returns keeps this waiting, and the hook unrun.
        """
        loop, current = asyncio.get_running_loop(), asyncio.current_task()
        while pending := [
            task
            for task in self._outstanding.copy()
            if task.get_loop() is loop and task is not current
        ]:
            await asyncio.wait(pending)
        await _call_hook(self._on_shutdown)

    def invoke(self, payload: Any) -> RunResult:
        """Call the handler now. Its exceptions reach you unchanged; there is no timeout.

        A plain function runs in this thread, also inside a running event loop, which it then
        blocks. An async handler gets its own event loop, so inside a running one use
        ``await app.ainvoke(payload)``.
        """
        if self._is_async:
            try:
                asyncio.get_running_loop()
            except RuntimeError:
                return asyncio.run(self.ainvoke(payload))
            raise ConfigError("invoke: an event loop is running; use 'await app.ainvoke(...)'")
        data = _payload(payload)
        with self._run(None) as (run, started):
            return self._result(run, started, self._handler(data))

    async def ainvoke(self, payload: Any) -> RunResult:
        """Like ``invoke``. A plain function runs in a worker thread."""
        return await self._ainvoke(payload)

    def asgi(self, *, max_body_bytes: int = MAX_BODY_BYTES) -> Any:
        """An ASGI application serving ``POST /invoke`` and ``GET /health``.

        A host that mounts it must call ``startup()`` and ``shutdown()`` itself.
        """
        from kernvix._asgi import asgi_app
        from kernvix.config import load_config

        timeout_s = self.http_timeout_s
        if timeout_s is None:
            timeout_s = load_config(only=("timeout_s",)).timeout_s
        if type(max_body_bytes) is not int or max_body_bytes < 1:
            raise ConfigError("max_body_bytes: must be a positive integer")
        return asgi_app(self, timeout_s=timeout_s, max_body_bytes=max_body_bytes)

    async def _ainvoke(
        self, payload: Any, run_id: str | None = None, timeout_s: float | None = None
    ) -> RunResult:
        data = _payload(payload)
        if self._is_async and timeout_s is None:  # nothing to outlive: run it in this task
            return await self._execute(data, run_id, None)
        caller = _Caller(timeout_s)
        task = asyncio.create_task(self._execute(data, run_id, caller))
        self._outstanding.add(task)
        task.add_done_callback(self._finished)
        try:
            await asyncio.wait({task}, timeout=timeout_s)
        except asyncio.CancelledError:
            self._abandon(task, caller, "cancelled")
            raise
        if not task.done():
            self._abandon(task, caller, "timeout")
        if caller.gave_up == "timeout":
            raise HandlerTimeout("the handler did not finish in time")
        return task.result()

    def _abandon(self, task: asyncio.Task[RunResult], caller: _Caller, why: str) -> None:
        # A started thread cannot be stopped, and cancelling its task would only lose track of
        # it. Work still queued for a thread is dropped, so shutdown does not wait for the queue.
        unstarted = caller.give_up(why)
        if unstarted or self._is_async:
            caller.cancelled_handler = not unstarted  # the handler may undo the task's own count
            task.cancel()

    def _finished(self, task: asyncio.Task[RunResult]) -> None:
        self._outstanding.discard(task)
        if not task.cancelled():
            task.exception()  # seen, and logged by the run; nobody may be left to take it

    async def _execute(self, data: Any, run_id: str | None, caller: _Caller | None) -> RunResult:
        with self._run(run_id, caller) as (run, started):
            if self._is_async:  # the loop may reach this task only after the time is up
                output = await self._handler(data) if caller is None or caller.start() else None
            else:  # to_thread carries the context
                output = await asyncio.to_thread(self._call_if_awaited, data, caller)
            return self._result(run, started, output)

    def _call_if_awaited(self, data: Any, caller: _Caller | None) -> Any:
        if caller is not None and not caller.start():
            return None  # given up while still waiting for a thread: do not start now
        return self._handler(data)

    def _result(self, run: Run, started: float, output: Any) -> RunResult:
        output = _output(output)
        latency = round((time.perf_counter() - started) * 1000, 3)
        return RunResult(run.run_id, output, latency, run.usage)

    @contextmanager
    def _run(
        self, run_id: str | None, caller: _Caller | None = None
    ) -> Iterator[tuple[Run, float]]:
        run = Run(run_id or uuid4().hex, self.name, self.version)
        token = _CURRENT.set(run)
        started = time.perf_counter()
        outcome, error_type, interrupted = "ok", None, False
        # An async handler can swallow a cancellation; the task still counts the request.
        task = asyncio.current_task() if self._is_async else None
        cancels = 0 if task is None else task.cancelling()
        try:
            yield run, started
        except asyncio.CancelledError:
            outcome, interrupted = "cancelled", True
            raise
        except BaseException as error:
            outcome, error_type = "error", type(error).__name__
            raise
        finally:
            _CURRENT.reset(token)
            if task is not None and task.cancelling() > cancels:
                outcome, interrupted = "cancelled", True
            interrupted = interrupted or (caller is not None and caller.cancelled_handler)
            # A run nobody got the result of is never logged as a success.
            outcome = (caller and caller.check()) or outcome
            reported = run.usage
            usage = reported or Usage()
            # A cancelled handler may have had a call under way that never reported.
            tokens = (None, None) if interrupted else (usage.input_tokens, usage.output_tokens)
            if interrupted:
                state = "incomplete"
            elif reported is None:
                state = "not_reported"
            else:
                state = "incomplete" if None in tokens else "complete"
            models = dict.fromkeys(
                m if _MODEL_NAME.fullmatch(m) else "unrecognized" for m in run._labels
            )
            # Identifiers and numbers only: never the payload, the output or an error message.
            levels = {"ok": logging.INFO, "cancelled": logging.WARNING, "timeout": logging.WARNING}
            _logger.log(
                levels.get(outcome, logging.ERROR),
                "run finished",
                extra={
                    "run_id": run.run_id,
                    "app": self.name,
                    "app_version": self.version,
                    "outcome": outcome,
                    "error_type": error_type,
                    "latency_ms": round((time.perf_counter() - started) * 1000, 3),
                    "models": ",".join(models) or None,
                    "usage": state,  # about the token counts; a cost is often never reported
                    "input_tokens": tokens[0],
                    "output_tokens": tokens[1],
                    "cost_usd": None if interrupted else usage.cost_usd,
                },
            )
