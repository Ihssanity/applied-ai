"""Run your own function over a dataset's inputs and collect saved results."""

from __future__ import annotations

import copy
import functools
import inspect
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from pydantic import JsonValue, ValidationError

from kernvix.errors import ConfigError, _printable
from kernvix.evaluation.schema import (
    Dataset,
    DatasetRef,
    Granularity,
    Result,
    ResultError,
    ResultSet,
    SystemInfo,
    _schema_error,
    _snapshot,
)

_SYNCHRONOUS = "run must be a synchronous function; asynchronous capture is not supported"


@dataclass(frozen=True)
class CaseInput:
    """Everything your function is told about a case. No labels, scenario, split or notes."""

    id: str
    query: str
    metadata: dict[str, JsonValue]


def capture(
    dataset: Dataset,
    run: Callable[[CaseInput], Mapping[str, Any]],
    *,
    system: SystemInfo | Mapping[str, str],
    settings: Mapping[str, JsonValue] | None = None,
    evidence_granularity: Granularity | None = None,
    case_ids: Sequence[str] | None = None,
) -> ResultSet:
    """Call ``run`` once per case and bind what it returns to that case.

    ``run`` is synchronous and returns the fields of a ``Result`` other than ``case_id``.
    If it raises, that case records the exception's type name, never its message, which
    could hold a secret. An invalid return value records ``InvalidOutput``, naming at most
    a result field and a rule. ``evidence_granularity`` states what *your* IDs name; it is
    not copied from the dataset. ``case_ids`` runs a subset and marks the results as one.

    Raises ``ConfigError`` for arguments it cannot use, including an asynchronous
    ``run``, and ``SchemaError`` for an invalid dataset. A ``run`` that only reveals itself
    as asynchronous by returning an awaitable stops the capture at the first case.
    """
    dataset = _snapshot(dataset, "<dataset>")
    if not callable(run):
        raise ConfigError("run must be callable")
    if _is_asynchronous(run):
        raise ConfigError(_SYNCHRONOUS)
    try:
        producer = SystemInfo.model_validate(
            system.model_dump() if isinstance(system, SystemInfo) else dict(system)
        )
    except ValidationError as error:
        raise _config_error(error, "system") from None
    except (TypeError, ValueError):
        raise ConfigError("system must be a mapping with a name and a version") from None
    chosen = dataset.cases
    subset = None
    if case_ids is not None:
        wanted = _selected(case_ids, dataset)
        if len(wanted) < len(dataset.cases):
            chosen = [case for case in dataset.cases if case.id in wanted]
            subset = [case.id for case in chosen]
    # Read before any call, so the callback cannot change what is recorded.
    reference = DatasetRef(
        id=dataset.dataset_id, version=dataset.dataset_version, fingerprint=dataset.fingerprint
    )
    try:
        header = ResultSet(
            system=producer,
            dataset=reference,
            evidence_granularity=evidence_granularity,
            settings=copy.deepcopy(dict({} if settings is None else settings)),
            subset=subset,
            results=[],
        )
    except ValidationError as error:
        raise _config_error(error) from None
    except (TypeError, ValueError, RecursionError):
        raise ConfigError("settings must be a mapping of JSON values") from None
    results = [
        _run_case(run, CaseInput(case.id, case.query, copy.deepcopy(case.metadata)), case.id)
        for case in chosen
    ]
    return _snapshot(header.model_copy(update={"results": results}), "<captured>")


def _is_asynchronous(run: Callable[..., Any]) -> bool:
    target: Any = run
    while isinstance(target, functools.partial):
        target = target.func
    return any(
        inspect.iscoroutinefunction(candidate) or inspect.isasyncgenfunction(candidate)
        for candidate in (target, type(target).__call__)
    )


def _config_error(error: ValidationError, argument: str = "") -> ConfigError:
    problem = _schema_error("capture", error)
    where = ".".join(part for part in (argument, problem.field) if part)
    return ConfigError(_printable(f"{where}: {problem.reason}"))


def _selected(case_ids: Sequence[str], dataset: Dataset) -> set[str]:
    listed = isinstance(case_ids, Iterable) and not isinstance(case_ids, str)
    wanted = list(case_ids) if listed else []
    known = {case.id for case in dataset.cases}
    valid = all(isinstance(item, str) and item in known for item in wanted)
    if not wanted or not valid or len(set(wanted)) != len(wanted):
        raise ConfigError("case_ids must list at least one case that exists, each once")
    return set(wanted)


def _output_problem(error: ValidationError) -> str:
    """Name a result field and a rule only: keys and messages can hold application data."""
    first = error.errors(include_url=False, include_input=False, include_context=False)[0]
    location, rule = first["loc"], first["type"]
    if not location and rule == "value_error":  # Result's own rules, with fixed wording
        return first["msg"].removeprefix("Value error, ")
    field = location[0] if location else None
    return f"{field}: {rule}" if field in Result.model_fields else rule


def _run_case(
    run: Callable[[CaseInput], Mapping[str, Any]], given: CaseInput, case_id: str
) -> Result:
    started = time.perf_counter()

    def failed(kind: str, message: str = "") -> Result:
        elapsed = (time.perf_counter() - started) * 1000
        error = ResultError(type=kind, message=message)
        return Result(case_id=case_id, error=error, latency_ms=elapsed)

    # The application's call and the reading of its output fail differently, so keep them apart.
    try:
        output: Any = run(given)
    except Exception as error:  # one failing case must not end the run
        return failed(type(error).__name__)
    elapsed = (time.perf_counter() - started) * 1000
    if inspect.isawaitable(output) or inspect.isasyncgen(output):
        discard = getattr(output, "close", None) or getattr(output, "cancel", None)
        if discard is not None:  # or Python warns that it was never awaited
            discard()
        raise ConfigError(_SYNCHRONOUS)
    try:
        if not isinstance(output, Mapping):
            return failed("InvalidOutput", "the function must return a mapping")
        if "case_id" in output:
            return failed("InvalidOutput", "case_id is set by capture; do not return it")
        record = {"latency_ms": elapsed, **output, "case_id": case_id}
        # A detached copy: a function may reuse and change its lists between calls.
        return Result.model_validate(copy.deepcopy(record))
    except ValidationError as error:
        return failed("InvalidOutput", _output_problem(error))
    except Exception:  # an unreadable mapping or uncopiable value
        return failed("InvalidOutput", "the returned value could not be read")
