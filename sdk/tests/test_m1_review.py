"""Regressions for the findings of the M1 review. All private values here are synthetic."""

from __future__ import annotations

import copy
import functools
import json
import pickle
import subprocess
import sys
import warnings
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from kernvix.errors import KernvixError
from kernvix.evaluation import (
    Case,
    ConfigError,
    Corpus,
    Dataset,
    Expected,
    IncompatibleError,
    Outcome,
    Report,
    Result,
    ResultSet,
    SchemaError,
    State,
    SystemInfo,
    capture,
    check_compatibility,
    evaluate,
    load_dataset,
    load_results,
    save_results,
)

EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "standalone-eval"
DATASET = load_dataset(EXAMPLE / "cases.jsonl")
RESULTS = load_results(EXAMPLE / "sample-run.jsonl")
SYSTEM = {"name": "bot", "version": "1"}
P, F, E, NA = State.PASS, State.FAIL, State.ERROR, State.NOT_APPLICABLE


def labelled(*case_ids: str, **expected: Any) -> Dataset:
    cases = [
        Case(id=i, query=f"q {i}", scenario="s", expected=Expected.model_validate(expected))
        for i in case_ids
    ]
    return Dataset(dataset_id="d", dataset_version="1", cases=cases)


def answered(*case_ids: str, **fields: Any) -> ResultSet:
    records = [Result(case_id=i, **fields) for i in case_ids]
    return ResultSet(system=SystemInfo(name="s", version="1"), results=records)


# --- a closed pipe must not lose the report ---


def test_closed_stdout_still_writes_the_report(tmp_path: Path) -> None:
    data = labelled(*(f"case-{n:04}" for n in range(2000)), behavior="answer")
    lines = [{"kind": "dataset", "schema_version": 1, "dataset_id": "d", "dataset_version": "1"}]
    lines += [case.model_dump(mode="json") for case in data.cases]
    cases = tmp_path / "cases.jsonl"
    cases.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
    save_results(answered(), tmp_path / "run.jsonl")
    out = tmp_path / "out"
    command = [sys.executable, "-m", "kernvix.cli", "eval", "run", str(cases)]
    command += [str(tmp_path / "run.jsonl"), "--out", str(out)]
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
        assert process.stdout is not None and process.stderr is not None
        process.stdout.close()
        errors = process.stderr.read()
    assert process.returncode == 1 and b"Traceback" not in errors
    assert json.loads((out / "report.json").read_bytes())["cases"]
    assert (out / "report.md").is_file()


# --- phrase boundaries ---


@pytest.mark.parametrize(
    ("answer", "phrase", "found"),
    [
        ("121 days", "21 days", False),
        ("121 days, or 21 days", "21 days", True),
        ("it happens often", "ten", False),
        ("often, about ten", "ten", True),
        ("version 1.21", "21", False),
        ("21.5 km", "21", False),
        ("1,000 riyals", "000", False),
        ("21. Then stop", "21", True),
        ("(21)", "21", True),
        ("21%", "21", True),
        ("price .5", ".5", True),
        ("1.5", ".5", False),
        ("21days", "21", False),
        ("aaa aa", "aa", True),  # the first, overlapping, occurrences are inside a word
        ("aaa", "aa", False),
        ("الساعة العاشرة، صباحا", "العاشرة", True),
        ("والعاشرة", "العاشرة", False),  # an attached Arabic prefix is part of the word
        ("العاشرةَ", "العاشرة", False),  # so is a trailing diacritic
        ("رقم ١٢١", "٢١", False),
        ("رقم ٢١ يوم", "٢١", True),
        ("١٫٢١", "٢١", False),
        ("١٬٠٠٠", "٠٠٠", False),
        ("\uff12\uff11 DAYS", "21 days", True),
    ],
)
def test_answer_checks_match_whole_phrases(answer: str, phrase: str, found: bool) -> None:
    data = labelled("a", answer_checks={"must_include": [phrase]})
    report = evaluate(data, answered("a", answer=answer))
    assert report.cases[0].outcomes["answer_checks"].state is (P if found else F)
    banned = labelled("a", answer_checks={"must_not_include": [phrase]})
    report = evaluate(banned, answered("a", answer=answer))
    assert report.cases[0].outcomes["answer_checks"].state is (F if found else P)
    assert report.metric_versions["answer_checks"] == "2"


def test_label_contradictions_use_the_same_matching() -> None:
    Expected.model_validate(
        {"answer_checks": {"must_include": ["often", "121"], "must_not_include": ["ten", "21"]}}
    )
    Expected.model_validate({"answer": "often", "answer_checks": {"must_not_include": ["ten"]}})
    for labels in (
        {"answer_checks": {"must_include": ["about ten"], "must_not_include": ["TEN"]}},
        {"answer": "ten days", "answer_checks": {"must_not_include": ["ten"]}},
    ):
        with pytest.raises(ValueError, match="occurs in"):
            Expected.model_validate(labels)


