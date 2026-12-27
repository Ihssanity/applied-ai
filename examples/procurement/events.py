"""Duplicate events: a retry after a timeout must not repeat the effect.

A caller that stopped waiting does not know whether the work happened. ``Inbox`` remembers each
event ID in memory, so it protects one process for as long as that process lives: not across
restarts, not across several instances. It is not exactly-once delivery.
"""

from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from demo import handle

from kernvix import App


class EventConflict(ValueError):
    """The event ID was already used with another payload."""


class OutcomeUncertain(RuntimeError):
    """The effect failed part way, or may have. A person has to check before it is repeated."""


@dataclass
class _Entry:
    fingerprint: str
    result: dict[str, object] | None = None
    uncertain: bool = False


class Inbox:
    """Runs ``effect`` at most once for each event ID, for the life of this object."""

    def __init__(self, effect: Callable[[dict[str, object]], None]) -> None:
        self._effect = effect
        self._events: dict[str, _Entry] = {}
        self._lock = threading.Lock()  # one event at a time: simple, and a duplicate just waits

    def process(self, event: Any) -> dict[str, object]:
        if not (
            isinstance(event, dict)
            and isinstance(event.get("event_id"), str)
            and event["event_id"]
            and isinstance(event.get("request"), dict)
        ):
            raise ValueError("an event needs a text event_id and a request object")
        given = event["request"]
        canonical = json.dumps(given, sort_keys=True, separators=(",", ":"), allow_nan=False)
        request = json.loads(canonical)  # our own copy: the caller cannot change it afterwards
        if not (
            isinstance(request.get("request_id"), str)
            and request["request_id"]
            and isinstance(request.get("quote_required"), bool)
            and isinstance(request.get("quote"), str | None)
            and ("quote" in request or not request["quote_required"])
        ):
            raise ValueError(
                "a request needs request_id (text), quote_required (true or false) "
                "and quote (text or null; optional when not required)"
            )
        fingerprint = hashlib.sha256(canonical.encode()).hexdigest()
        with self._lock:
            entry = self._events.setdefault(event["event_id"], _Entry(fingerprint))
            if entry.fingerprint != fingerprint:
                raise EventConflict("this event ID was already used with another payload")
            if entry.uncertain:
                raise OutcomeUncertain("the effect may have happened; it is not repeated")
            if entry.result is None:
                result = handle(request)  # no effect yet: a failure here can be retried
                entry.uncertain = True  # stays so unless the effect returns
                self._effect(dict(result))  # flat, so this copy shares nothing
                entry.result, entry.uncertain = result, False
            return dict(entry.result)


SENT: list[dict[str, object]] = []  # the simulated business effect: "a notice was sent"
inbox = Inbox(SENT.append)
app = App(inbox.process, name="procurement-events", version="0.1.0")


def main() -> None:
    event: dict[str, Any] = {
        "event_id": "evt-001",
        "request": {"request_id": "REQ-002", "quote_required": True, "quote": None},
    }
    started, release = threading.Event(), threading.Event()
    sent: list[dict[str, object]] = []

    def slow_send(notice: dict[str, object]) -> None:
        started.set()
        release.wait()
        sent.append(notice)

    def deliver(to: Callable[[Any], object]) -> threading.Thread:
        thread = threading.Thread(target=to, args=(event,))
        thread.start()
        return thread

    for label, effect_of in (("without an inbox", None), ("with an inbox", Inbox(slow_send))):
        sent.clear()
        started.clear()
        release.clear()
        target: Callable[[Any], object] = (
            (lambda e: slow_send(handle(e["request"]))) if effect_of is None else effect_of.process
        )
        first = deliver(target)
        started.wait()
        first.join(0.05)  # the caller gives up; the work does not stop
        print(f"{label}: first delivery timed out, still running: {first.is_alive()}")
        retry = deliver(target)
        release.set()
        first.join()
        retry.join()
        print(f"{label}: notices sent after one retry: {len(sent)}")

    try:
        inbox.process(event)
        inbox.process({**event, "request": {**event["request"], "quote": "quote-002.pdf"}})
    except EventConflict as error:
        print(f"same ID, other payload: {error}")


if __name__ == "__main__":
    main()
