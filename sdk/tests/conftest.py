from __future__ import annotations

import json
import os
import socket
import sys
import sysconfig
from collections.abc import Callable
from pathlib import Path
from typing import Any, NoReturn

import pytest

import kernvix


def pytest_configure() -> None:
    """With KERNVIX_REQUIRE_INSTALLED set, refuse to test anything but the installed wheel."""
    if os.environ.get("KERNVIX_REQUIRE_INSTALLED"):
        location = Path(kernvix.__file__).resolve()
        if not location.is_relative_to(Path(sysconfig.get_path("purelib")).resolve()):
            raise pytest.UsageError(f"kernvix was not imported from site-packages: {location}")


HEADER: dict[str, Any] = {
    "kind": "dataset",
    "schema_version": 1,
    "dataset_id": "demo",
    "dataset_version": "1",
}
RESULTS_HEADER: dict[str, Any] = {
    "kind": "results",
    "schema_version": 1,
    "system": {"name": "demo-bot", "version": "1"},
}
CASE: dict[str, Any] = {"id": "c1", "query": "Where is it?", "scenario": "routine"}

type Write = Callable[..., Path]


@pytest.fixture(autouse=True)
def offline(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail any in-process test that resolves a host or opens a connection."""

    def blocked(*args: object, **kwargs: object) -> NoReturn:
        raise AssertionError("tests must not use the network")

    connect = socket.socket.connect

    def only_a_socket_pair(self: socket.socket, address: object) -> None:
        # asyncio on Windows wakes itself through a loopback pair built with connect().
        if sys._getframe(1).f_code.co_name not in ("socketpair", "_fallback_socketpair"):
            blocked()
        connect(self, address)  # type: ignore[arg-type]

    monkeypatch.setattr(socket.socket, "connect", only_a_socket_pair)
    monkeypatch.setattr(socket.socket, "connect_ex", blocked)
    monkeypatch.setattr(socket.socket, "sendto", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)


@pytest.fixture
def write(tmp_path: Path) -> Write:
    """Write records as JSONL; a str or bytes record is written as given."""

    def _write(*records: object, name: str = "file.jsonl") -> Path:
        lines = [
            record
            if isinstance(record, bytes)
            else (record if isinstance(record, str) else json.dumps(record)).encode("utf-8")
            for record in records
        ]
        path = tmp_path / name
        path.write_bytes(b"".join(line + b"\n" for line in lines))
        return path

    return _write
