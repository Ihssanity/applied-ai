"""Version 1 of the evaluation contracts (draft).

``None`` always means "not labelled" or "not recorded". An empty list means
"explicitly none". The two are never merged.
"""

from __future__ import annotations

import hashlib
import json
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Annotated, Any, Literal, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    JsonValue,
    StringConstraints,
    ValidationError,
    model_validator,
)

from kernvix.errors import SchemaError

SCHEMA_VERSION = 1

# Bidirectional embeddings, overrides and isolates can reorder what a terminal shows.
_BIDI_CONTROLS = frozenset("\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")


def _visible(value: str) -> str:
    if all(unicodedata.category(char)[0] in "CZ" for char in value):
        raise ValueError("needs at least one visible character")
    return value


def _safe_id(value: str) -> str:
    if any(
        char in _BIDI_CONTROLS or unicodedata.category(char) in {"Cc", "Zl", "Zp"} for char in value
    ):
        raise ValueError("control characters are not allowed in identifiers")
    return _visible(value)


Id = Annotated[
    str, StringConstraints(min_length=1, pattern=r"^\S(.*\S)?$"), AfterValidator(_safe_id)
]
Text = Annotated[str, StringConstraints(pattern=r"\S"), AfterValidator(_visible)]
Fingerprint = Annotated[str, StringConstraints(pattern=r"^sha256:[0-9a-f]{64}$")]


def _integer(value: object) -> object:
    # Literal[1] alone accepts True and 1.0 because they compare equal to 1.
    if type(value) is not int:
        raise ValueError("schema_version must be an integer")
    return value


Version = Annotated[Literal[1], BeforeValidator(_integer)]
Granularity = Literal["document", "chunk"]
Count = Annotated[int, Field(ge=0)]
Amount = Annotated[float, Field(ge=0)]


class _Model(BaseModel):
    # Strict in Python as well as from files: "no" is not False. Freezing is shallow.
    model_config = ConfigDict(
        extra="forbid", frozen=True, strict=True, allow_inf_nan=False, hide_input_in_errors=True
    )

    @model_validator(mode="after")
    def _encodable(self) -> Self:
        for name in type(self).model_fields:
            _require_utf8(getattr(self, name))
        return self


def _require_utf8(value: object) -> None:
    """Reject lone surrogates, which would crash hashing and report writing."""
    if isinstance(value, str):
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            raise ValueError("text must be encodable as UTF-8") from None
    elif isinstance(value, dict):
        for key, item in value.items():
            _require_utf8(key)
            _require_utf8(item)
    elif isinstance(value, list):
        for item in value:
            _require_utf8(item)


def _schema_error(name: str, error: ValidationError, line: int | None = None) -> SchemaError:
    """Describe the first problem by location and rule, never by value."""
    first = error.errors(include_url=False, include_input=False, include_context=False)[0]
    field = ".".join(str(part)[:40] for part in first["loc"]) or None
    # Each file record is parsed alone, so pydantic's "line 1" would contradict the file line.
    reason = first["msg"].removeprefix("Value error, ").replace(" line 1 column", " column")
    return SchemaError(name, reason, line=line, field=field)


def _snapshot[M: _Model](model: M, name: str) -> M:
    """A detached, revalidated copy. Lists and dicts can be changed after validation."""
    try:
        # Dumping first matters: revalidating the instance itself can be a no-op.
        return type(model).model_validate(model.model_dump(warnings=False))
    except ValidationError as error:
        raise _schema_error(name, error) from None
    except (ValueError, RecursionError):
        raise SchemaError(name, "contains a value that cannot be copied") from None


def _hash(value: object) -> str:
    """SHA-256 of compact JSON with sorted keys and unescaped non-ASCII."""
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _require_unique(values: Sequence[object] | None, what: str) -> None:
    if values is not None and len(set(values)) != len(values):
        raise ValueError(f"{what} must not repeat")


