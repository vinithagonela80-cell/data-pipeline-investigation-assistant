from contextlib import ExitStack
from io import BytesIO
from pathlib import Path

import pytest

from pipeline_investigation import investigation
from pipeline_investigation.comparison import PairLimits
from pipeline_investigation.ingestion import CsvLimits
from pipeline_investigation.investigation import (
    CheckpointInput,
    ComparisonSettings,
    Divergence,
    InvestigationLimits,
    InvestigationValidationError,
    investigate,
)
from pipeline_investigation.models import ComparisonStatus, RecordCounts


def inputs(*datasets):
    return [CheckpointInput(name, BytesIO(csv.encode())) for name, csv in datasets]


def orders_chain():
    directory = Path(__file__).resolve().parents[1] / "sample_data"
    return (
        ("Orders Source", directory / "orders_source.csv"),
        ("After Join", directory / "orders_after_join.csv"),
        ("After Transformation", directory / "orders_after_transformation.csv"),
        ("Final Output", directory / "orders_final.csv"),
    )


def test_synthetic_orders_pipeline_matches_independent_expectations():
    fixtures = orders_chain()
    with ExitStack() as stack:
        sources = [CheckpointInput(name, stack.enter_context(path.open("rb"))) for name, path in fixtures]
        result = investigate(sources, key_columns=("order_id",))
        assert all(not item.source.closed for item in sources)

    assert [item.name for item in result.checkpoints] == [name for name, _ in fixtures]
    assert [(item.before_position, item.after_position) for item in result.transitions] == [
        (1, 2), (2, 3), (3, 4)
    ]
    assert [item.comparison.counts for item in result.transitions] == [
        RecordCounts(0, 0, 6, 0, 6),
        RecordCounts(1, 1, 5, 2, 3),
        RecordCounts(0, 0, 6, 0, 6),
    ]
    assert not result.transitions[0].comparison.findings
    assert not result.transitions[2].comparison.findings
    assert result.transitions[1].comparison.affected_columns == (
        ("amount", "amount"), ("shipping_zone", "shipping_zone")
    )
    assert result.first_structural_divergence is None
    assert result.first_record_divergence == Divergence(2)
    assert "After Join" in result.record_summary and "After Transformation" in result.record_summary
    assert result.unresolved_record_transitions == ()
    assert result.transition_status_counts[ComparisonStatus.COMPLETED] == 3
    assert (result.source_to_final.before_position, result.source_to_final.after_position) == (1, 4)
    assert result.source_to_final.comparison.counts == RecordCounts(1, 1, 5, 2, 3)
    assert result.input_cells == 72


def test_endpoint_can_hide_intermediate_changes_and_does_not_replace_adjacent_evidence():
    result = investigate(
        inputs(("Source", "id,v\n1,A\n"), ("Middle", "id,v\n1,B\n"), ("Final", "id,v\n1,A\n")),
        key_columns=("id",), limits=InvestigationLimits(pair=PairLimits(max_findings=0)),
    )
    assert [item.comparison.counts.changed for item in result.transitions] == [1, 1]
    assert result.first_record_divergence == Divergence(1)
    assert result.source_to_final.comparison.counts == RecordCounts(0, 0, 1, 0, 1)
    assert result.omitted_transition_findings == 2
    assert not result.transitions[0].comparison.findings


def test_blocked_earlier_pair_is_kept_and_limits_the_first_observation():
    result = investigate(
        inputs(("Source", "id,v\n1,A\n1,B\n"), ("Middle", "id,v\n1,A\n"), ("Final", "id,v\n1,C\n")),
        key_columns=("id",),
    )
    blocked, valid = (item.comparison for item in result.transitions)
    assert blocked.status == ComparisonStatus.BLOCKED
    assert blocked.before_keys.duplicate_key_count == 1
    assert blocked.counts is None
    assert valid.counts == RecordCounts(0, 0, 1, 1, 0)
    assert result.first_record_divergence == Divergence(2, (1,))
    assert result.unresolved_record_transitions == (1,)
    assert result.transition_status_counts[ComparisonStatus.BLOCKED] == 1
    assert "earlier divergence cannot be ruled out" in result.record_summary
    assert result.source_to_final.comparison.status == ComparisonStatus.BLOCKED


