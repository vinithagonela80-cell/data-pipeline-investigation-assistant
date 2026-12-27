"""Orchestrate an explicitly ordered investigation using the pairwise engine."""

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import BinaryIO

from .comparison import PairLimits, compare_checkpoints
from .ingestion import CsvLimits, CsvValidationError, read_checkpoint
from .models import Checkpoint, CheckpointSummary, ComparisonStatus, PairResult


OUTCOME_LABELS = {
    ComparisonStatus.COMPLETED: "Completed",
    ComparisonStatus.INCOMPLETE: "Partial coverage",
    ComparisonStatus.AWAITING_CONFIRMATION: "Awaiting schema confirmation",
    ComparisonStatus.BLOCKED: "Blocked",
}
UNLOCALIZED_DIVERGENCE = "Cannot be localized from adjacent comparisons"
NO_ADJACENT_RECORD_COMPARISONS = (
    "No adjacent record-level comparisons could be made. "
    "The first record-level divergence cannot be localized."
)
NO_OBSERVED_DIFFERENCES_WITH_GAPS = (
    "No record-level differences were observed in the adjacent comparisons that ran. "
    "Adjacent record coverage was incomplete, so differences cannot be ruled out."
)


def comparison_outcome(statuses: Sequence[ComparisonStatus]) -> ComparisonStatus:
    """Summarize available evidence across adjacent and endpoint comparisons."""
    if statuses and all(status == ComparisonStatus.COMPLETED for status in statuses):
        return ComparisonStatus.COMPLETED
    if any(status in (ComparisonStatus.COMPLETED, ComparisonStatus.INCOMPLETE, ComparisonStatus.PRESENCE_ONLY)
           for status in statuses):
        return ComparisonStatus.INCOMPLETE
    if ComparisonStatus.AWAITING_CONFIRMATION in statuses:
        return ComparisonStatus.AWAITING_CONFIRMATION
    return ComparisonStatus.BLOCKED


@dataclass(frozen=True, slots=True)
class CheckpointInput:
    """A display name and a caller-owned binary stream positioned at the CSV start."""

    name: str
    source: BinaryIO = field(repr=False)


@dataclass(frozen=True, slots=True)
class ComparisonSettings:
    key_columns: tuple[str, ...]
    column_mapping: Mapping[str, str] = field(default_factory=dict)
    confirm_schema: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.confirm_schema, bool):
            raise ValueError("Schema confirmation must be True or False.")


@dataclass(frozen=True, slots=True)
class InvestigationLimits:
    max_checkpoints: int = 8
    max_total_bytes: int = 20 * 1024 * 1024
    max_total_cells: int = 1_000_000
    csv: CsvLimits = CsvLimits()
    pair: PairLimits = PairLimits()

    def __post_init__(self) -> None:
        budgets = (self.max_checkpoints, self.max_total_bytes, self.max_total_cells)
        if any(type(budget) is not int for budget in budgets):
            raise ValueError("Investigation limits must be integers.")
        if self.max_checkpoints < 2 or min(self.max_total_bytes, self.max_total_cells) < 0:
            raise ValueError("Set a checkpoint limit of at least two and nonnegative input budgets.")


class InvestigationValidationError(ValueError):
    """The input or configuration must be corrected before comparisons can run."""


@dataclass(frozen=True, slots=True)
class TransitionResult:
    """One-based checkpoint positions and the settings and evidence for this comparison."""

    before_position: int
    after_position: int
    settings: ComparisonSettings
    comparison: PairResult


@dataclass(frozen=True, slots=True)
class Divergence:
    """One-based adjacent transition number and any earlier unresolved comparisons."""

    transition_number: int
    earlier_unresolved_transitions: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class InvestigationResult:
    checkpoints: tuple[CheckpointSummary, ...]
    transitions: tuple[TransitionResult, ...]
    source_to_final: TransitionResult
    transition_status_counts: dict[ComparisonStatus, int]
    unresolved_record_transitions: tuple[int, ...]
    first_structural_divergence: Divergence | None
    first_record_divergence: Divergence | None
    record_summary: str
    omitted_transition_findings: int
    input_bytes: int
    input_cells: int
    schema_version: int = 1

    @property
    def outcome(self) -> ComparisonStatus:
        return comparison_outcome(tuple(
            item.comparison.status for item in (*self.transitions, self.source_to_final)
        ))


