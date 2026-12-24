"""Compare two CSV checkpoints under an explicit business-key and schema policy."""

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace

import pandas as pd

from .models import (
    BusinessKey,
    Checkpoint,
    ColumnPair,
    ComparisonStatus,
    Finding,
    FindingKind,
    KeyValidation,
    PairResult,
    RecordCounts,
)


@dataclass(frozen=True, slots=True)
class PairLimits:
    max_bytes: int = 20 * 1024 * 1024
    max_cells: int = 1_000_000
    max_findings: int = 1_000
    max_key_examples: int = 20

    def __post_init__(self) -> None:
        limits = (self.max_bytes, self.max_cells, self.max_findings, self.max_key_examples)
        if any(type(limit) is not int for limit in limits):
            raise ValueError("Pair limits must be integers.")
        if min(limits) < 0:
            raise ValueError("Pair limits must be nonnegative.")


def _validate_keys(
    checkpoint: Checkpoint,
    columns: tuple[str, ...],
    unavailable: tuple[str, ...],
    example_limit: int,
) -> tuple[KeyValidation, dict[BusinessKey, tuple[str, ...]]]:
    if unavailable:
        return KeyValidation(columns, unavailable, None, (), None, None, ()), {}

    indexes = tuple(checkpoint.summary.columns.index(column) for column in columns)
    key_counts: Counter[BusinessKey] = Counter()
    row_by_key: dict[BusinessKey, tuple[str, ...]] = {}
    blank_count = 0
    blank_examples: list[int] = []
    for row_number, row in enumerate(checkpoint.rows, start=1):
        key = tuple(row[index] for index in indexes)
        if any(not part.strip() for part in key):
            blank_count += 1
            if len(blank_examples) < example_limit:
                blank_examples.append(row_number)
            continue
        key_counts[key] += 1
        row_by_key.setdefault(key, row)

    duplicates = {key: count for key, count in key_counts.items() if count > 1}
    validation = KeyValidation(
        columns, (), blank_count, tuple(blank_examples), len(duplicates),
        sum(duplicates.values()), tuple(duplicates)[:example_limit],
    )
    # An invalid index is never returned to the record comparator.
    return validation, {} if blank_count or duplicates else row_by_key


def _mapping_issues(
    mapping: Mapping[str, str], before: tuple[str, ...], after: tuple[str, ...]
) -> tuple[str, ...]:
    issues = [
        f"Incompatible mapping {left!r} to {right!r}: a field is missing."
        for left, right in mapping.items()
        if left not in before or right not in after
    ]
    if len(set(mapping.values())) != len(mapping):
        issues.append("Incompatible mapping: multiple earlier fields use the same later field.")
    return tuple(issues)


