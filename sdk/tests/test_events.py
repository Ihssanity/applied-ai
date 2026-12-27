"""The duplicate-event example."""

from __future__ import annotations

import asyncio
import json
import sys
import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from typing import Any

import pytest

from kernvix import App
from kernvix.errors import HandlerTimeout

PROCUREMENT = Path(__file__).resolve().parents[2] / "examples" / "procurement"
EVENT = {
    "event_id": "evt-1",
    "request": {"request_id": "REQ-002", "quote_required": True, "quote": None},
}
RESULT = {"request_id": "REQ-002", "status": "Missing required quote"}


@pytest.fixture
def events(monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    monkeypatch.setattr(sys, "path", [str(PROCUREMENT), *sys.path])
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    spec = spec_from_file_location("procurement_events", PROCUREMENT / "events.py")
    assert spec is not None and spec.loader is not None
    module = module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    yield module
    sys.modules.pop("demo", None)


def test_a_duplicate_returns_the_same_result_without_a_second_effect(events: Any) -> None:
    sent: list[object] = []
    inbox = events.Inbox(sent.append)
    reordered = {**EVENT, "request": dict(reversed(EVENT["request"].items()))}  # type: ignore[attr-defined]
    first = inbox.process(EVENT)
    first["status"] = "changed by the caller"
    assert inbox.process(reordered) == RESULT and sent == [RESULT]


def test_another_payload_under_the_same_id_is_a_conflict(events: Any) -> None:
    sent: list[object] = []
    inbox = events.Inbox(sent.append)
    inbox.process(EVENT)
    other = {**EVENT, "request": {**EVENT["request"], "quote": "q.pdf"}}  # type: ignore[dict-item]
    for _ in range(2):
        with pytest.raises(events.EventConflict):
            inbox.process(other)
    assert len(sent) == 1


def test_concurrent_duplicates_have_one_effect(events: Any) -> None:
    sent: list[object] = []
    release = threading.Event()

    def slow(notice: object) -> None:
        release.wait(5)
        sent.append(notice)

    inbox = events.Inbox(slow)
    with ThreadPoolExecutor(8) as pool:
        waiting = [pool.submit(inbox.process, EVENT) for _ in range(8)]
        release.set()
        assert [future.result() for future in waiting] == [RESULT] * 8
    assert sent == [RESULT]


def test_a_failure_before_the_effect_can_be_retried(
    events: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(request: object) -> None:
        raise RuntimeError

    sent: list[object] = []
    inbox = events.Inbox(sent.append)
    with monkeypatch.context() as patch:
        patch.setattr(events, "handle", broken)
        with pytest.raises(RuntimeError):
            inbox.process(EVENT)
    assert sent == []
    assert inbox.process(EVENT) == RESULT and sent == [RESULT]


def test_a_failed_effect_is_uncertain_and_never_repeated(events: Any) -> None:
    attempts: list[object] = []

    def fails(notice: object) -> None:
        attempts.append(notice)  # it may have gone out before the failure
        raise ConnectionError

    inbox = events.Inbox(fails)
    with pytest.raises(ConnectionError):
        inbox.process(EVENT)
    with pytest.raises(events.OutcomeUncertain):
        inbox.process(EVENT)
    assert len(attempts) == 1


def test_a_new_process_does_not_remember(events: Any) -> None:
    sent: list[object] = []
    events.Inbox(sent.append).process(EVENT)
    events.Inbox(sent.append).process(EVENT)
    assert len(sent) == 2


def test_a_retry_after_a_timeout_has_one_effect(events: Any) -> None:
    sent: list[object] = []
    release = threading.Event()

    def slow(notice: object) -> None:
        release.wait(5)
        sent.append(notice)

    app = App(events.Inbox(slow).process, name="a", version="1")

    async def call() -> object:
        with pytest.raises(HandlerTimeout):
            await app._ainvoke(EVENT, None, 0.05)
        assert sent == []  # the caller does not know whether it happened
        release.set()
        result = await app.ainvoke(EVENT)
        await app.shutdown()
        return result.output

    assert asyncio.run(call()) == RESULT and sent == [RESULT]


@pytest.mark.parametrize("event", [None, {}, {"event_id": "", "request": {}}, {"event_id": "e"}])
def test_an_event_needs_an_id_and_a_request(events: Any, event: object) -> None:
    with pytest.raises(ValueError, match="event_id"):
        events.Inbox(print).process(event)


def test_the_script_shows_the_difference(events: Any, capsys: pytest.CaptureFixture[str]) -> None:
    events.main()
    out = capsys.readouterr().out
    assert "without an inbox: notices sent after one retry: 2" in out
    assert "with an inbox: notices sent after one retry: 1" in out
    assert "another payload" in out and json.dumps(RESULT) not in out
