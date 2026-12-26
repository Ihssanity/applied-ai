"""Strict UTF-8 loading with errors that name file, line and field, and result saving."""

from __future__ import annotations

import json
import math
import os
from collections.abc import Iterator
from pathlib import Path

from pydantic import BaseModel, ValidationError

from kernvix.errors import KernvixError, SchemaError, _printable
from kernvix.evaluation.schema import (
    SCHEMA_VERSION,
    Case,
    Corpus,
    Dataset,
    DatasetHeader,
    Result,
    ResultSet,
    ResultSetHeader,
    Review,
    ReviewHeader,
    _schema_error,
    _snapshot,
)

type StrPath = str | os.PathLike[str]


class _BadJson(ValueError):
    pass


def _unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    record = dict(pairs)
    if len(record) != len(pairs):
        raise _BadJson("an object repeats a key")
    return record


def _finite(token: str) -> float:
    number = float(token)
    if not math.isfinite(number):
        raise _BadJson("NaN and infinite numbers are not allowed")
    return number


def _read(name: str) -> str:
    if not name or "\x00" in name:
        raise SchemaError(name or '""', "cannot read file: not a file path")
    try:
        if Path(name).is_dir():  # stat can fail too, for example on an overlong name
            raise SchemaError(name, "cannot read file: not a file path")
        data = Path(name).read_bytes()
    except OSError as error:
        raise SchemaError(name, f"cannot read file: {error.strerror}") from None
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        line = error.object.count(b"\n", 0, error.start) + 1
        raise SchemaError(name, "not valid UTF-8; save the file as UTF-8", line=line) from None


def _parse_object(name: str, text: str, line: int | None) -> dict[str, object]:
    try:
        value = json.loads(
            text, object_pairs_hook=_unique_keys, parse_constant=_finite, parse_float=_finite
        )
    except json.JSONDecodeError as error:
        where = line if line is not None else error.lineno
        reason = f"malformed JSON at column {error.colno}: {error.msg}"
        raise SchemaError(name, reason, line=where) from None
    except _BadJson as error:
        raise SchemaError(name, str(error), line=line) from None
    except (ValueError, RecursionError):
        raise SchemaError(name, "JSON is too large or too deeply nested", line=line) from None
    if not isinstance(value, dict):
        raise SchemaError(name, "expected a JSON object", line=line)
    return value


def _check_identity(name: str, record: dict[str, object], kind: str, line: int | None) -> None:
    if record.get("kind") != kind:
        hint = "" if line is None else "; the first line must be a header"
        raise SchemaError(name, f"expected '{kind}'{hint}", line=line, field="kind")
    version = record.get("schema_version")
    if type(version) is not int or version != SCHEMA_VERSION:
        reason = f"unsupported schema version; this release reads version {SCHEMA_VERSION}"
        raise SchemaError(name, reason, line=line, field="schema_version")


def _validate[M: BaseModel](model: type[M], name: str, text: str, line: int | None) -> M:
    try:
        return model.model_validate_json(text)
    except ValidationError as error:
        raise _schema_error(name, error, line) from None


def _lines(name: str) -> Iterator[tuple[int, str]]:
    # Split on "\n" only: str.splitlines() would also split on U+2028 inside a JSON string.
    for number, line in enumerate(_read(name).split("\n"), start=1):
        if line.strip():
            yield number, line.removesuffix("\r")


def _load_jsonl[H: BaseModel, R: BaseModel](
    name: str, kind: str, header_model: type[H], record_model: type[R], id_field: str
) -> tuple[H, list[R]]:
    lines = _lines(name)
    first = next(lines, None)
    if first is None:
        raise SchemaError(name, "file is empty")
    number, text = first
    _check_identity(name, _parse_object(name, text, number), kind, number)
    header = _validate(header_model, name, text, number)

    records: list[R] = []
    seen: dict[str, int] = {}
    for number, text in lines:
        _parse_object(name, text, number)
        record = _validate(record_model, name, text, number)
        key: str = getattr(record, id_field)
        if key in seen:
            reason = f"duplicate ID, first used on line {seen[key]}"
            raise SchemaError(name, reason, line=number, field=id_field)
        seen[key] = number
        records.append(record)
    return header, records


def load_dataset(path: StrPath) -> Dataset:
    name = os.fspath(path)
    header, cases = _load_jsonl(name, "dataset", DatasetHeader, Case, "id")
    if not cases:
        raise SchemaError(name, "dataset has no cases")
    return Dataset(
        dataset_id=header.dataset_id,
        dataset_version=header.dataset_version,
        evidence_granularity=header.evidence_granularity,
        cases=cases,
    )


def load_results(path: StrPath) -> ResultSet:
    """A header with no results is valid: every case is then missing."""
    name = os.fspath(path)
    header, results = _load_jsonl(name, "results", ResultSetHeader, Result, "case_id")
    try:
        return ResultSet(
            system=header.system,
            dataset=header.dataset,
            evidence_granularity=header.evidence_granularity,
            settings=header.settings,
            subset=header.subset,
            results=results,
        )
    except ValidationError as error:  # rules that span the header and the records
        raise _schema_error(name, error) from None


def load_reviews(path: StrPath) -> tuple[Review, ...]:
    """Human judgments, at most one record per case."""
    name = os.fspath(path)
    _, reviews = _load_jsonl(name, "reviews", ReviewHeader, Review, "case_id")
    return tuple(reviews)


def save_results(results: ResultSet, path: StrPath) -> None:
    """Write a result set as JSONL that ``load_results`` reads back unchanged."""
    name = os.fspath(path)
    content = _snapshot(results, "<results>").model_dump(mode="json")
    records = content.pop("results")
    lines = [json.dumps(item, ensure_ascii=False, allow_nan=False) for item in [content, *records]]
    try:
        Path(name).write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
    except (OSError, ValueError) as error:
        reason = getattr(error, "strerror", None) or "not a usable path"
        raise KernvixError(_printable(f"cannot write {name}: {reason}")) from None


def load_corpus(path: StrPath) -> Corpus:
    name = os.fspath(path)
    text = _read(name)
    if not text.strip():
        raise SchemaError(name, "file is empty")
    _check_identity(name, _parse_object(name, text, None), "corpus", None)
    return _validate(Corpus, name, text, None)