def investigate(
    inputs: Sequence[CheckpointInput],
    *,
    key_columns: tuple[str, ...],
    transition_settings: Mapping[tuple[str, str], ComparisonSettings] | None = None,
    source_to_final_settings: ComparisonSettings | None = None,
    limits: InvestigationLimits = InvestigationLimits(),
) -> InvestigationResult:
    """Read and compare the supplied checkpoints in order, with explicit pair overrides.

    Malformed CSV or exhausted input budgets reject the entire input. A checkpoint
    with unusable keys stays in the sequence and blocks its affected comparisons.
    The endpoint summary uses separate settings where supplied.
    """
    if not 2 <= len(inputs) <= limits.max_checkpoints:
        raise InvestigationValidationError(
            f"Supply between 2 and {limits.max_checkpoints} ordered checkpoints."
        )

    names = tuple(item.name for item in inputs)
    if any(not name.strip() or not name.isprintable() for name in names):
        raise InvestigationValidationError("Checkpoint names must be nonblank printable labels.")
    if len(set(name.strip().casefold() for name in names)) != len(names):
        raise InvestigationValidationError("Checkpoint names must be unique.")
    adjacent_names = tuple(zip(names, names[1:]))
    overrides = dict(transition_settings or {})
    if any(pair not in adjacent_names for pair in overrides):
        raise InvestigationValidationError(
            "Transition settings must name consecutive checkpoints in the supplied order."
        )

    checkpoints = []
    input_bytes = input_cells = 0
    for position, item in enumerate(inputs, start=1):
        remaining_bytes = limits.max_total_bytes - input_bytes
        remaining_cells = limits.max_total_cells - input_cells
        effective = replace(
            limits.csv,
            max_bytes=min(limits.csv.max_bytes, remaining_bytes),
            max_cells=min(limits.csv.max_cells, remaining_cells),
        )
        try:
            checkpoint = read_checkpoint(item.name, item.source, limits=effective)
        except CsvValidationError as exc:
            raise InvestigationValidationError(
                f"Checkpoint {position} could not be loaded: {exc} "
                f"Remaining investigation budget: {remaining_bytes} bytes and "
                f"{remaining_cells} data cells."
            ) from None
        checkpoints.append(checkpoint)
        input_bytes += checkpoint.summary.byte_count
        input_cells += checkpoint.summary.row_count * len(checkpoint.summary.columns)

    defaults = ComparisonSettings(key_columns)
    transitions = tuple(
        _compare_transition(
            earlier, later, position, position + 1, overrides.get(names_pair, defaults), limits.pair
        )
        for position, (earlier, later, names_pair) in enumerate(
            zip(checkpoints[:-1], checkpoints[1:], adjacent_names, strict=True), start=1
        )
    )
    if len(checkpoints) == 2 and source_to_final_settings is None:
        endpoint = transitions[0]
    else:
        endpoint = _compare_transition(
            checkpoints[0], checkpoints[-1], 1, len(checkpoints),
            source_to_final_settings or defaults, limits.pair,
        )

    statuses = Counter(item.comparison.status for item in transitions)
    unresolved = tuple(
        number for number, item in enumerate(transitions, start=1)
        if item.comparison.status != ComparisonStatus.COMPLETED
    )
    first_structural = None
    first_record = None
    for number, item in enumerate(transitions, start=1):
        comparison = item.comparison
        if first_structural is None and (comparison.removed_columns or comparison.added_columns):
            first_structural = Divergence(number)
        counts = comparison.counts
        if first_record is None and counts and (counts.missing or counts.additional or counts.changed):
            first_record = Divergence(number, tuple(gap for gap in unresolved if gap < number))

    return InvestigationResult(
        checkpoints=tuple(item.summary for item in checkpoints),
        transitions=transitions,
        source_to_final=endpoint,
        transition_status_counts={status: statuses[status] for status in ComparisonStatus},
        unresolved_record_transitions=unresolved,
        first_structural_divergence=first_structural,
        first_record_divergence=first_record,
        record_summary=_record_summary(first_record, transitions, unresolved),
        omitted_transition_findings=sum(item.comparison.omitted_findings for item in transitions),
        input_bytes=input_bytes,
        input_cells=input_cells,
    )


def _compare_transition(
    earlier: Checkpoint,
    later: Checkpoint,
    before_position: int,
    after_position: int,
    settings: ComparisonSettings,
    limits: PairLimits,
) -> TransitionResult:
    used = replace(settings, column_mapping=dict(settings.column_mapping))
    comparison = compare_checkpoints(
        earlier, later, used.key_columns, column_mapping=used.column_mapping,
        confirm_schema=used.confirm_schema, limits=limits,
    )
    return TransitionResult(before_position, after_position, used, comparison)


def _record_summary(
    first: Divergence | None,
    transitions: tuple[TransitionResult, ...],
    unresolved: tuple[int, ...],
) -> str:
    if first is None:
        if all(item.comparison.counts is None for item in transitions):
            return NO_ADJACENT_RECORD_COMPARISONS
        if unresolved:
            return NO_OBSERVED_DIFFERENCES_WITH_GAPS
        return "No record-level differences were observed across the supplied transitions."

    comparison = transitions[first.transition_number - 1].comparison
    message = (
        f"First observed record-level divergence at transition {first.transition_number} "
        f"({comparison.before.name!r} to {comparison.after.name!r})."
    )
    if first.earlier_unresolved_transitions:
        message += " Earlier record coverage was incomplete, so an earlier divergence cannot be ruled out."
    if comparison.status != ComparisonStatus.COMPLETED:
        message += " The observed transition had limited record coverage."
    return message
