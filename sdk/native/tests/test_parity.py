"""The prototype against the Python code it mirrors, on the interpreter running the tests.

Needs the built extension: a missing one is a failure, not a skip.
"""

from __future__ import annotations

import io
import itertools
import json
import random
import re
import shutil
import subprocess
import sys
import unicodedata
from collections.abc import Callable, Iterator
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "benchmarks"))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "benchmarks"))

import adapter
import bench
import workload

import kernvix
from kernvix.cli import main as cli
from kernvix.evaluation import metrics, schema

HERE = Path(__file__).resolve().parent
SDK = HERE.parents[1]
NATIVE = adapter.load()
assert NATIVE is not None, "build and install the extension first: see native/README.md"
normalize = adapter.native_normalize(NATIVE)
python = adapter.python_normalize

# Characters whose handling differs between a naive version and the Python one.
ALPHABET = [
    "", "a", "A", " ", "  ", "\t", "\n", "\x00", "\x1c", "\x1f", "\x85", "\xa0", "\u1680", "\u2028",
    "\u3000", "\u180e", "\ufeff", "\u200b", "\u200d", "\u200e", "\u202e", "\xad", "\u0600",
    "\U000e0041", "\U00013440", "ß", "ẞ", "İ", "ı", "Σ", "ς", "ǅ", "ﬁ", "Ⅸ", "①", "½", "Ａ",
    "e", "é", "\u0301", "\u0323", "\u0345", "ά", "ΰ", "\u1100", "\u1161", "\u11a8", "ا", "أ",
    "\u064e", "\u0651", "\u0640", "\ufefb", "\ufdfa", "٣", "٫", "😀", "\u2126", "\u212b", "\ufb03",
]  # fmt: skip


def outcome(function: Callable[[Any], str], value: object) -> tuple[str, str]:
    try:
        return "returned", function(value)
    except Exception as error:
        return type(error).__name__, str(error)


def same(texts: Iterator[str] | list[str]) -> int:
    count = 0
    for text in texts:
        assert normalize(text) == python(text), ascii(text)
        count += 1
    return count


def scalars() -> Iterator[str]:
    for point in range(sys.maxunicode + 1):
        if not 0xD800 <= point <= 0xDFFF:
            yield chr(point)


def test_the_tables_agree_on_every_code_point() -> None:
    """The Rust step alone, also on characters that NFKC and case folding never produce."""
    assert NATIVE is not None
    for char in scalars():
        text = f"{char}a{char}b {char}{char} c{char}"
        visible = "".join(one for one in text if unicodedata.category(one) != "Cf")
        assert NATIVE.collapse(text) == " ".join(visible.split()), f"U+{ord(char):04X}"


def test_every_code_point_alone_and_in_context() -> None:
    assert same(scalars()) == 0x110000 - 0x800
    same(f" A{char}\u0301 {char}x " for char in scalars())


def test_every_surrogate_takes_the_python_path() -> None:
    assert NATIVE is not None
    before = adapter.fallbacks["surrogate"]
    for point in range(0xD800, 0xE000):
        with pytest.raises(UnicodeEncodeError):
            NATIVE.collapse(chr(point))
        for text in (chr(point), f" A\u200b {chr(point)} ﬁ "):
            assert normalize(text) == python(text)
    assert adapter.fallbacks["surrogate"] - before == 2 * 0x800


def test_sequences_of_the_difficult_characters() -> None:
    assert same("".join(three) for three in itertools.product(ALPHABET, repeat=3)) > 200_000


def test_mixed_random_strings() -> None:
    random_ = random.Random(20261228)

    def one() -> str:
        return "".join(
            random_.choice(ALPHABET)
            if random_.random() < 0.7
            else chr(random_.randrange(sys.maxunicode + 1))  # surrogates included
            for _ in range(random_.randrange(40))
        )

    assert same(one() for _ in range(50_000)) == 50_000


def test_empty_and_long_text() -> None:
    same(["", " ", "\u200b", "a" * 1_000_000, ("Ａ \u200b\n" * 200_000), " " * 500_000])


@pytest.mark.parametrize("value", [None, b"text", 3, ["text"]])
def test_other_types_fail_as_python_does(value: object) -> None:
    assert outcome(normalize, value) == outcome(python, value)
    assert outcome(normalize, value)[0] == "TypeError"


def strings(value: object) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, one in value.items():
            yield from strings(key)
            yield from strings(one)
    elif isinstance(value, list):
        for one in value:
            yield from strings(one)


