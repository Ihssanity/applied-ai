"""Compare two reports of the same evaluation: what broke, what improved, what moved.

A pass/fail transition and a change of score are reported separately. A change of mean is only
judged when the same cases were applicable and scored in both reports.
"""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass
from typing import Any

from kernvix.errors import IncompatibleError, _printable
from kernvix.evaluation.metrics import REVIEW_KINDS, State
from kernvix.evaluation.report import (
    CaseReport,
    Report,
    Tally,
    _code,
    _json,
    _number,
    _write_files,
)

COMPARISON_VERSION = 3
TRANSITIONS = ("regressed", "improved", "changed_state", "unchanged")
_NOT_PASSED = (State.FAIL, State.UNKNOWN, State.ERROR)


@dataclass(frozen=True)
class Change:
    """One metric, or one human judgment, on one case."""

    case_id: str
    scenario: str
    check: str
    before: State
    after: State
    transition: str  # regressed, improved, changed_state or unchanged
    before_score: float | None = None
    after_score: float | None = None
    score_change: str | None = None  # better, worse or different (direction unspecified)
    detail: str = ""  # the candidate's
    detail_changed: bool = False


def _transition(before: State, after: State) -> str:
    if before is after:
        return "unchanged"
    # A pass that is gone counts, even when the check no longer applies: labels are the
    # same in both reports, so the candidate stopped citing or stopped answering.
    if before is State.PASS:
        return "regressed"
    if before in _NOT_PASSED and after is State.PASS:
        return "improved"
    return "changed_state"


def _declined_as_labelled(case: CaseReport) -> bool:
    """Positive evidence that no answer and no citation were required, and neither was given."""
    seen = case.observed
    return (
        seen is not None
        and case.expected["behavior"] == "abstain"
        and case.expected["citations"] == ()  # None means not labelled
        and seen["abstained"] is True
        and seen["citations"] == ()  # None means not recorded
    )


def _movement(before: float | None, after: float | None, direction: str | None) -> str | None:
    if before is None or after is None or before == after:
        return None
    if direction not in ("higher_is_better", "lower_is_better"):
        return "different"
    return "better" if (after > before) == (direction == "higher_is_better") else "worse"


