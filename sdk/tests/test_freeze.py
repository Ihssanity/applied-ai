"""The frozen interface in docs/compatibility.md stays what the code does."""

from __future__ import annotations

import argparse
import inspect
import re
import tomllib
from collections.abc import Iterator
from importlib import import_module
from pathlib import Path

import pytest

from kernvix import __version__
from kernvix.cli import _parser
from kernvix.evaluation.compare import COMPARISON_VERSION
from kernvix.evaluation.gates import GATES_VERSION
from kernvix.evaluation.metrics import BUILTIN_METRICS
from kernvix.evaluation.report import REPORT_VERSION

SDK = Path(__file__).resolve().parents[1]
FROZEN = (SDK / "docs" / "compatibility.md").read_text(encoding="utf-8")
MODULES = ["kernvix", "kernvix.evaluation", "kernvix.providers", "kernvix.deployment"]
MODULES.append("kernvix.errors")


@pytest.mark.parametrize("module", MODULES)
def test_the_documented_exports_are_the_exports(module: str) -> None:
    exported = set(import_module(module).__all__)
    rows = [line for line in FROZEN.splitlines() if re.match(rf"\| `{module}`[ ,|]", line)]
    documented = {name for row in rows for name in re.findall(r"`(\w+)`", row.split("|", 2)[2])} - {
        "__version__"
    }
    assert documented == exported


def test_the_documented_signatures_are_current() -> None:
    block = FROZEN.split("```text\n")[1].split("```")[0].splitlines()
    assert len(block) == 12
    for line in block:
        name = line.partition("(")[0]
        found = next(
            getattr(module, name)
            for module in map(import_module, MODULES)
            if name in module.__all__
        )
        signature = inspect.signature(found)
        bare = signature.replace(
            parameters=[p.replace(annotation=p.empty) for p in signature.parameters.values()],
            return_annotation=signature.empty,
        )
        # A built-in function's repr carries no address, so it is stable.
        assert line == f"{name}{bare}"


def commands(parser: argparse.ArgumentParser) -> Iterator[tuple[str, set[str]]]:
    nested = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
    for action in nested:
        for child in action.choices.values():
            yield from commands(child)
    if not nested:
        options = {o for a in parser._actions for o in a.option_strings if o.startswith("--")}
        yield parser.prog, options - {"--help"}


def test_the_documented_commands_and_options_are_current() -> None:
    documented = {}
    for line in FROZEN.split("## Command line")[1].split("| Exit code")[0].splitlines():
        if line.startswith("| `kernvix "):
            command, options = re.split(r"(?<!\\)\|", line)[1:3]
            words = command.strip(" `").split()
            prog = " ".join(w for w in words if w.isalpha() and w.islower())
            documented[prog] = set(re.findall(r"--[\w-]+", options))
    assert documented == dict(commands(_parser()))


def test_the_documented_file_and_metric_versions_are_current() -> None:
    assert f"`report_version` {REPORT_VERSION}" in FROZEN
    assert f"`comparison_version` {COMPARISON_VERSION}" in FROZEN
    assert f"`gates_version` {GATES_VERSION}" in FROZEN
    listed = FROZEN.split("Built-in metric versions:")[1].split(". A changed")[0]
    assert dict(re.findall(r"`(\w+)` (\w+)", listed)) == {
        name: version for name, (version, _) in BUILTIN_METRICS.items()
    }


def test_one_version_everywhere() -> None:
    project = tomllib.loads((SDK / "pyproject.toml").read_text(encoding="utf-8"))
    version = project["project"]["version"]
    assert __version__ == version
    for page in [SDK / "README.md", *(SDK / "docs").glob("*.md")]:
        text = page.read_text(encoding="utf-8")
        named = re.findall(r"kernvix-([0-9][^-\s\"'/]*?)(?=-py3|\.tar\.gz)", text)
        assert set(named) <= {version}, page.name