def _normalize(text: str) -> str:
    """The one text-matching policy, used to validate labels and to score answers.

    Unicode NFKC, then case folding, removal of format characters (category Cf:
    zero-width spaces and joiners, direction marks, soft hyphens) and whitespace collapsing.
    Accents and Arabic diacritics stay significant. Never applied to IDs.
    """
    folded = unicodedata.normalize("NFKC", text).casefold()
    visible = "".join(char for char in folded if unicodedata.category(char) != "Cf")
    return " ".join(visible.split())


# Full stop, comma, and the Arabic decimal and thousands separators.
_NUMBER_SEPARATORS = frozenset(".,\u066b\u066c")


def _word_character(char: str) -> bool:
    # Marks count, so an Arabic diacritic belongs to its word.
    return char == "_" or unicodedata.category(char)[0] in "LMN"


def _inside_token(text: str, at: int) -> bool:
    """Whether cutting ``text`` before index ``at`` would split a word or a number."""
    if not 0 < at < len(text):
        return False
    before, after = text[at - 1], text[at]
    if _word_character(before) and _word_character(after):
        return True
    if after in _NUMBER_SEPARATORS:
        return before.isdecimal() and text[at + 1 : at + 2].isdecimal()
    if before in _NUMBER_SEPARATORS:
        return after.isdecimal() and text[max(at - 2, 0) : at - 1].isdecimal()
    return False


def _contains(text: str, phrase: str) -> bool:
    """Whether ``phrase`` occurs in ``text`` as whole words and numbers. Both are normalised."""
    start = text.find(phrase)
    while start >= 0:
        if not _inside_token(text, start) and not _inside_token(text, start + len(phrase)):
            return True
        start = text.find(phrase, start + 1)  # occurrences may overlap
    return False


class AnswerChecks(_Model):
    must_include: list[Text] = []
    must_not_include: list[Text] = []

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if not self.must_include and not self.must_not_include:
            raise ValueError("needs at least one string; use null for no checks")
        required = [_normalize(value) for value in self.must_include]
        if any(
            _contains(value, _normalize(banned))
            for banned in self.must_not_include
            for value in required
        ):
            raise ValueError("a must_not_include string occurs in a must_include string")
        return self


class Expected(_Model):
    behavior: Literal["answer", "abstain"] | None = None
    escalate: bool | None = None
    evidence: list[Id] | None = None
    citations: list[Id] | None = None
    citations_exhaustive: bool | None = None
    answer: Text | None = None
    answer_checks: AnswerChecks | None = None

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        _require_unique(self.evidence, "evidence IDs")
        _require_unique(self.citations, "citation IDs")
        if self.behavior == "abstain" and self.answer is not None:
            raise ValueError("an expected answer contradicts behavior 'abstain'")
        if self.evidence == [] and self.citations:
            raise ValueError("expected citations contradict an empty evidence list")
        if self.citations is None and self.citations_exhaustive is not None:
            raise ValueError("citations_exhaustive needs a citations label")
        if self.citations == [] and self.citations_exhaustive is False:
            raise ValueError("an empty citations list is always exhaustive")
        if self.answer is not None and self.answer_checks is not None:
            answer = _normalize(self.answer)
            banned_phrases = self.answer_checks.must_not_include
            if any(_contains(answer, _normalize(banned)) for banned in banned_phrases):
                raise ValueError("a must_not_include string occurs in the expected answer")
        return self


class Case(_Model):
    id: Id
    query: Text
    scenario: Id
    split: Literal["dev", "heldout"] = "dev"
    expected: Expected = Field(default_factory=Expected)
    notes: str | None = None
    metadata: dict[str, JsonValue] = {}


class DatasetHeader(_Model):
    kind: Literal["dataset"]
    schema_version: Version
    dataset_id: Id
    dataset_version: Id
    # What an evidence ID names. Declared, never inferred: IDs stay opaque.
    evidence_granularity: Granularity | None = None