def compare_checkpoints(
    before: Checkpoint,
    after: Checkpoint,
    key_columns: Sequence[str],
    *,
    column_mapping: Mapping[str, str] | None = None,
    confirm_schema: bool = False,
    limits: PairLimits = PairLimits(),
) -> PairResult:
    """Compare a pair using earlier column names and earlier-to-later mappings.

    A schema decision applies to this call's inputs and mapping. Retained details
    are bounded independently of aggregate counts and coverage.
    """
    if not isinstance(confirm_schema, bool):
        raise ValueError("Schema confirmation must be True or False.")
    left, right = before.summary, after.summary
    removed = tuple(column for column in left.columns if column not in right.columns)
    added = tuple(column for column in right.columns if column not in left.columns)
    base = PairResult(
        ComparisonStatus.BLOCKED, left, right, removed_columns=removed, added_columns=added
    )
    if left.byte_count + right.byte_count > limits.max_bytes:
        return replace(base, issues=(f"Checkpoint pair exceeds {limits.max_bytes} input bytes.",))
    cells = left.row_count * len(left.columns) + right.row_count * len(right.columns)
    if cells > limits.max_cells:
        return replace(base, issues=(f"Checkpoint pair exceeds {limits.max_cells} input cells.",))

    selected = (key_columns,) if isinstance(key_columns, str) else tuple(key_columns)
    if not selected or len(set(selected)) != len(selected) or any(
        not name.strip() for name in selected
    ):
        return replace(base, issues=("Select one or more distinct business-key columns.",))

    explicit = dict(column_mapping or {})
    mapping_issues = _mapping_issues(explicit, left.columns, right.columns)
    # Keep safe key validation available when the proposed value mapping is invalid.
    existing_targets = {
        earlier: later for earlier, later in explicit.items()
        if earlier in left.columns and later in right.columns
    }
    target_counts = Counter(existing_targets.values())
    valid_targets = {
        earlier: later for earlier, later in existing_targets.items() if target_counts[later] == 1
    }
    reserved = set(valid_targets.values())
    pairs = {
        column: valid_targets[column] if column in valid_targets else column
        for column in left.columns
        if column in valid_targets
        or (column not in explicit and column not in reserved and column in right.columns)
    }
    left_missing = tuple(column for column in selected if column not in left.columns)
    right_keys = tuple(pairs.get(column, explicit.get(column, column)) for column in selected)
    right_key_counts = Counter(right_keys)
    right_missing = tuple(dict.fromkeys(
        later for earlier, later in zip(selected, right_keys, strict=True)
        if later not in right.columns
        or right_key_counts[later] > 1
        or (earlier in left.columns and earlier not in pairs)
    ))
    before_keys, before_rows = _validate_keys(before, selected, left_missing, limits.max_key_examples)
    after_keys, after_rows = _validate_keys(after, right_keys, right_missing, limits.max_key_examples)
    unmatched_before = tuple(column for column in left.columns if column not in pairs)
    unmatched_after = tuple(column for column in right.columns if column not in pairs.values())
    value_pairs = tuple(
        (column, pairs[column]) for column in left.columns
        if column in pairs and column not in selected
    )
    base = replace(
        base, before_keys=before_keys, after_keys=after_keys, unmatched_before=unmatched_before,
        unmatched_after=unmatched_after, comparable_columns=value_pairs,
    )

    issues = list(mapping_issues)
    for side, checkpoint, keys in (("Earlier", left, before_keys), ("Later", right, after_keys)):
        if keys.missing_columns:
            issues.append(
                f"{side} checkpoint {checkpoint.name!r} has missing or unmappable key fields:"
                f" {keys.missing_columns!r}."
            )
        if keys.blank_row_count:
            issues.append(
                f"{side} checkpoint {checkpoint.name!r} has {keys.blank_row_count} blank or null key rows."
            )
        if keys.duplicate_key_count:
            issues.append(
                f"{side} checkpoint {checkpoint.name!r} has {keys.duplicate_key_count} duplicate keys."
            )
    if issues:
        return replace(base, issues=tuple(issues))

    if not confirm_schema and (removed or added or any(a != b for a, b in explicit.items())):
        return replace(
            base,
            status=ComparisonStatus.AWAITING_CONFIRMATION,
            issues=("Confirm the proposed comparable columns or revise the inputs and mapping.",),
        )

    return _compare_records(base, before_rows, after_rows, limits.max_findings)


def _compare_records(
    result: PairResult,
    before: dict[BusinessKey, tuple[str, ...]],
    after: dict[BusinessKey, tuple[str, ...]],
    detail_limit: int,
) -> PairResult:
    missing = [key for key in before if key not in after]
    additional = [key for key in after if key not in before]
    shared = [key for key in before if key in after]
    findings = [Finding(FindingKind.MISSING, key) for key in missing[:detail_limit]]
    remaining = detail_limit - len(findings)
    findings.extend(Finding(FindingKind.ADDITIONAL, key) for key in additional[:remaining])
    total = len(missing) + len(additional)

    if not result.comparable_columns:
        return replace(
            result,
            status=ComparisonStatus.PRESENCE_ONLY,
            issues=("No comparable non-key columns. Only key presence was compared.",),
            counts=RecordCounts(len(missing), len(additional), len(shared), None, None),
            findings=tuple(findings),
            omitted_findings=total - len(findings),
        )

    changed_rows: set[int] = set()
    affected: list[ColumnPair] = []
    for columns in result.comparable_columns:
        earlier = result.before.columns.index(columns[0])
        later = result.after.columns.index(columns[1])
        old = pd.Series([before[key][earlier] for key in shared], dtype=object)
        new = pd.Series([after[key][later] for key in shared], dtype=object)
        positions = old.ne(new).to_numpy().nonzero()[0].tolist()
        if positions:
            affected.append(columns)
            changed_rows.update(positions)
            total += len(positions)
            remaining = detail_limit - len(findings)
            findings.extend(
                Finding(FindingKind.CHANGED, shared[pos], columns, old.iat[pos], new.iat[pos])
                for pos in positions[:remaining]
            )

    incomplete = bool(result.unmatched_before or result.unmatched_after)
    return replace(
        result,
        status=ComparisonStatus.INCOMPLETE if incomplete else ComparisonStatus.COMPLETED,
        issues=("Record counts cover the comparable columns only.",) if incomplete else (),
        counts=RecordCounts(
            len(missing), len(additional), len(shared), len(changed_rows), len(shared) - len(changed_rows)
        ),
        affected_columns=tuple(affected),
        findings=tuple(findings),
        omitted_findings=total - len(findings),
    )
