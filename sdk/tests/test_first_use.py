"""Friction a new user met while following the quickstart."""

from __future__ import annotations

import codecs
import sys
from pathlib import Path

import pytest

from kernvix.cli import main

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"


@pytest.fixture
def example(monkeypatch: pytest.MonkeyPatch) -> None:
    """Import an example's module afresh, and leave the import system as it was."""
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    for name in ("qa_service", "scratch"):
        monkeypatch.delitem(sys.modules, name, raising=False)


def scratch(folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = "from kernvix import App\napp = App(lambda value: value, name='a', version='1')\n"
    (folder / "scratch.py").write_text(source, encoding="utf-8")
    monkeypatch.chdir(folder)


def test_files_saved_with_a_byte_order_mark_are_read(
    example: None,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Windows PowerShell 5.1 writes one for UTF-8."""
    scratch(tmp_path, monkeypatch)
    (tmp_path / "kernvix.toml").write_bytes(codecs.BOM_UTF8 + b'log_level = "error"\n')
    (tmp_path / "in.json").write_bytes(codecs.BOM_UTF8 + b'{"q": 1}')
    assert main(["run", "scratch:app", "--input", "in.json"]) == 0
    assert '"output": {"q": 1}' in capsys.readouterr().out


def test_a_missing_serve_extra_does_not_point_at_an_unpublished_package(
    example: None,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    scratch(tmp_path, monkeypatch)
    monkeypatch.setitem(sys.modules, "uvicorn", None)
    assert main(["run", "scratch:app", "--port", "8123"]) == 2
    message = capsys.readouterr().err
    assert "./sdk[serve]" in message and "install 'kernvix" not in message


@pytest.mark.parametrize(
    ("settings", "named"),
    [
        ({"QA_PROVIDER": "nope"}, ["QA_PROVIDER"]),
        ({"QA_PROVIDER": "groq"}, ["GROQ_MODEL", "GROQ_API_KEY"]),
        ({"QA_PROVIDER": "groq", "GROQ_MODEL": "m-private"}, ["GROQ_API_KEY"]),
        ({"QA_PROVIDER": "groq", "GROQ_API_KEY": "gsk_private"}, ["GROQ_MODEL"]),
    ],
)
def test_a_missing_or_invalid_setting_is_named_and_no_value_is_shown(
    settings: dict[str, str],
    named: list[str],
    example: None,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    for name in ("QA_PROVIDER", "GROQ_MODEL", "GROQ_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    for name, value in settings.items():
        monkeypatch.setenv(name, value)
    monkeypatch.chdir(EXAMPLES / "protected-qa")
    assert main(["run", "qa_service:app", "--input", "request.json"]) == 2
    captured = capsys.readouterr()
    assert all(name in captured.err for name in named), captured.err
    assert captured.out == ""
    for value in ("nope", "m-private", "gsk_private"):
        assert value not in captured.err