@dataclass(frozen=True)
class Comparison:
    baseline: dict[str, Any]
    candidate: dict[str, Any]
    k: int  # shared: reports at different cutoffs are refused
    notes: tuple[str, ...]
    changes: tuple[Change, ...]
    metrics: dict[str, dict[str, Any]]
    cases: dict[str, list[str]]
    new_diagnostics: tuple[tuple[str, str], ...]  # (case_id, code)
    resolved_diagnostics: tuple[tuple[str, str], ...]

    def _chosen(self, transition: str) -> list[tuple[str, str]]:
        return [(c.case_id, c.check) for c in self.changes if c.transition == transition]

    @property
    def regressed(self) -> list[tuple[str, str]]:
        return self._chosen("regressed")

    @property
    def improved(self) -> list[tuple[str, str]]:
        return self._chosen("improved")

    @property
    def changed_state(self) -> list[tuple[str, str]]:
        return self._chosen("changed_state")

    def scenarios(self) -> dict[str, dict[str, int]]:
        totals: dict[str, dict[str, int]] = {}
        for change in sorted(self.changes, key=lambda change: change.scenario):
            counts = totals.setdefault(change.scenario, dict.fromkeys(TRANSITIONS, 0))
            counts[change.transition] += 1
        return totals

    def _moved(self) -> list[Change]:
        """Scores or details that changed while the state did not."""
        return [
            change
            for change in self.changes
            if change.transition == "unchanged" and (change.score_change or change.detail_changed)
        ]

    def _lines(self) -> list[str]:
        lines = []
        for transition in TRANSITIONS[:-1]:
            for change in self.changes:
                if change.transition == transition:
                    detail = f": {change.detail}" if change.detail else ""
                    lines.append(
                        f"{transition.upper()} {change.case_id} {change.check}: "
                        f"{change.before.value} -> {change.after.value}{detail}"
                    )
        for change in self._moved():
            if change.score_change:
                what = (
                    f"score {_number(change.before_score)} -> {_number(change.after_score)} "
                    f"({change.score_change})"
                )
            else:
                what = f"details changed: {change.detail}"
            lines.append(
                f"SAME STATE {change.case_id} {change.check}: still {change.after.value}, {what}"
            )
        return lines

    def _row(self, name: str) -> list[str]:
        summary = self.metrics[name]
        before, after = summary["baseline"], summary["candidate"]
        counts = summary["transitions"]

        def arrow(key: str) -> str:
            return f"{_number(before[key])} -> {_number(after[key])}"

        scored = ""
        if before["score_type"] or after["score_type"]:
            scored = (
                f"{before['scored']}/{before['applicable']} -> "
                f"{after['scored']}/{after['applicable']}"
            )
        return [
            name,
            arrow("pass_rate"),
            arrow("mean_score"),
            (summary["mean_change"] or "").replace("_", " "),
            scored,
            *(str(counts[transition]) for transition in TRANSITIONS),
        ]

    def summary(self) -> str:
        """Plain text for a terminal."""
        lines = [
            f"baseline:  {self.baseline['system']['name']} "
            f"version {self.baseline['system']['version']}",
            f"candidate: {self.candidate['system']['name']} "
            f"version {self.candidate['system']['version']}",
            f"k = {self.k}",
            *self.notes,
            "",
            f"{'metric':<22}{'pass rate':>15}{'mean':>15}{'mean change':>16}{'scored':>12}"
            f"{'regressed':>11}{'improved':>10}{'changed':>9}{'same':>6}",
        ]
        for name in self.metrics:
            name_, rate, mean, verdict, scored, *counts = self._row(name)
            lines.append(
                f"{name_:<22}{rate:>15}{mean:>15}{verdict:>16}{scored:>12}"
                f"{counts[0]:>11}{counts[1]:>10}{counts[2]:>9}{counts[3]:>6}"
            )
        lines += [
            "",
            f"{len(self.regressed)} regressed, {len(self.improved)} improved, "
            f"{len(self.changed_state)} changed state",
        ]
        lines += self._lines()
        for label, items in (
            ("new diagnosis", self.new_diagnostics),
            ("resolved diagnosis", self.resolved_diagnostics),
        ):
            lines += [f"{label}: {case_id} {code}" for case_id, code in items]
        return "\n".join(_printable(line).rstrip() for line in lines)

    def to_dict(self) -> dict[str, Any]:
        return {
            "comparison_version": COMPARISON_VERSION,
            "k": self.k,
            "baseline": self.baseline,
            "candidate": self.candidate,
            "notes": list(self.notes),
            "metrics": self.metrics,
            "scenarios": self.scenarios(),
            "cases": self.cases,
            "diagnostics": {
                "new": [list(item) for item in self.new_diagnostics],
                "resolved": [list(item) for item in self.resolved_diagnostics],
            },
            "changes": [asdict(change) for change in self.changes],
        }

    def to_json(self) -> str:
        return _json(self.to_dict())

    def to_markdown(self) -> str:
        columns = ["metric", "pass rate", "mean", "mean change", "scored / applicable"]
        columns += ["regressed", "improved", "changed state", "unchanged"]
        lines = [
            "# Comparison report",
            "",
            *[
                f"- {label}: {_code(side['system']['name'])} version "
                f"{_code(side['system']['version'])}, report {_code(side['report_sha256'])}"
                for label, side in (("Baseline", self.baseline), ("Candidate", self.candidate))
            ],
            f"- k = {self.k}",
            *[f"- **Note:** {_code(note)}" for note in self.notes],
            "",
            "## Metrics",
            "",
            "| " + " | ".join(columns) + " |",
            "|" + "---|" * len(columns),
            *["| " + " | ".join(self._row(name)) + " |" for name in self.metrics],
            "",
            "A change of mean is judged only when the same cases applied and were scored in both.",
            "",
            "## Changes",
            "",
            *([f"- {_code(line)}" for line in self._lines()] or ["No case changed."]),
            "",
            "## By scenario",
            "",
            "| scenario | " + " | ".join(TRANSITIONS) + " |",
            "|" + "---|" * (len(TRANSITIONS) + 1),
        ]
        for name, counts in self.scenarios().items():
            values = " | ".join(str(counts[transition]) for transition in TRANSITIONS)
            lines.append(f"| {_code(name)} | {values} |")
        lines += ["", "## Cases", ""]
        lines += [
            f"- {kind.replace('_', ' ')}: {_code(', '.join(ids)) if ids else 'none'}"
            for kind, ids in self.cases.items()
        ]
        lines += ["", "## Diagnostics", ""]
        lines += [
            f"- {label}: {_code(case_id)} {code}"
            for label, items in (
                ("new", self.new_diagnostics),
                ("resolved", self.resolved_diagnostics),
            )
            for case_id, code in items
        ] or ["No diagnosis appeared or was resolved."]
        return "\n".join(lines) + "\n"

    def save(self, directory: str | os.PathLike[str]) -> None:
        """Write ``comparison.json`` and ``comparison.md``."""
        _write_files(
            directory, {"comparison.json": self.to_json(), "comparison.md": self.to_markdown()}
        )