def test_first_schema_divergence_can_precede_or_follow_record_divergence():
    schema_first = investigate(
        inputs(
            ("Source", "id,v,old\n1,A,X\n"),
            ("Middle", "id,v\n1,A\n"),
            ("Final", "id,v\n1,B\n"),
        ),
        key_columns=("id",),
        transition_settings={("Source", "Middle"): ComparisonSettings(("id",), confirm_schema=True)},
    )
    assert schema_first.first_structural_divergence == Divergence(1)
    assert schema_first.transitions[0].comparison.status == ComparisonStatus.INCOMPLETE
    assert schema_first.first_record_divergence == Divergence(2, (1,))
    record_first = investigate(
        inputs(
            ("Source", "id,v\n1,A\n"),
            ("Middle", "id,v\n1,B\n"),
            ("Final", "id,v,new\n1,B,X\n"),
        ),
        key_columns=("id",),
    )
    assert record_first.first_structural_divergence == Divergence(2)
    assert record_first.first_record_divergence == Divergence(1)
    assert record_first.unresolved_record_transitions == (2,)


def test_schema_confirmation_and_composite_mappings_are_pair_specific():
    datasets = (
        ("Source", "order,line,amount\n0007,1,10\n"),
        ("Middle", "id,item,total\n0007,1,10\n"),
        ("Final", "key,position,value\n0007,1,11\n"),
    )
    first = ComparisonSettings(
        ("order", "line"), {"order": "id", "line": "item", "amount": "total"}, True
    )
    second = ComparisonSettings(
        ("id", "item"), {"id": "key", "item": "position", "total": "value"}
    )
    settings = {("Source", "Middle"): first, ("Middle", "Final"): second}
    result = investigate(inputs(*datasets), key_columns=("order", "line"), transition_settings=settings)
    assert [item.comparison.status for item in result.transitions] == [
        ComparisonStatus.COMPLETED, ComparisonStatus.AWAITING_CONFIRMATION,
    ]
    assert result.first_record_divergence is None
    assert result.source_to_final.comparison.status == ComparisonStatus.BLOCKED

    settings[("Middle", "Final")] = ComparisonSettings(second.key_columns, second.column_mapping, True)
    endpoint = ComparisonSettings(
        ("order", "line"), {"order": "key", "line": "position", "amount": "value"}, True
    )
    result = investigate(
        inputs(*datasets), key_columns=("order", "line"),
        transition_settings=settings, source_to_final_settings=endpoint,
    )
    assert result.transitions[1].comparison.findings[0].key == ("0007", "1")
    assert result.first_record_divergence == Divergence(2)
    assert result.source_to_final.comparison.affected_columns == (("amount", "value"),)
    assert result.source_to_final.comparison.counts == RecordCounts(0, 0, 1, 1, 0)


def test_endpoint_requires_its_own_confirmation_for_three_checkpoints():
    result = investigate(
        inputs(
            ("Source", "id,v\n1,A\n"),
            ("Middle", "id,v\n1,A\n"),
            ("Final", "id,v,extra\n1,A,X\n"),
        ),
        key_columns=("id",),
        transition_settings={("Middle", "Final"): ComparisonSettings(("id",), confirm_schema=True)},
    )
    assert result.transitions[1].comparison.status == ComparisonStatus.INCOMPLETE
    assert result.source_to_final.comparison.status == ComparisonStatus.AWAITING_CONFIRMATION
    assert result.source_to_final.comparison.counts is None


@pytest.mark.parametrize("replacement", [False, True])
def test_presence_only_discloses_value_coverage(replacement):
    later_row = "2,B" if replacement else "1,B"
    result = investigate(
        inputs(("Source", "id,v\n1,A\n"), ("Final", f"id,other\n{later_row}\n")),
        key_columns=("id",),
        transition_settings={("Source", "Final"): ComparisonSettings(("id",), confirm_schema=True)},
    )
    pair = result.transitions[0]
    assert pair.comparison.status == ComparisonStatus.PRESENCE_ONLY
    assert pair.comparison.counts.changed is None and pair.comparison.counts.unchanged is None
    assert result.unresolved_record_transitions == (1,)
    assert result.first_record_divergence == (Divergence(1) if replacement else None)
    expected_message = "limited record coverage" if replacement else "cannot be ruled out"
    assert expected_message in result.record_summary
    assert result.source_to_final is pair


def test_no_divergence_with_full_coverage():
    result = investigate(
        inputs(("Final listed first", "id,v\n1,A\n"), ("Earlier listed last", "id,v\n1,A\n")),
        key_columns=("id",),
    )
    assert result.first_record_divergence is result.first_structural_divergence is None
    assert not result.unresolved_record_transitions
    assert result.record_summary == "No record-level differences were observed across the supplied transitions."
    assert result.transitions[0].comparison.before.name == "Final listed first"


@pytest.mark.parametrize("names", [("", "Final"), ("Source", " \t"), ("Source", "source "), ("Source", "Final\nx")])
def test_invalid_names_are_rejected_before_streams_are_consumed(names):
    sources = inputs(*((name, "id,v\n1,A\n") for name in names))
    with pytest.raises(InvestigationValidationError, match="names must be"):
        investigate(sources, key_columns=("id",))
    assert all(item.source.tell() == 0 for item in sources)


