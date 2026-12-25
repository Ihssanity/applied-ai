"""Offline evaluation: contracts, loading, capture, scoring and reports.

Comparison, diagnostics and release gates are not implemented yet.
"""

from applied_ai.errors import ConfigError, IncompatibleError, SchemaError
from applied_ai.evaluation.capturing import CaseInput, capture
from applied_ai.evaluation.io import load_corpus, load_dataset, load_results, save_results
from applied_ai.evaluation.metrics import Metric, Outcome, State
from applied_ai.evaluation.report import CaseReport, Failure, Report, Tally
from applied_ai.evaluation.runner import evaluate
from applied_ai.evaluation.schema import (
    SCHEMA_VERSION,
    AnswerChecks,
    Case,
    Compatibility,
    Corpus,
    Dataset,
    DatasetRef,
    Expected,
    Result,
    ResultError,
    ResultSet,
    RetrievedEvidence,
    SystemInfo,
    Usage,
    check_compatibility,
)

__all__ = [
    "SCHEMA_VERSION",
    "AnswerChecks",
    "Case",
    "CaseInput",
    "CaseReport",
    "Compatibility",
    "ConfigError",
    "Corpus",
    "Dataset",
    "DatasetRef",
    "Expected",
    "Failure",
    "IncompatibleError",
    "Metric",
    "Outcome",
    "Report",
    "Result",
    "ResultError",
    "ResultSet",
    "RetrievedEvidence",
    "SchemaError",
    "State",
    "SystemInfo",
    "Tally",
    "Usage",
    "capture",
    "check_compatibility",
    "evaluate",
    "load_corpus",
    "load_dataset",
    "load_results",
    "save_results",
]