# --- scoring coverage and metric direction ---


def test_incomplete_scoring_is_visible() -> None:
    data = labelled("a", "b", evidence=["x"])
    report = evaluate(data, answered("a", retrieved=[{"id": "x", "rank": 1}]))
    tally = report.metrics()["evidence_recall"]
    assert (tally.mean_score, tally.pass_rate) == (1.0, 0.5)
    assert (tally.scored, tally.applicable, tally.scoring_coverage) == (1, 2, 0.5)
    exported = report.to_dict()["metrics"]["evidence_recall"]
    assert exported["scoring_coverage"] == 0.5 and exported["unscored"] == 1
    assert "INCOMPLETE SCORING: evidence_recall@5 scored 1 of 2" in report.summary()
    assert "1/2 (incomplete)" in report.to_markdown()


def test_metric_types_and_directions_are_explicit() -> None:
    report = evaluate(DATASET, RESULTS, k=1)
    exported = report.to_dict()
    assert exported["report_version"] == 4
    metrics = exported["metrics"]
    assert (metrics["evidence_recall"]["score_type"], metrics["evidence_recall"]["direction"]) == (
        "mean_score",
        "higher_is_better",
    )
    unexpected = metrics["unexpected_citations"]
    assert (unexpected["score_type"], unexpected["direction"]) == (
        "mean_count",
        "lower_is_better",
    )
    plain = metrics["abstention"]
    assert (plain["score_type"], plain["direction"], plain["scoring_coverage"]) == (None,) * 3
    for text in (report.summary(), report.to_markdown()):
        assert "lower" in text and "count" in text and "pass rate" in text


def test_informational_unexpected_citations_are_shown() -> None:
    report = evaluate(DATASET, RESULTS, k=1)
    outcome = report.cases[1].outcomes["unexpected_citations"]
    assert report.cases[1].case_id == "loan-period" and outcome.state is NA
    for text in (report.summary(), report.to_markdown()):
        assert "informational" in text and "loans@2024" in text.split("informational", 1)[1]
    assert report.metrics()["unexpected_citations"].counts[F] == 0


class Huge:
    name, version = "huge", "1"

    def score(self, case: Case, result: Result) -> Outcome:
        return Outcome.from_bool(True, score=1e308)


def test_large_finite_scores_still_export() -> None:
    report = evaluate(DATASET, RESULTS, extra_metrics=[Huge()])
    assert report.metrics()["huge"].mean_score == 1e308
    assert json.loads(report.to_json())["metrics"]["huge"]["direction"] == "unspecified"
    assert report.summary() and report.to_markdown()


# --- subsets ---


@pytest.mark.parametrize("subset", [[], ["a", "a"], ["b"]], ids=["empty", "repeated", "outside"])
def test_inconsistent_subsets_are_invalid(subset: list[str], tmp_path: Path) -> None:
    results = answered("a")
    with pytest.raises(ValueError):
        ResultSet(system=results.system, subset=subset, results=results.results)
    header = {"kind": "results", "schema_version": 1, "system": SYSTEM, "subset": subset}
    path = tmp_path / "run.jsonl"
    path.write_text(json.dumps(header) + '\n{"case_id": "a"}\n', encoding="utf-8")
    with pytest.raises(SchemaError, match="subset"):
        load_results(path)
    with pytest.raises(SchemaError):
        evaluate(labelled("a", "b"), results.model_copy(update={"subset": subset}))


@pytest.mark.parametrize("subset", [["a", "zzz"], ["a", "b"]], ids=["unknown-id", "every-case"])
def test_contradictory_subsets_are_incompatible_even_when_rescoring(subset: list[str]) -> None:
    data = labelled("a", "b")
    results = capture(data, lambda case: {}, system=SYSTEM, case_ids=["a"])
    assert results.dataset is not None
    for version in ("1", "0"):
        declared = results.dataset.model_copy(update={"version": version})
        broken = results.model_copy(update={"subset": subset, "dataset": declared})
        assert check_compatibility(data, broken).status == "incompatible"
        with pytest.raises(IncompatibleError, match="subset"):
            evaluate(data, broken, allow_version_mismatch=True)