@pytest.mark.parametrize("pair", [("Final", "Source"), ("Source", "Final"), ("Source", "Unknown")])
def test_configuration_for_nonadjacent_or_reversed_pair_is_rejected(pair):
    sources = inputs(("Source", "id,v\n"), ("Middle", "id,v\n"), ("Final", "id,v\n"))
    with pytest.raises(InvestigationValidationError, match="consecutive checkpoints"):
        investigate(sources, key_columns=("id",), transition_settings={pair: ComparisonSettings(("id",))})
    assert all(item.source.tell() == 0 for item in sources)


def test_malformed_middle_checkpoint_rejects_the_run_instead_of_bridging_it():
    sources = inputs(("Source", "id,v\n1,A\n"), ("Broken", "id,v\n1\n"), ("Final", "id,v\n1,C\n"))
    with pytest.raises(InvestigationValidationError, match=r"Checkpoint 2.*Broken.*1 fields"):
        investigate(sources, key_columns=("id",))
    assert sources[2].source.tell() == 0
    assert not sources[1].source.closed


@pytest.mark.parametrize("count", [0, 1, 9])
def test_checkpoint_count_limit(count):
    with pytest.raises(InvestigationValidationError, match="between 2 and 8"):
        investigate(inputs(*((str(i), "id\n") for i in range(count))), key_columns=("id",))


@pytest.mark.parametrize(
    ("limits", "message"),
    [
        (InvestigationLimits(max_total_bytes=19), r"Checkpoint 3.*1-byte limit"),
        (InvestigationLimits(max_total_cells=5), r"Checkpoint 3.*1-cell limit"),
        (InvestigationLimits(csv=CsvLimits(max_bytes=8)), r"Checkpoint 1.*8-byte limit"),
        (InvestigationLimits(csv=CsvLimits(max_rows=0)), r"Checkpoint 1.*0-row limit"),
        (InvestigationLimits(csv=CsvLimits(max_columns=1)), r"Checkpoint 1.*1-column limit"),
    ],
)
def test_investigation_reuses_per_checkpoint_and_enforces_cumulative_limits(limits, message):
    sources = inputs(("Source", "id,v\n1,A\n"), ("Middle", "id,v\n1,B\n"), ("Final", "id,v\n1,C\n"))
    with pytest.raises(InvestigationValidationError, match=message):
        investigate(sources, key_columns=("id",), limits=limits)


def test_exact_budget_counts_each_checkpoint_once():
    csv = "id,v\n1,A\n"
    sources = inputs(("Source", csv), ("Middle", csv), ("Final", csv))
    result = investigate(
        sources, key_columns=("id",),
        limits=InvestigationLimits(max_total_bytes=3 * len(csv.encode()), max_total_cells=6),
    )
    assert result.input_bytes == 27
    assert result.input_cells == 6
    assert result.source_to_final.comparison.status == ComparisonStatus.COMPLETED
    assert [item.source.getvalue() for item in sources] == [csv.encode()] * 3


@pytest.mark.parametrize(("final_value", "changed", "unchanged"), [("C", 1, 0), ("A", 0, 1)])
def test_invalid_intermediate_blocks_both_neighbors_without_bridging_them(final_value, changed, unchanged):
    result = investigate(
        inputs(
            ("Source", "id,v\n1,A\n"),
            ("Middle", "id,v\n1,A\n1,B\n"),
            ("Final", f"id,v\n1,{final_value}\n"),
        ),
        key_columns=("id",),
    )
    assert [item.comparison.status for item in result.transitions] == [ComparisonStatus.BLOCKED] * 2
    assert [(item.before_position, item.after_position) for item in result.transitions] == [(1, 2), (2, 3)]
    assert result.unresolved_record_transitions == (1, 2)
    assert result.first_record_divergence is None
    assert "No adjacent record-level comparisons could be made" in result.record_summary
    assert "cannot be localized" in result.record_summary
    assert result.outcome == ComparisonStatus.INCOMPLETE
    assert result.source_to_final.comparison.counts == RecordCounts(0, 0, 1, changed, unchanged)