class Dataset(DatasetHeader):
    kind: Literal["dataset"] = "dataset"
    schema_version: Version = 1
    cases: list[Case] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique_cases(self) -> Self:
        _require_unique([case.id for case in self.cases], "case IDs")
        return self

    @property
    def fingerprint(self) -> str:
        """Identifies what a system under test receives: each case's ID, query and metadata.

        Labels, notes, scenario, split and case order leave it unchanged, so saved
        results survive a label correction.
        """
        inputs = [
            [case.id, case.query, case.metadata]
            for case in sorted(self.cases, key=lambda case: case.id)
        ]
        return _hash(inputs)

    @property
    def label_fingerprint(self) -> str:
        """Identifies how cases are judged: expected values, scenario, split, granularity.

        Case order, notes, object key order and the order inside label lists do not count.
        """
        return _label_fingerprint(
            (
                (case.id, case.expected.model_dump(mode="json"), case.scenario, case.split)
                for case in self.cases
            ),
            self.evidence_granularity,
        )


def _canonical_labels(expected: dict[str, Any]) -> dict[str, Any]:
    """Expected values with the order inside label lists removed. Changes ``expected``."""
    checks = expected["answer_checks"] = dict(expected["answer_checks"] or {}) or None
    for holder, names in (
        (expected, ("evidence", "citations")),
        (checks or {}, ("must_include", "must_not_include")),
    ):
        for name in names:
            if holder.get(name) is not None:
                holder[name] = sorted(holder[name])
    return expected


def _label_fingerprint(
    cases: Iterable[tuple[str, dict[str, Any], str, str]], granularity: str | None
) -> str:
    """``cases`` are (ID, expected values as a dict, scenario, split), in any order."""
    records = [
        [case_id, _canonical_labels(dict(expected)), scenario, split]
        for case_id, expected, scenario, split in sorted(cases, key=lambda case: case[0])
    ]
    return _hash({"cases": records, "evidence_granularity": granularity})


class RetrievedEvidence(_Model):
    id: Id
    rank: int = Field(ge=1)
    score: float | None = None
    text: str | None = None


class Usage(_Model):
    input_tokens: Count | None = None
    output_tokens: Count | None = None
    cost_usd: Amount | None = None


class ResultError(_Model):
    type: Id
    message: str = ""


class Result(_Model):
    case_id: Id
    answer: str | None = None
    abstained: bool | None = None
    escalated: bool | None = None
    retrieved: list[RetrievedEvidence] | None = None
    citations: list[Id] | None = None
    latency_ms: Amount | None = None
    usage: Usage | None = None
    error: ResultError | None = None
    run_id: Id | None = None
    metadata: dict[str, JsonValue] = {}

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.retrieved is not None:
            _require_unique([item.rank for item in self.retrieved], "ranks")
        _require_unique(self.citations, "citation IDs")
        if self.error is not None and (self.answer is not None or self.abstained is not None):
            raise ValueError("a failed result cannot also report an answer or abstention")
        return self


class SystemInfo(_Model):
    name: Id
    version: Id


class DatasetRef(_Model):
    """The dataset a producer says it ran."""

    id: Id
    version: Id | None = None
    fingerprint: Fingerprint | None = None


class ResultSetHeader(_Model):
    kind: Literal["results"]
    schema_version: Version
    system: SystemInfo
    dataset: DatasetRef | None = None
    # What the retrieved and cited IDs name. None means the producer did not say.
    evidence_granularity: Granularity | None = None
    settings: dict[str, JsonValue] = {}
    # The case IDs the producer chose to run, when it ran only some of them.
    subset: list[Id] | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def _unique_subset(self) -> Self:
        _require_unique(self.subset, "subset case IDs")
        return self


class ResultSet(ResultSetHeader):
    kind: Literal["results"] = "results"
    schema_version: Version = 1
    results: list[Result]

    @model_validator(mode="after")
    def _unique_results(self) -> Self:
        _require_unique([result.case_id for result in self.results], "case IDs")
        if self.subset is not None:
            selected = set(self.subset)
            if any(result.case_id not in selected for result in self.results):
                raise ValueError("a result is outside the declared subset")
        return self


Judgment = Literal["pass", "fail"]


class Review(_Model):
    """A person's judgment of one evaluated result. ``None`` means not judged.

    ``subject_sha256`` is the ``review_subject`` that a report shows for the case. It binds the
    judgment to the query, labels, answer, citations and retrieved evidence that were seen.
    """

    case_id: Id
    subject_sha256: Fingerprint
    correctness: Judgment | None = None
    grounding: Judgment | None = None
    reviewer: Id
    note: str = ""

    @model_validator(mode="after")
    def _judges_something(self) -> Self:
        if self.correctness is None and self.grounding is None:
            raise ValueError("needs a correctness or a grounding judgment")
        return self


