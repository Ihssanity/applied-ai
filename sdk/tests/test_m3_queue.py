"""Work that has not started yet when its caller gives up must never start."""

from __future__ import annotations

import asyncio
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar

import pytest
from test_http import app, request

from kernvix import current_run


async def until(event: threading.Event) -> None:
    async with asyncio.timeout(3):
        while not event.is_set():
            await asyncio.sleep(0.005)


def test_expired_async_work_does_not_start(caplog: pytest.LogCaptureFixture) -> None:
    seen: list[object] = []

    async def handler(value: object) -> None:
        seen.append(value)

    async def scenario() -> None:
        service = app(handler, http_timeout_s=0.03)
        adapter = service.asgi()
        # Simulate a competing callback already ahead of the handler in the ready queue.
        asyncio.get_running_loop().call_soon(time.sleep, 0.12)
        status, body, _ = await request(adapter, "POST", "/invoke", b"1")
        await service.shutdown()
        assert (status, body["error"]) == (504, "timeout")
        assert seen == []
        finished = [r for r in caplog.records if r.message == "run finished"]
        assert [(r.__dict__["run_id"], r.__dict__["outcome"]) for r in finished] == [
            (body["run_id"], "timeout")
        ]

    with caplog.at_level("INFO", logger="kernvix"):
        asyncio.run(scenario())


@pytest.mark.parametrize("gives_up", ["timeout", "cancel"])
def test_abandoned_queued_work_does_not_tie_shutdown_to_another_app(gives_up: str) -> None:
    entered, release = threading.Event(), threading.Event()
    events: list[str] = []

    def hold(value: object) -> None:
        entered.set()
        release.wait(10)

    def queued(value: object) -> None:
        events.append("ran")

    async def scenario() -> None:
        loop = asyncio.get_running_loop()
        loop.set_default_executor(ThreadPoolExecutor(1))
        unhandled: list[object] = []
        loop.set_exception_handler(lambda _, context: unhandled.append(context))
        first = app(hold)
        second = app(queued, http_timeout_s=0.05, on_shutdown=lambda: events.append("hook"))
        busy = asyncio.create_task(first.ainvoke(1))
        try:
            await until(entered)
            if gives_up == "timeout":
                status, _, _ = await request(second.asgi(), "POST", "/invoke", b"2")
                assert status == 504
            else:
                waiting = asyncio.create_task(second.ainvoke(2))
                await asyncio.sleep(0.05)
                waiting.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await waiting
            stop = asyncio.create_task(second.shutdown())
            done, _ = await asyncio.wait({stop}, timeout=0.5)
        finally:
            release.set()
            await busy
        await stop
        assert events == ["hook"]
        assert stop in done, "shutdown waited for another app to release its thread"
        # The shared executor was left alone.
        assert await loop.run_in_executor(None, lambda: "alive") == "alive"
        assert unhandled == []

    asyncio.run(scenario())


@pytest.mark.parametrize("gives_up", ["timeout", "cancel"])
def test_shutdown_waits_for_queued_work_that_has_started(gives_up: str) -> None:
    entered, release = threading.Event(), threading.Event()
    events: list[str] = []
    context: ContextVar[str] = ContextVar("context", default="unset")

    def hold(value: object) -> None:
        events.append(f"start {context.get()} {current_run() is not None}")
        entered.set()
        release.wait(10)
        events.append("finish")

    async def scenario() -> None:
        asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(1))
        context.set("caller")
        service = app(hold, http_timeout_s=0.2, on_shutdown=lambda: events.append("hook"))
        if gives_up == "timeout":
            status, _, _ = await request(service.asgi(), "POST", "/invoke", b"1")
            assert status == 504
        else:
            waiting = asyncio.create_task(service.ainvoke(1))
            await until(entered)
            waiting.cancel()
            with pytest.raises(asyncio.CancelledError):
                await waiting
        stop = asyncio.create_task(service.shutdown())
        done, _ = await asyncio.wait({stop}, timeout=0.2)
        try:
            assert not done, "the hook ran under a live worker"
        finally:
            release.set()
        await stop
        assert events == ["start caller True", "finish", "hook"]

    asyncio.run(scenario())