@pytest.mark.parametrize(
    ("columns", "final_rows", "endpoint", "outcome"),
    [
        ("id,v", "1,A\n1,B\n", ComparisonStatus.BLOCKED, ComparisonStatus.BLOCKED),
        ("id,new", "1,A\n", ComparisonStatus.AWAITING_CONFIRMATION, ComparisonStatus.AWAITING_CONFIRMATION),
    ],
)
def test_blocked_adjacent_coverage_respects_an_unavailable_endpoint(columns, final_rows, endpoint, outcome):
    result = investigate(
        inputs(("Source", "id,v\n1,A\n"), ("Middle", "id,v\n1,A\n1,B\n"),
               ("Final", f"{columns}\n{final_rows}")),
        key_columns=("id",),
    )
    assert all(pair.comparison.counts is None for pair in result.transitions)
    assert result.source_to_final.comparison.status == endpoint
    assert result.source_to_final.comparison.counts is None
    assert result.outcome == outcome
    assert result.first_record_divergence is None


@pytest.mark.parametrize("confirmation", ["false", 1, None])
def test_schema_confirmation_rejects_nonboolean_values(confirmation):
    with pytest.raises(ValueError, match="Schema confirmation must be True or False"):
        ComparisonSettings(("id",), confirm_schema=confirmation)


@pytest.mark.parametrize(
    "overrides",
    [{"max_total_bytes": float("nan")}, {"max_total_cells": float("inf")}, {"max_checkpoints": 2.5}],
)
def test_investigation_limits_require_integer_budgets(overrides):
    with pytest.raises(ValueError, match="limits must be integers"):
        InvestigationLimits(**overrides)


@pytest.mark.parametrize("later_value", ["B", "C"])
def test_earlier_presence_only_limits_record_coverage(later_value):
    result = investigate(
        inputs(
            ("Source", "id,old\n1,A\n"),
            ("Middle", "id,new\n1,B\n"),
            ("Final", f"id,new\n1,{later_value}\n"),
        ),
        key_columns=("id",),
        transition_settings={("Source", "Middle"): ComparisonSettings(("id",), confirm_schema=True)},
    )
    assert [item.comparison.status for item in result.transitions] == [
        ComparisonStatus.PRESENCE_ONLY, ComparisonStatus.COMPLETED,
    ]
    assert result.first_structural_divergence == Divergence(1)
    assert result.unresolved_record_transitions == (1,)
    if later_value == "B":
        assert result.first_record_divergence is None
        assert "differences cannot be ruled out" in result.record_summary
    else:
        assert result.first_record_divergence == Divergence(2, (1,))
        assert "earlier divergence cannot be ruled out" in result.record_summary


def test_awaiting_confirmation_does_not_claim_no_divergence_when_other_pair_is_unchanged():
    result = investigate(
        inputs(
            ("Source", "id,v,extra\n1,A,X\n"),
            ("Middle", "id,v\n1,A\n"),
            ("Final", "id,v\n1,A\n"),
        ),
        key_columns=("id",),
    )
    assert [item.comparison.status for item in result.transitions] == [
        ComparisonStatus.AWAITING_CONFIRMATION, ComparisonStatus.COMPLETED,
    ]
    assert result.first_structural_divergence == Divergence(1)
    assert result.first_record_divergence is None
    assert result.unresolved_record_transitions == (1,)
    assert "adjacent comparisons that ran" in result.record_summary
    assert "differences cannot be ruled out" in result.record_summary
    assert result.outcome == ComparisonStatus.INCOMPLETE


def test_pair_engine_receives_each_parsed_checkpoint_by_reference(monkeypatch):
    parsed = []
    compared = []
    real_read = investigation.read_checkpoint
    real_compare = investigation.compare_checkpoints

    def track_read(*args, **kwargs):
        checkpoint = real_read(*args, **kwargs)
        parsed.append(checkpoint)
        return checkpoint

    def track_comparison(before, after, *args, **kwargs):
        compared.append((before, after))
        return real_compare(before, after, *args, **kwargs)

    monkeypatch.setattr(investigation, "read_checkpoint", track_read)
    monkeypatch.setattr(investigation, "compare_checkpoints", track_comparison)
    checkpoints = inputs(
        ("Source", "id,v\n1,A\n"), ("Middle", "id,v\n1,B\n"), ("Final", "id,v\n1,C\n")
    )
    result = investigate(
        checkpoints, key_columns=("id",),
        limits=InvestigationLimits(pair=PairLimits(max_findings=0)),
    )
    assert len(parsed) == len(compared) == 3
    for comparison, (before, after) in zip(compared, ((0, 1), (1, 2), (0, 2)), strict=True):
        assert comparison[0] is parsed[before]
        assert comparison[1] is parsed[after]
    assert [item.comparison.counts for item in result.transitions] == [RecordCounts(0, 0, 1, 1, 0)] * 2
    assert result.omitted_transition_findings == 2
    assert result.source_to_final.comparison.counts == RecordCounts(0, 0, 1, 1, 0)
    assert result.source_to_final.comparison.omitted_findings == 1