class ReviewHeader(_Model):
    kind: Literal["reviews"]
    schema_version: Version


def _review_subject(granularity: str | None, case: Case, result: Result) -> str:
    """What a reviewer looked at. Any change to it makes an earlier review stale.

    ``granularity`` is what the evidence IDs name: the dataset's declaration, otherwise the
    results'. They cannot disagree.
    """
    retrieved = result.retrieved
    return _hash(
        {
            "case": [case.id, case.query, case.metadata],
            "expected": _canonical_labels(case.expected.model_dump(mode="json")),
            "evidence_granularity": [granularity],
            "answer": result.answer,
            "abstained": result.abstained,
            "escalated": result.escalated,
            "citations": None if result.citations is None else sorted(result.citations),
            "retrieved": None
            if retrieved is None
            else sorted([item.rank, item.id, item.text] for item in retrieved),
        }
    )


class Corpus(_Model):
    kind: Literal["corpus"] = "corpus"
    schema_version: Version = 1
    corpus_version: Id | None = None
    ids: list[Id]

    @model_validator(mode="after")
    def _unique_ids(self) -> Self:
        _require_unique(self.ids, "IDs")
        return self


@dataclass(frozen=True)
class Compatibility:
    """Whether saved results belong to a dataset.

    ``verified``: ID and input fingerprint match. ``unverified``: nothing contradicts
    the dataset, but no fingerprint proves it. ``incompatible``: a declared
    identity or evidence granularity differs, a result refers to a case the
    dataset does not have, or the declared subset does not fit the dataset. ``status`` says
    nothing about granularity unless ``granularity_checked`` is true, which needs both sides
    to declare it.
    """

    status: Literal["verified", "unverified", "incompatible"]
    problems: tuple[str, ...]
    missing_case_ids: tuple[str, ...]
    unknown_case_ids: tuple[str, ...]
    granularity_checked: bool


def check_compatibility(dataset: Dataset, results: ResultSet) -> Compatibility:
    """Revalidates both inputs, so a mutation made after loading raises SchemaError."""
    return _compatibility(_snapshot(dataset, "<dataset>"), _snapshot(results, "<results>"))


def _compatibility(dataset: Dataset, results: ResultSet) -> Compatibility:
    case_ids = [case.id for case in dataset.cases]
    result_ids = [result.case_id for result in results.results]
    answered, known = set(result_ids), set(case_ids)
    missing = tuple(case_id for case_id in case_ids if case_id not in answered)
    unknown = tuple(case_id for case_id in result_ids if case_id not in known)

    declared = results.dataset
    mismatches: list[str] = []
    if declared is not None:
        if declared.id != dataset.dataset_id:
            mismatches.append("results declare a different dataset ID")
        if declared.version is not None and declared.version != dataset.dataset_version:
            mismatches.append("results declare a different dataset version")
        if declared.fingerprint is not None and declared.fingerprint != dataset.fingerprint:
            mismatches.append("results declare a different dataset fingerprint")
    if unknown:
        mismatches.append("results contain case IDs that the dataset does not have")
    if results.subset is not None:
        selected = set(results.subset)
        if selected - known:
            mismatches.append("the declared subset names case IDs that the dataset does not have")
        elif selected == known:
            mismatches.append("the declared subset names every case, so it is not a subset")
    granularity = (dataset.evidence_granularity, results.evidence_granularity)
    checked = None not in granularity
    if checked and granularity[0] != granularity[1]:
        mismatches.append("results declare a different evidence granularity")

    status: Literal["verified", "unverified", "incompatible"] = "verified"
    problems: tuple[str, ...] = ()
    if mismatches:
        status, problems = "incompatible", tuple(mismatches)
    elif declared is None or declared.fingerprint is None:
        status, problems = "unverified", ("results carry no dataset fingerprint",)
    return Compatibility(status, problems, missing, unknown, checked)
