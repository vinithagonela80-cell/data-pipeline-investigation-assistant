"""Structured inputs and results for a two-checkpoint comparison."""

from dataclasses import dataclass, field
from enum import StrEnum


BusinessKey = tuple[str, ...]
ColumnPair = tuple[str, str]


@dataclass(frozen=True, slots=True)
class CheckpointSummary:
    name: str
    columns: tuple[str, ...]
    row_count: int
    null_counts: dict[str, int]
    byte_count: int


@dataclass(frozen=True, slots=True)
class Checkpoint:
    summary: CheckpointSummary
    rows: tuple[tuple[str, ...], ...] = field(repr=False)


@dataclass(frozen=True, slots=True)
class KeyValidation:
    """Exact issue counts and capped examples indexed by one-based data row."""

    columns: tuple[str, ...]
    missing_columns: tuple[str, ...]
    blank_row_count: int | None
    blank_row_examples: tuple[int, ...]
    duplicate_key_count: int | None
    duplicate_row_count: int | None
    duplicate_key_examples: tuple[BusinessKey, ...]


class ComparisonStatus(StrEnum):
    AWAITING_CONFIRMATION = "awaiting_confirmation"
    BLOCKED = "blocked"
    INCOMPLETE = "incomplete"
    PRESENCE_ONLY = "presence_only"
    COMPLETED = "completed"


class FindingKind(StrEnum):
    MISSING = "missing"
    ADDITIONAL = "additional"
    CHANGED = "changed"


@dataclass(frozen=True, slots=True)
class Finding:
    kind: FindingKind
    key: BusinessKey
    columns: ColumnPair | None = None
    before: str | None = None
    after: str | None = None


@dataclass(frozen=True, slots=True)
class RecordCounts:
    """Counts over the compared fields. Value counts are unavailable for presence-only runs."""

    missing: int
    additional: int
    shared: int
    changed: int | None
    unchanged: int | None


@dataclass(frozen=True, slots=True)
class PairResult:
    """Coverage and structural evidence with optional record counts and bounded details."""

    status: ComparisonStatus
    before: CheckpointSummary
    after: CheckpointSummary
    before_keys: KeyValidation | None = None
    after_keys: KeyValidation | None = None
    removed_columns: tuple[str, ...] = ()
    added_columns: tuple[str, ...] = ()
    unmatched_before: tuple[str, ...] = ()
    unmatched_after: tuple[str, ...] = ()
    comparable_columns: tuple[ColumnPair, ...] = ()
    issues: tuple[str, ...] = ()
    counts: RecordCounts | None = None
    affected_columns: tuple[ColumnPair, ...] = ()
    findings: tuple[Finding, ...] = ()
    omitted_findings: int = 0