def _incompatibilities(baseline: Report, candidate: Report) -> list[str]:
    problems = []
    for key, what in (
        ("id", "dataset ID"),
        ("version", "dataset version"),
        ("input_fingerprint", "inputs (queries or metadata)"),
        ("label_fingerprint", "labels"),
    ):
        if baseline.dataset[key] != candidate.dataset[key]:
            problems.append(f"different {what}")
    if baseline.evaluator_version != candidate.evaluator_version:
        problems.append("different evaluator version")
    if baseline.metric_versions != candidate.metric_versions:
        problems.append("different metrics or metric versions")
    if baseline.k != candidate.k:
        problems.append(f"different k ({baseline.k} and {candidate.k})")
    if any(
        baseline.scoring[name] != candidate.scoring[name]
        for name in set(baseline.scoring) & set(candidate.scoring)
    ):
        problems.append("different metric directions")
    granularity = {report.results["evidence_granularity"] for report in (baseline, candidate)} - {
        None
    }
    if len(granularity) > 1:
        problems.append("different evidence granularity")
    selected = [[case.case_id for case in report.cases] for report in (baseline, candidate)]
    subsets = [set(report.results["subset"] or ()) for report in (baseline, candidate)]
    if selected[0] != selected[1] or subsets[0] != subsets[1]:
        problems.append("different selected cases")
    return problems


def _notes(baseline: Report, candidate: Report) -> list[str]:
    notes = []
    for side, report in (("baseline", baseline), ("candidate", candidate)):
        if report.compatibility["status"] != "verified":
            notes.append(f"UNVERIFIED {side}: its results carry no dataset fingerprint")
        if report.compatibility["rescored"]:
            notes.append(f"RESCORED {side}: results were produced for another dataset version")
        if not report.compatibility["granularity_checked"]:
            notes.append(f"{side}: evidence granularity not checked")
        if report.reviews is not None and report.reviews["stale"]:
            notes.append(f"STALE REVIEWS in {side}: {', '.join(report.reviews['stale'])}")
        if report.partial:
            notes.append(f"PARTIAL {side}: only some cases were run; never a release result")
    before, after = baseline.corpus, candidate.corpus
    if (before is None) != (after is None):
        notes.append("CORPUS: only one report was scored with a corpus inventory")
    elif before is not None and after is not None:
        added = len(set(after["ids"]) - set(before["ids"]))
        removed = len(set(before["ids"]) - set(after["ids"]))
        if added or removed or before["corpus_version"] != after["corpus_version"]:
            notes.append(f"CORPUS CHANGED: {added} ID(s) added, {removed} removed")
    if baseline.results["sha256"] == candidate.results["sha256"]:
        notes.append("both reports score identical saved results")
    return notes


def _outcomes(case: CaseReport) -> dict[str, tuple[State, float | None, str]]:
    checks = {
        name: (outcome.state, outcome.score, outcome.detail)
        for name, outcome in case.outcomes.items()
    }
    return checks | {kind: (case.review[kind], None, "") for kind in REVIEW_KINDS}


def _covered(report: Report, name: str) -> tuple[set[str], set[str]]:
    """The cases a mean is about: those that apply, and those with a score."""
    outcomes = [(case.case_id, case.outcomes[name]) for case in report.cases]
    applicable = {i for i, o in outcomes if o.state is not State.NOT_APPLICABLE}
    scored = {i for i, o in outcomes if o.score is not None and o.state in (State.PASS, State.FAIL)}
    return applicable, scored


