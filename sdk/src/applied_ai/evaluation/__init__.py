"""Evaluation contracts: versioned datasets, saved results and corpus inventories.

Scoring is not implemented yet.
"""

from applied_ai.errors import SchemaError
from applied_ai.evaluation.io import load_corpus, load_dataset, load_results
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
    "Compatibility",
    "Corpus",
    "Dataset",
    "DatasetRef",
    "Expected",
    "Result",
    "ResultError",
    "ResultSet",
    "RetrievedEvidence",
    "SchemaError",
    "SystemInfo",
    "Usage",
    "check_compatibility",
    "load_corpus",
    "load_dataset",
    "load_results",
]