def test_selected_subsets_and_incomplete_runs_read_differently() -> None:
    data = labelled("a", "b", "c", behavior="answer")
    chosen = answered("a").model_copy(update={"subset": ["a", "b"]})
    summary = evaluate(data, chosen).summary()
    assert "PARTIAL RUN: the producer selected 2 of 3 cases" in summary
    assert "INCOMPLETE RUN: 1 of 2 selected cases have no result" in summary
    complete = evaluate(data, chosen.model_copy(update={"subset": ["a"]})).summary()
    assert "selected 1 of 3" in complete and "INCOMPLETE RUN" not in complete
    missing = evaluate(data, answered("a")).summary()
    assert "INCOMPLETE RUN: 2 of 3 cases have no result" in missing
    assert "PARTIAL RUN" not in missing


@pytest.mark.parametrize("case_ids", [["a", "a"], "a", 3], ids=["repeated", "string", "number"])
def test_capture_refuses_bad_case_ids(case_ids: Any) -> None:
    with pytest.raises(ConfigError, match="case_ids"):
        capture(labelled("a", "b"), lambda case: {}, system=SYSTEM, case_ids=case_ids)


# --- settings stay out of reports ---


def test_reports_do_not_export_settings(tmp_path: Path) -> None:
    settings = {"api_key": "SYNTHETIC-KEY", "nested": [{"password": "SYNTHETIC-PASSWORD"}]}
    results = RESULTS.model_copy(update={"settings": settings})
    report = evaluate(DATASET, results)
    report.save(tmp_path)
    exported = report.to_json() + report.to_markdown() + report.summary() + repr(report)
    assert "SYNTHETIC" not in exported and "api_key" not in exported
    assert "settings" not in report.to_dict()["results"]
    assert report.results["sha256"] != evaluate(DATASET, RESULTS).results["sha256"]
    save_results(results, tmp_path / "run.jsonl")
    assert load_results(tmp_path / "run.jsonl").settings == settings


# --- capture: asynchronous callbacks and configuration ---


async def coroutine(case: object) -> dict[str, Any]:
    return {}


class AsyncCallable:
    async def __call__(self, case: object) -> dict[str, Any]:
        return {}


async def generator(case: object) -> Any:
    yield {}


@pytest.mark.parametrize(
    "run",
    [
        coroutine,
        AsyncCallable(),
        functools.partial(coroutine),
        functools.partial(AsyncCallable()),
        generator,
    ],
    ids=["function", "object", "partial", "partial-object", "generator"],
)
def test_async_callbacks_are_refused_before_any_case(run: Any) -> None:
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        with pytest.raises(ConfigError, match="synchronous"):
            capture(labelled("a"), run, system=SYSTEM)


def test_a_wrapper_returning_an_awaitable_stops_the_capture() -> None:
    calls: list[object] = []
    made: list[Any] = []

    def run(case: object) -> Any:
        calls.append(case)
        made.append(coroutine(case))
        return made[-1]

    with pytest.raises(ConfigError, match="synchronous"):
        capture(labelled("a", "b"), run, system=SYSTEM)
    assert len(calls) == 1 and made[0].cr_frame is None  # closed, so never "not awaited"


class Pending:
    """A future-like object: awaitable, and cancelled rather than closed."""

    cancelled = False

    def __await__(self) -> Any:
        yield

    def cancel(self) -> None:
        self.cancelled = True


def test_a_returned_future_stops_the_capture() -> None:
    pending = Pending()

    def run(case: object) -> Any:
        return pending

    with pytest.raises(ConfigError, match="synchronous"):
        capture(labelled("a"), run, system=SYSTEM)
    assert pending.cancelled


@pytest.mark.parametrize(
    ("options", "where"),
    [
        ({"system": {"name": "bot"}}, "version"),
        ({"system": {**SYSTEM, "key": "SYNTHETIC"}}, "key"),
        ({"system": 5}, "system"),
        ({"settings": {"x": object()}}, "settings"),
        ({"settings": 5}, "settings"),
        ({"evidence_granularity": "page"}, "evidence_granularity"),
        ({"run": "not callable"}, "callable"),
    ],
)
def test_invalid_capture_configuration_is_an_sdk_error(options: dict[str, Any], where: str) -> None:
    called: list[object] = []
    arguments: dict[str, Any] = {"run": lambda case: called.append(case), "system": SYSTEM}
    arguments |= options
    with pytest.raises(KernvixError, match=where) as raised:
        capture(labelled("a"), arguments.pop("run"), **arguments)
    assert isinstance(raised.value, ConfigError)
    assert "SYNTHETIC" not in str(raised.value) and not called


# --- callback errors never carry application data ---


def validation_error(case: object) -> Any:
    Result.model_validate({"case_id": "a", "SYNTHETIC-PRIVATE": 1})


class Unreadable(dict[str, Any]):
    def keys(self) -> Any:
        raise RuntimeError("SYNTHETIC-PRIVATE")


def raises_validation(case: object) -> Any:
    SystemInfo.model_validate({"name": "n", "version": "1", "SYNTHETIC-PRIVATE": "x"})