def compare(baseline: Report, candidate: Report) -> Comparison:
    """What changed from ``baseline`` to ``candidate``.

    Raises ``IncompatibleError`` unless both score the same dataset, labels and cases with the
    same evaluator, metrics and ``k``. A different corpus inventory is allowed and noted.
    """
    problems = _incompatibilities(baseline, candidate)
    if problems:
        raise IncompatibleError(f"reports cannot be compared: {'; '.join(problems)}")
    scoring = baseline.scoring | candidate.scoring
    changes = []
    for old, new in zip(baseline.cases, candidate.cases, strict=True):
        before, after = _outcomes(old), _outcomes(new)
        for check in (*candidate.metric_versions, *REVIEW_KINDS):
            (was, was_score, was_detail), (now, score, detail) = before[check], after[check]
            direction = scoring[check][1] if check in scoring else None
            transition = _transition(was, now)
            # Citing nothing leaves no citation to check. That is the repair, not a loss.
            if (
                check == "citations_retrieved"
                and (was, now) == (State.PASS, State.NOT_APPLICABLE)
                and _declined_as_labelled(new)
            ):
                transition = "changed_state"
                detail = f"{detail}; the labels require abstention with no citations"
            changes.append(
                Change(
                    case_id=new.case_id,
                    scenario=new.scenario,
                    check=check,
                    before=was,
                    after=now,
                    transition=transition,
                    before_score=was_score,
                    after_score=score,
                    score_change=_movement(was_score, score, direction),
                    detail=detail,
                    detail_changed=was_detail != detail,
                )
            )

    notes = _notes(baseline, candidate)
    metrics: dict[str, dict[str, Any]] = {}
    old_tallies, new_tallies = baseline.metrics(), candidate.metrics()
    for name in candidate.metric_versions:
        old_tally: Tally = old_tallies[name]
        new_tally: Tally = new_tallies[name]
        direction = scoring[name][1] if name in scoring else None
        means = (old_tally.mean_score, new_tally.mean_score)
        verdict = None
        if means != (None, None):
            if _covered(baseline, name) != _covered(candidate, name):
                verdict = "not_comparable"
                notes.append(
                    f"COVERAGE CHANGED: {name} scored {old_tally.scored}/{old_tally.applicable} "
                    f"then {new_tally.scored}/{new_tally.applicable}; the cases differ, so "
                    f"its means are not comparable"
                )
            else:
                verdict = _movement(*means, direction) or "same"
        metrics[name] = {
            "direction": direction,
            "baseline": old_tally.to_dict(),
            "candidate": new_tally.to_dict(),
            "mean_change": verdict,
            "transitions": {
                transition: sum(c.check == name and c.transition == transition for c in changes)
                for transition in TRANSITIONS
            },
        }

    def passing(case: CaseReport) -> bool:
        states = [o.state for o in case.outcomes.values() if o.state is not State.NOT_APPLICABLE]
        return bool(states) and all(state is State.PASS for state in states)

    pairs = list(zip(baseline.cases, candidate.cases, strict=True))
    cases = {
        "missing": [new.case_id for _, new in pairs if new.observed is None],
        "system_error": [new.case_id for _, new in pairs if new.observed and new.observed["error"]],
        "previously_passing_now_not": [
            new.case_id for old, new in pairs if passing(old) and not passing(new)
        ],
    }
    found = [
        {(item.case_id, item.code) for item in report.diagnostics()}
        for report in (baseline, candidate)
    ]

    def identity(report: Report) -> dict[str, Any]:
        return {
            "system": dict(report.results["system"]),
            "results_sha256": report.results["sha256"],
            "report_sha256": report.content_sha256(),
            "compatibility": report.compatibility["status"],
        }

    return Comparison(
        baseline=identity(baseline),
        candidate=identity(candidate),
        k=candidate.k,
        notes=tuple(notes),
        changes=tuple(changes),
        metrics=metrics,
        cases=cases,
        new_diagnostics=tuple(sorted(found[1] - found[0])),
        resolved_diagnostics=tuple(sorted(found[0] - found[1])),
    )