def test_the_synthetic_and_reference_fixtures(tmp_path: Path) -> None:
    workload.write(tmp_path, 500)
    files = [*tmp_path.iterdir(), *(SDK.parent / "examples").rglob("*.json*")]
    found: list[str] = []
    for path in files:
        lines = path.read_text(encoding="utf-8").splitlines()
        for text in ["\n".join(lines)] if path.suffix == ".json" else lines:
            try:
                found.extend(strings(json.loads(text)))
            except ValueError:
                found.append(text)  # the broken reference files
    assert same(found) > 5_000


def test_only_these_two_modules_call_normalize() -> None:
    source = Path(kernvix.__file__).parent
    users = {
        path.relative_to(source).as_posix()
        for path in source.rglob("*.py")
        if re.search(r"\b_normalize\b", path.read_text(encoding="utf-8"))
    }
    assert users == {"evaluation/schema.py", "evaluation/metrics.py"}


def observed(command: list[str], out: Path) -> tuple[object, ...]:
    stdout, stderr = io.StringIO(), io.StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        try:
            status: object = cli(command)
        except SystemExit as stop:
            status = stop.code
    files = sorted((p.name, p.read_bytes()) for p in out.glob("*")) if out.exists() else []
    return status, stdout.getvalue(), stderr.getvalue(), files


def both(command: list[str], folder: Path) -> tuple[object, ...]:
    """Run as Python and as native into the same folder name; everything seen must be equal."""
    out = folder / "out"
    command = [*command, "--out", str(out)]
    expected = observed(command, out)
    shutil.rmtree(out, ignore_errors=True)
    with adapter.installed(normalize):
        assert observed(command, out) == expected
    shutil.rmtree(out, ignore_errors=True)
    return expected


def test_the_workload_command_is_the_same(tmp_path: Path) -> None:
    assert NATIVE is not None
    command = bench.prepare(tmp_path, 200, 60)
    before = NATIVE.calls()
    status, *_, files = both(command[: command.index("--out")], tmp_path)
    assert status == 1 and files
    assert NATIVE.calls() > before


def test_every_reference_run_is_the_same(tmp_path: Path) -> None:
    example = SDK.parent / "examples" / "standalone-eval"
    cases = str(example / "cases.jsonl")
    runs = sorted(p for p in example.rglob("*.jsonl") if p.name not in ("cases.jsonl",))
    statuses = set()
    for results in runs:
        command = ["eval", "run", cases, str(results), "--corpus", str(example / "corpus.json")]
        statuses.add(both(command, tmp_path)[0])
    assert len(runs) > 5 and 0 in statuses and 2 in statuses


@pytest.mark.parametrize("answer", ["\\ud800", "a\\u200bb \\udfff"])
def test_surrogate_input_behaves_the_same(answer: str, tmp_path: Path) -> None:
    (tmp_path / "cases.jsonl").write_text(
        '{"id":"a","query":"q","scenario":"s","expected":{"answer_checks":'
        '{"must_include":["x"]}}}\n',
        encoding="utf-8",
    )
    (tmp_path / "results.jsonl").write_text(
        f'{{"case_id":"a","answer":"{answer}"}}\n', encoding="utf-8"
    )
    command = ["eval", "run", str(tmp_path / "cases.jsonl"), str(tmp_path / "results.jsonl")]
    both(command, tmp_path)


def test_the_call_sites_are_restored() -> None:
    with pytest.raises(KeyError), adapter.installed(normalize):
        raise KeyError
    assert schema._normalize is python
    assert vars(metrics)["_normalize"] is python


@pytest.mark.parametrize("broken", ["missing", "other_boundary", "unknown_unicode"])
def test_an_unusable_extension_leaves_python(broken: str, monkeypatch: pytest.MonkeyPatch) -> None:
    if broken == "missing":
        monkeypatch.setitem(sys.modules, "kernvix_native", None)  # makes the import fail
    elif broken == "other_boundary":
        monkeypatch.setattr(NATIVE, "BOUNDARY", 2)
    else:
        monkeypatch.setattr(adapter, "VERIFIED_UNICODE", ())
    assert adapter.load() is None
    assert schema._normalize is python


def test_the_sdk_and_the_native_runner_without_the_extension(tmp_path: Path) -> None:
    """A fresh process that cannot import it: the SDK works, the native variant refuses."""
    block = "import sys; sys.modules['kernvix_native'] = None; "
    sdk = block + "from kernvix.cli import main; sys.exit(main(['eval', 'schema', 'dataset']))"
    assert subprocess.run([sys.executable, "-c", sdk], capture_output=True).returncode == 0
    marker = tmp_path / "marker.json"
    runner = str(HERE.parent / "benchmarks")
    code = (
        block + f"sys.path.insert(0, {runner!r}); import run_variant; "
        f"sys.exit(run_variant.main(['native', {str(marker)!r}, '--', '--version']))"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True)
    assert done.returncode == 70 and not marker.exists()