@pytest.mark.parametrize(
    ("run", "kind"),
    [
        (validation_error, "ValidationError"),
        (raises_validation, "ValidationError"),
        (lambda case: {"SYNTHETIC-PRIVATE": 1}, "InvalidOutput"),
        (lambda case: {"metadata": {"SYNTHETIC-PRIVATE": object()}}, "InvalidOutput"),
        (lambda case: {"usage": {"SYNTHETIC-PRIVATE": 1}}, "InvalidOutput"),
        (lambda case: {"citations": ["SYNTHETIC-PRIVATE", "SYNTHETIC-PRIVATE"]}, "InvalidOutput"),
        (lambda case: {"SYNTHETIC-PRIVATE": 1, "abstained": "no"}, "InvalidOutput"),
        (lambda case: Unreadable(a=1), "InvalidOutput"),
    ],
)
def test_no_application_data_reaches_saved_errors(
    run: Callable[[object], Any], kind: str, tmp_path: Path
) -> None:
    results = capture(labelled("a"), run, system=SYSTEM)
    assert results.results[0].error is not None
    assert results.results[0].error.type == kind
    save_results(results, tmp_path / "run.jsonl")
    assert b"SYNTHETIC" not in (tmp_path / "run.jsonl").read_bytes()


def test_system_exit_propagates() -> None:
    def run(case: object) -> Any:
        raise SystemExit(3)

    with pytest.raises(SystemExit):
        capture(labelled("a"), run, system=SYSTEM)


# --- genuine booleans ---


@pytest.mark.parametrize("value", ["false", "true", 0, 1, None])
def test_booleans_must_be_booleans(value: Any) -> None:
    with pytest.raises(TypeError):
        Outcome.from_bool(value)
    with pytest.raises(ValueError, match="allow_version_mismatch"):
        evaluate(DATASET, RESULTS, allow_version_mismatch=value)


class Loose:
    name, version = "loose", "1"

    def score(self, case: Case, result: Result) -> Outcome:
        return Outcome.from_bool("false")  # type: ignore[arg-type]


def test_a_loose_custom_metric_cannot_pass() -> None:
    assert evaluate(DATASET, RESULTS, extra_metrics=[Loose()]).metrics()["loose"].counts[E] == 4
    assert Outcome.from_bool(True).state is P and Outcome.from_bool(False).state is F


# --- reports are immutable ---


def mutations(report: Report) -> list[Callable[[], object]]:
    case = report.cases[1]
    tally = report.metrics()["abstention"]
    corpus, observed = report.corpus, case.observed
    assert corpus is not None and observed is not None
    return [
        lambda: report.dataset.__setitem__("id", "edited"),
        lambda: report.dataset.__delitem__("id"),
        lambda: report.dataset.update(id="edited"),
        lambda: report.dataset.pop("id"),
        lambda: report.dataset.popitem(),
        lambda: report.dataset.clear(),
        lambda: report.dataset.setdefault("new", 1),
        lambda: report.dataset.__ior__({"id": "edited"}),
        lambda: report.results["system"].__setitem__("name", "edited"),
        lambda: report.compatibility.__setitem__("status", "verified"),
        lambda: report.compatibility["problems"].append("x"),
        lambda: corpus["not_in_corpus"]["cited"].__setitem__("a", []),
        lambda: report.metric_versions.__setitem__("abstention", "9"),
        lambda: case.outcomes.__setitem__("abstention", Outcome.from_bool(True)),
        lambda: case.expected["evidence"].append("x"),
        lambda: observed["retrieved"][0].__setitem__("rank", 9),
        lambda: case.review.clear(),
        lambda: tally.counts.__setitem__(P, 0),
    ]


def test_reports_cannot_be_modified() -> None:
    report = evaluate(DATASET, RESULTS, corpus=Corpus(ids=["hours@2026"]))
    before = report.to_json(), report.to_markdown(), report.summary()
    for mutate in mutations(report):
        with pytest.raises((TypeError, AttributeError)):
            mutate()
    assert (report.to_json(), report.to_markdown(), report.summary()) == before
    for duplicate in (copy.deepcopy(report), pickle.loads(pickle.dumps(report))):
        assert duplicate.to_json() == before[0]


def test_to_dict_is_detached_and_plain() -> None:
    report = evaluate(DATASET, RESULTS, corpus=Corpus(ids=["hours@2026"]))
    before = report.to_json()

    def scramble(value: Any) -> None:
        if isinstance(value, dict):
            assert type(value) is dict
            for item in value.values():
                scramble(item)
            value["edited"] = True
        elif isinstance(value, list):
            for item in value:
                scramble(item)
            value.append("edited")
        else:
            assert not isinstance(value, tuple)

    scramble(report.to_dict())
    assert report.to_json() == before
