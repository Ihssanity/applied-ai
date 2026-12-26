from __future__ import annotations

import socket
import subprocess
import sys
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

from kernvix.providers import FakeProvider, ModelRequest, Provider

REPOSITORY = Path(__file__).resolve().parents[2]


def loaded_after(statement: str) -> set[str]:
    script = f"import sys; {statement}; print('\\n'.join(sys.modules))"
    done = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, check=True
    )
    return set(done.stdout.split())


def test_importing_the_package_loads_nothing_heavy() -> None:
    modules = loaded_after("import kernvix")
    assert "pydantic" not in modules
    assert not {name for name in modules if name.startswith("kernvix.")}


def test_evaluation_import_boundary() -> None:
    modules = loaded_after("import kernvix.evaluation")
    ours = {name for name in modules if name.startswith("kernvix")}
    outside = {name for name in ours if not name.startswith("kernvix.evaluation")}
    assert outside == {"kernvix", "kernvix.errors"}
    servers_and_providers = {"anthropic", "fastapi", "groq", "httpx", "starlette", "uvicorn"}
    assert not modules & servers_and_providers


def test_providers_do_not_need_pydantic() -> None:
    assert "pydantic" not in loaded_after("import kernvix.providers")


def test_network_guard_is_active() -> None:
    with pytest.raises(AssertionError, match="network"):
        socket.getaddrinfo("example.com", 443)
    with socket.socket() as connection, pytest.raises(AssertionError, match="network"):
        connection.connect(("127.0.0.1", 9))


def test_fake_provider_is_deterministic() -> None:
    provider: Provider = FakeProvider({"ping": "pong"}, default="unknown")
    first = provider.generate(ModelRequest(prompt="ping"))
    assert first == provider.generate(ModelRequest(prompt="ping"))
    assert (first.text, first.model, first.stop_reason) == ("pong", "fake", "end_turn")
    assert (first.input_tokens, first.output_tokens) == (None, None)
    assert provider.generate(ModelRequest(prompt="Ping")).text == "unknown"


def test_fake_provider_copies_its_replies() -> None:
    replies = {"a": "1"}
    provider = FakeProvider(replies)
    replies["a"] = "2"
    assert provider.generate(ModelRequest(prompt="a")).text == "1"


def test_request_is_immutable_and_checked() -> None:
    with pytest.raises(ValueError, match="max_tokens"):
        ModelRequest(prompt="x", max_tokens=0)
    with pytest.raises(FrozenInstanceError):
        ModelRequest(prompt="x").prompt = "y"  # type: ignore[misc]


def test_procurement_demo_output_is_unchanged() -> None:
    done = subprocess.run(
        [sys.executable, str(REPOSITORY / "examples" / "procurement" / "demo.py")],
        capture_output=True,
        text=True,
        check=True,
    )
    assert done.stdout.splitlines() == [
        "Kernvix SDK 0.0.0",
        "REQ-001: Ready for review",
        "REQ-002: Missing required quote",
    ]


def test_network_code_loads_only_when_an_adapter_is_asked_for() -> None:
    adapters = {"kernvix._http", "kernvix.providers.groq", "kernvix.deployment"}
    for statement in (
        "import kernvix",
        "from kernvix.providers import FakeProvider",
        "import kernvix.evaluation",
        "from kernvix import App; App(str, name='a', version='1', http_token_env='T')",
    ):
        assert not loaded_after(statement) & (adapters | {"urllib.request"}), statement
    assert "kernvix.providers.groq" in loaded_after("from kernvix.providers import GroqProvider")
